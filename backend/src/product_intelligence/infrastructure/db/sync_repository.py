"""SQLAlchemy repository for durable sync_dataset_states, sync_jobs, fencing, and coverage."""

from __future__ import annotations

import uuid
import zlib
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, cast

from sqlalchemy import delete, func, or_, select, text, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from product_intelligence.domain.sync import (
    VALID_SYNC_DATASET_KINDS,
    VALID_SYNC_JOB_MODES,
    ChainedJobRequest,
    DateInterval,
    NativeRunRef,
    SyncAttemptStatus,
    SyncBootstrapSummary,
    SyncDatasetKind,
    SyncDatasetState,
    SyncEnqueueOutcome,
    SyncEnqueueRequest,
    SyncExecutionFence,
    SyncFenceViolationError,
    SyncJobMode,
    SyncJobRecord,
    SyncJobStatus,
    SyncParentDependencyActiveError,
    SyncStateRepository,
    SyncStoreMetadata,
    SyncTriggerKind,
    SyncValidationError,
    SyncWorkerRuntimeRecord,
    SyncWorkerRuntimeStatus,
)
from product_intelligence.domain.sync_planning import (
    SyncSchedulePolicy,
    default_policy_for_dataset,
    intersect_coverage_intervals,
    merge_coverage_intervals,
    mode_covered_by,
    mode_supersedes,
)
from product_intelligence.infrastructure.db.models import (
    AdsAccountModel,
    AdsCampaignDailyFactModel,
    AdsImportRunModel,
    AdsProductDailyFactModel,
    AnalyticsImportRunModel,
    AnalyticsPropertyModel,
    Ga4ItemDailyFactModel,
    GscImportRunModel,
    GscPageDailyFactModel,
    GscPropertyModel,
    IngestionRunModel,
    LocalizationSyncRunModel,
    SourceProductModel,
    SourceSystemModel,
    SyncDatasetStateModel,
    SyncJobModel,
    SyncWorkerRuntimeModel,
)
from product_intelligence.infrastructure.db.session import open_readonly_session
from product_intelligence.infrastructure.db.sync_fencing import verify_execution_fence

_ENQUEUE_LOCK_NS = 20


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _target_lock_id(dataset_kind: str, target_code: str) -> int:
    raw = zlib.crc32(f"{dataset_kind}:{target_code}".encode()) & 0xFFFFFFFF
    return raw - 0x100000000 if raw >= 0x80000000 else raw


def _parse_job_window(params: Mapping[str, object]) -> DateInterval | None:
    ds = params.get("date_start")
    de = params.get("date_end")
    if isinstance(ds, str) and isinstance(de, str) and ds and de:
        return DateInterval(start=date.fromisoformat(ds), end=date.fromisoformat(de))
    return None


def _to_dataset_state(m: SyncDatasetStateModel) -> SyncDatasetState:
    intervals = tuple(
        DateInterval.from_dict(iv)
        for iv in (m.derived_coverage_intervals or [])
        if "start" in iv and "end" in iv
    )
    return SyncDatasetState(
        id=int(m.id),
        dataset_kind=cast(SyncDatasetKind, m.dataset_kind),
        target_code=str(m.target_code),
        source_code=str(m.source_code),
        enabled=bool(m.enabled),
        schedule_policy=dict(m.schedule_policy or {}),
        managed_history_start_date=m.managed_history_start_date,
        last_attempted_at=m.last_attempted_at,
        last_attempted_status=(
            cast(SyncAttemptStatus, m.last_attempted_status)
            if m.last_attempted_status is not None
            else None
        ),
        last_error_code=m.last_error_code,
        last_error_summary=m.last_error_summary,
        consecutive_failures=int(m.consecutive_failures),
        last_job_id=m.last_job_id,
        last_succeeded_at=m.last_succeeded_at,
        last_incremental_succeeded_at=m.last_incremental_succeeded_at,
        last_complete_reconciliation_at=m.last_complete_reconciliation_at,
        watermark_at=m.watermark_at,
        last_requested_date_start=m.last_requested_date_start,
        last_requested_date_end=m.last_requested_date_end,
        last_completed_date_start=m.last_completed_date_start,
        last_completed_date_end=m.last_completed_date_end,
        max_observed_fact_date=m.max_observed_fact_date,
        derived_coverage_intervals=intervals,
        next_scheduled_at=m.next_scheduled_at,
        state_metadata=dict(m.state_metadata or {}),
        updated_at=m.updated_at,
    )


def _to_job_record(m: SyncJobModel) -> SyncJobRecord:
    refs = tuple(
        NativeRunRef(
            table=str(r["table"]),
            run_id=int(r["run_id"]),
            report_type=str(r["report_type"]) if r.get("report_type") is not None else None,
        )
        for r in (m.native_run_refs or [])
        if "table" in r and "run_id" in r
    )
    return SyncJobRecord(
        id=int(m.id),
        dataset_kind=cast(SyncDatasetKind, m.dataset_kind),
        target_code=str(m.target_code),
        source_code=str(m.source_code),
        mode=cast(SyncJobMode, m.mode),
        params=dict(m.params or {}),
        trigger_kind=cast(SyncTriggerKind, m.trigger_kind),
        triggered_by_principal_id=m.triggered_by_principal_id,
        correlation_id=m.correlation_id,
        status=cast(SyncJobStatus, m.status),
        priority=int(m.priority),
        attempt=int(m.attempt),
        max_attempts=int(m.max_attempts),
        available_at=m.available_at,
        worker_id=m.worker_id,
        lease_token=m.lease_token,
        claimed_at=m.claimed_at,
        lease_expires_at=m.lease_expires_at,
        heartbeat_at=m.heartbeat_at,
        started_at=m.started_at,
        finished_at=m.finished_at,
        duration_seconds=m.duration_seconds,
        error_code=m.error_code,
        error_summary=m.error_summary,
        result_summary=dict(m.result_summary or {}),
        native_run_refs=refs,
        created_at=m.created_at,
        updated_at=m.updated_at,
    )


async def _derive_native_coverage(
    session: AsyncSession,
    *,
    dataset_kind: SyncDatasetKind,
    target_code: str,
) -> tuple[
    tuple[DateInterval, ...],
    date | None,
    datetime | None,
    dict[str, object],
]:
    """Derive merged coverage intervals, max observed fact date, and last_succeeded_at from DB.

    Returns ``(merged_intervals, max_observed_fact_date, last_succeeded_at, extra_metadata)``.
    """
    if dataset_kind == "gsc":
        prop = await session.scalar(
            select(GscPropertyModel).where(GscPropertyModel.property_code == target_code)
        )
        if prop is None:
            return (), None, None, {}
        runs = (
            await session.scalars(
                select(GscImportRunModel).where(
                    GscImportRunModel.gsc_property_id == prop.id,
                    GscImportRunModel.status == "succeeded",
                )
            )
        ).all()
        intervals = merge_coverage_intervals(
            [DateInterval(start=r.date_start, end=r.date_end) for r in runs]
        )
        max_fact = await session.scalar(
            select(func.max(GscPageDailyFactModel.report_date)).where(
                GscPageDailyFactModel.gsc_property_id == prop.id
            )
        )
        last_ok = max((r.finished_at or r.started_at for r in runs), default=None)
        return intervals, max_fact, last_ok, {"reporting_timezone": "America/Los_Angeles"}

    if dataset_kind == "ga4":
        prop = await session.scalar(
            select(AnalyticsPropertyModel).where(
                AnalyticsPropertyModel.property_code == target_code
            )
        )
        if prop is None:
            return (), None, None, {}
        runs = (
            await session.scalars(
                select(AnalyticsImportRunModel).where(
                    AnalyticsImportRunModel.property_id == prop.id,
                    AnalyticsImportRunModel.status == "succeeded",
                )
            )
        ).all()
        intervals = merge_coverage_intervals(
            [DateInterval(start=r.date_start, end=r.date_end) for r in runs]
        )
        max_fact = await session.scalar(
            select(func.max(Ga4ItemDailyFactModel.report_date)).where(
                Ga4ItemDailyFactModel.property_id == prop.id
            )
        )
        last_ok = max((r.finished_at or r.started_at for r in runs), default=None)
        return intervals, max_fact, last_ok, {"reporting_timezone": prop.time_zone}

    if dataset_kind == "ads":
        acct = await session.scalar(
            select(AdsAccountModel).where(AdsAccountModel.account_code == target_code)
        )
        if acct is None:
            return (), None, None, {}
        runs = (
            await session.scalars(
                select(AdsImportRunModel).where(
                    AdsImportRunModel.account_id == acct.id,
                    AdsImportRunModel.status == "succeeded",
                )
            )
        ).all()
        camp_ivs = merge_coverage_intervals(
            [
                DateInterval(start=r.date_start, end=r.date_end)
                for r in runs
                if r.report_type in ("campaign", "all")
            ]
        )
        prod_ivs = merge_coverage_intervals(
            [
                DateInterval(start=r.date_start, end=r.date_end)
                for r in runs
                if r.report_type in ("product", "all")
            ]
        )
        combined = intersect_coverage_intervals(camp_ivs, prod_ivs)
        max_camp = await session.scalar(
            select(func.max(AdsCampaignDailyFactModel.report_date)).where(
                AdsCampaignDailyFactModel.account_id == acct.id
            )
        )
        max_prod = await session.scalar(
            select(func.max(AdsProductDailyFactModel.report_date)).where(
                AdsProductDailyFactModel.account_id == acct.id
            )
        )
        max_fact = max([d for d in (max_camp, max_prod) if d is not None], default=None)
        last_ok = max((r.finished_at or r.started_at for r in runs), default=None)
        return (
            combined,
            max_fact,
            last_ok,
            {
                "reporting_timezone": acct.time_zone,
                "campaign_coverage_intervals": [iv.to_dict() for iv in camp_ivs],
                "product_coverage_intervals": [iv.to_dict() for iv in prod_ivs],
            },
        )

    return (), None, None, {}


class SqlAlchemySyncStateRepository(SyncStateRepository):
    """PostgreSQL adapter for durable sync state, queue persistence, and fenced transitions."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        statement_timeout_ms: int = 30_000,
    ) -> None:
        self._session_factory = session_factory
        self._statement_timeout_ms = statement_timeout_ms

    async def bootstrap_dataset_states(
        self,
        *,
        dry_run: bool = False,
    ) -> SyncBootstrapSummary:
        """Bootstrap sync_dataset_states from existing registered targets & native run history.

        Never enables schedules automatically and never fabricates WooCommerce watermarks
        from legacy runs.
        """
        stamp = _utc_now()
        async with self._session_factory() as session, session.begin():
            existing_rows = (await session.scalars(select(SyncDatasetStateModel))).all()
            existing_by_key: dict[tuple[str, str], SyncDatasetStateModel] = {
                (str(r.dataset_kind), str(r.target_code)): r for r in existing_rows
            }

            candidates: list[dict[str, Any]] = []

            # 1. WooCommerce / catalog sources -> products, metadata, localization
            sources = (
                await session.scalars(select(SourceSystemModel).order_by(SourceSystemModel.code))
            ).all()
            for src in sources:
                complete_run = await session.scalar(
                    select(IngestionRunModel)
                    .where(
                        IngestionRunModel.source_system_id == src.id,
                        IngestionRunModel.status == "succeeded",
                        IngestionRunModel.fixture_name.like("woocommerce:complete:%"),
                    )
                    .order_by(IngestionRunModel.finished_at.desc().nulls_last())
                    .limit(1)
                )
                any_run = await session.scalar(
                    select(IngestionRunModel)
                    .where(
                        IngestionRunModel.source_system_id == src.id,
                        IngestionRunModel.status == "succeeded",
                    )
                    .order_by(IngestionRunModel.finished_at.desc().nulls_last())
                    .limit(1)
                )
                candidates.append(
                    {
                        "dataset_kind": "woocommerce_products",
                        "target_code": src.code,
                        "source_code": src.code,
                        "last_succeeded_at": (
                            (any_run.finished_at or any_run.started_at) if any_run else None
                        ),
                        "last_complete_reconciliation_at": (
                            (complete_run.finished_at or complete_run.started_at)
                            if complete_run
                            else None
                        ),
                        # Never fabricate watermark_at from legacy runs!
                        "watermark_at": None,
                        "managed_history_start_date": None,
                        "derived_coverage_intervals": [],
                        "max_observed_fact_date": None,
                        "state_metadata": {"bootstrapped_from_native": True},
                    }
                )
                candidates.append(
                    {
                        "dataset_kind": "woocommerce_metadata",
                        "target_code": src.code,
                        "source_code": src.code,
                        "last_succeeded_at": src.price_tax_basis_verified_at,
                        "last_complete_reconciliation_at": src.price_tax_basis_verified_at,
                        "watermark_at": None,
                        "managed_history_start_date": None,
                        "derived_coverage_intervals": [],
                        "max_observed_fact_date": None,
                        "state_metadata": {
                            "price_tax_basis": src.price_tax_basis,
                            "bootstrapped_from_native": True,
                        },
                    }
                )
                loc_run = await session.scalar(
                    select(LocalizationSyncRunModel)
                    .where(
                        LocalizationSyncRunModel.source_system_id == src.id,
                        LocalizationSyncRunModel.status == "succeeded",
                    )
                    .order_by(LocalizationSyncRunModel.finished_at.desc().nulls_last())
                    .limit(1)
                )
                candidates.append(
                    {
                        "dataset_kind": "wpml_localization",
                        "target_code": src.code,
                        "source_code": src.code,
                        "last_succeeded_at": (
                            (loc_run.finished_at or loc_run.started_at) if loc_run else None
                        ),
                        "last_complete_reconciliation_at": (
                            (loc_run.finished_at or loc_run.started_at)
                            if loc_run and loc_run.snapshot_mode == "complete"
                            else None
                        ),
                        "watermark_at": None,
                        "managed_history_start_date": None,
                        "derived_coverage_intervals": [],
                        "max_observed_fact_date": None,
                        "state_metadata": {"bootstrapped_from_native": True},
                    }
                )

            # 2. GSC properties
            gsc_props = (
                await session.scalars(
                    select(GscPropertyModel).order_by(GscPropertyModel.property_code)
                )
            ).all()
            for gp in gsc_props:
                ivs, max_fact, last_ok, meta = await _derive_native_coverage(
                    session, dataset_kind="gsc", target_code=gp.property_code
                )
                src_code = gp.eligible_source_codes[0] if gp.eligible_source_codes else ""
                candidates.append(
                    {
                        "dataset_kind": "gsc",
                        "target_code": gp.property_code,
                        "source_code": src_code,
                        "last_succeeded_at": last_ok,
                        "last_complete_reconciliation_at": last_ok,
                        "watermark_at": None,
                        "managed_history_start_date": ivs[0].start if ivs else None,
                        "last_completed_date_start": ivs[0].start if ivs else None,
                        "last_completed_date_end": ivs[-1].end if ivs else None,
                        "derived_coverage_intervals": [iv.to_dict() for iv in ivs],
                        "max_observed_fact_date": max_fact,
                        "state_metadata": {**meta, "bootstrapped_from_native": True},
                    }
                )

            # 3. GA4 properties
            ga4_props = (
                await session.scalars(
                    select(AnalyticsPropertyModel).order_by(AnalyticsPropertyModel.property_code)
                )
            ).all()
            for ap in ga4_props:
                ivs, max_fact, last_ok, meta = await _derive_native_coverage(
                    session, dataset_kind="ga4", target_code=ap.property_code
                )
                src_code = ap.eligible_source_codes[0] if ap.eligible_source_codes else ""
                candidates.append(
                    {
                        "dataset_kind": "ga4",
                        "target_code": ap.property_code,
                        "source_code": src_code,
                        "last_succeeded_at": last_ok,
                        "last_complete_reconciliation_at": last_ok,
                        "watermark_at": None,
                        "managed_history_start_date": ivs[0].start if ivs else None,
                        "last_completed_date_start": ivs[0].start if ivs else None,
                        "last_completed_date_end": ivs[-1].end if ivs else None,
                        "derived_coverage_intervals": [iv.to_dict() for iv in ivs],
                        "max_observed_fact_date": max_fact,
                        "state_metadata": {**meta, "bootstrapped_from_native": True},
                    }
                )

            # 4. Ads accounts
            ads_accts = (
                await session.scalars(
                    select(AdsAccountModel).order_by(AdsAccountModel.account_code)
                )
            ).all()
            for aa in ads_accts:
                ivs, max_fact, last_ok, meta = await _derive_native_coverage(
                    session, dataset_kind="ads", target_code=aa.account_code
                )
                src_code = aa.eligible_source_codes[0] if aa.eligible_source_codes else ""
                candidates.append(
                    {
                        "dataset_kind": "ads",
                        "target_code": aa.account_code,
                        "source_code": src_code,
                        "last_succeeded_at": last_ok,
                        "last_complete_reconciliation_at": last_ok,
                        "watermark_at": None,
                        "managed_history_start_date": ivs[0].start if ivs else None,
                        "last_completed_date_start": ivs[0].start if ivs else None,
                        "last_completed_date_end": ivs[-1].end if ivs else None,
                        "derived_coverage_intervals": [iv.to_dict() for iv in ivs],
                        "max_observed_fact_date": max_fact,
                        "state_metadata": {**meta, "bootstrapped_from_native": True},
                    }
                )

            created_count = 0
            updated_count = 0
            result_states: list[SyncDatasetState] = []

            for c in candidates:
                kind = cast(SyncDatasetKind, c["dataset_kind"])
                target = str(c["target_code"])
                existing = existing_by_key.get((kind, target))
                policy_dict = default_policy_for_dataset(kind).to_dict()
                if existing is None:
                    created_count += 1
                    model = SyncDatasetStateModel(
                        dataset_kind=kind,
                        target_code=target,
                        source_code=str(c["source_code"]),
                        enabled=False,
                        schedule_policy=policy_dict,
                        managed_history_start_date=c["managed_history_start_date"],
                        last_succeeded_at=c["last_succeeded_at"],
                        last_complete_reconciliation_at=c["last_complete_reconciliation_at"],
                        watermark_at=None,
                        last_completed_date_start=c.get("last_completed_date_start"),
                        last_completed_date_end=c.get("last_completed_date_end"),
                        max_observed_fact_date=c["max_observed_fact_date"],
                        derived_coverage_intervals=c["derived_coverage_intervals"],
                        state_metadata=c["state_metadata"],
                        created_at=stamp,
                        updated_at=stamp,
                    )
                    if not dry_run:
                        session.add(model)
                        await session.flush()
                    else:
                        model.id = 0
                    result_states.append(_to_dataset_state(model))
                else:
                    # Refresh derived coverage and metadata without resetting enabled or watermark!
                    changed = (
                        existing.derived_coverage_intervals != c["derived_coverage_intervals"]
                        or existing.max_observed_fact_date != c["max_observed_fact_date"]
                        or (
                            existing.managed_history_start_date is None
                            and c["managed_history_start_date"] is not None
                        )
                    )
                    if changed:
                        updated_count += 1
                        if not dry_run:
                            existing.derived_coverage_intervals = c["derived_coverage_intervals"]
                            existing.max_observed_fact_date = c["max_observed_fact_date"]
                            if existing.managed_history_start_date is None:
                                existing.managed_history_start_date = c[
                                    "managed_history_start_date"
                                ]
                            if c.get("last_completed_date_start") is not None:
                                existing.last_completed_date_start = c["last_completed_date_start"]
                            if c.get("last_completed_date_end") is not None:
                                existing.last_completed_date_end = c["last_completed_date_end"]
                            existing.updated_at = stamp
                    result_states.append(_to_dataset_state(existing))

            return SyncBootstrapSummary(
                created_count=created_count,
                updated_count=updated_count,
                states=tuple(result_states),
            )

    async def list_dataset_states(
        self,
        *,
        source_code: str | None = None,
        dataset_kind: SyncDatasetKind | None = None,
    ) -> tuple[SyncDatasetState, ...]:
        async with self._session_factory() as session:
            stmt = select(SyncDatasetStateModel).order_by(
                SyncDatasetStateModel.source_code.asc(),
                SyncDatasetStateModel.dataset_kind.asc(),
                SyncDatasetStateModel.target_code.asc(),
            )
            if source_code is not None:
                stmt = stmt.where(SyncDatasetStateModel.source_code == source_code)
            if dataset_kind is not None:
                stmt = stmt.where(SyncDatasetStateModel.dataset_kind == dataset_kind)
            rows = (await session.scalars(stmt)).all()
            return tuple(_to_dataset_state(r) for r in rows)

    async def get_dataset_state(
        self,
        *,
        dataset_kind: SyncDatasetKind,
        target_code: str,
    ) -> SyncDatasetState | None:
        async with self._session_factory() as session:
            row = await session.scalar(
                select(SyncDatasetStateModel).where(
                    SyncDatasetStateModel.dataset_kind == dataset_kind,
                    SyncDatasetStateModel.target_code == target_code,
                )
            )
            return _to_dataset_state(row) if row is not None else None

    async def list_jobs(
        self,
        *,
        source_code: str | None = None,
        dataset_kind: SyncDatasetKind | None = None,
        status: SyncJobStatus | None = None,
        limit: int = 25,
    ) -> tuple[SyncJobRecord, ...]:
        async with self._session_factory() as session:
            stmt = (
                select(SyncJobModel).order_by(SyncJobModel.id.desc()).limit(max(1, min(limit, 200)))
            )
            if source_code is not None:
                stmt = stmt.where(SyncJobModel.source_code == source_code)
            if dataset_kind is not None:
                stmt = stmt.where(SyncJobModel.dataset_kind == dataset_kind)
            if status is not None:
                stmt = stmt.where(SyncJobModel.status == status)
            rows = (await session.scalars(stmt)).all()
            return tuple(_to_job_record(r) for r in rows)

    async def _enqueue_one_in_session(
        self,
        session: AsyncSession,
        *,
        dataset_kind: SyncDatasetKind,
        target_code: str,
        source_code: str,
        mode: SyncJobMode,
        params: Mapping[str, object] | None,
        trigger_kind: SyncTriggerKind,
        triggered_by_principal_id: str | None,
        correlation_id: str | None,
        priority: int,
        max_attempts: int,
        available_at: datetime | None,
        stamp: datetime,
        acquire_locks: bool = True,
    ) -> SyncEnqueueOutcome:
        if dataset_kind not in VALID_SYNC_DATASET_KINDS:
            raise SyncValidationError(f"Unsupported dataset_kind '{dataset_kind}'.")
        if mode not in VALID_SYNC_JOB_MODES:
            raise SyncValidationError(f"Unsupported mode '{mode}'.")
        if max_attempts < 1 or max_attempts > 5:
            raise SyncValidationError("max_attempts must be between 1 and 5.")

        avail = available_at or stamp
        params_dict = dict(params or {})
        incoming_win = _parse_job_window(params_dict)

        check_parent = (
            dataset_kind in ("woocommerce_metadata", "wpml_localization")
            and trigger_kind == "manual"
        )
        if acquire_locks:
            lock_targets: list[tuple[str, str]] = [(dataset_kind, target_code)]
            if check_parent:
                lock_targets.append(("woocommerce_products", source_code))
            for lk_kind, lk_target in sorted(set(lock_targets)):
                await session.execute(
                    text("SELECT pg_advisory_xact_lock(:ns, :key)"),
                    {"ns": _ENQUEUE_LOCK_NS, "key": _target_lock_id(lk_kind, lk_target)},
                )

        if check_parent:
            active_parent = await session.scalar(
                select(SyncJobModel)
                .where(
                    SyncJobModel.dataset_kind == "woocommerce_products",
                    SyncJobModel.target_code == source_code,
                    SyncJobModel.mode.in_(("complete", "tax_reconcile")),
                    SyncJobModel.status.in_(("queued", "running")),
                )
                .order_by(SyncJobModel.id.asc())
                .limit(1)
            )
            if active_parent is not None:
                raise SyncParentDependencyActiveError(parent_job_id=int(active_parent.id))

        queued_rows = (
            await session.scalars(
                select(SyncJobModel)
                .where(
                    SyncJobModel.dataset_kind == dataset_kind,
                    SyncJobModel.target_code == target_code,
                    SyncJobModel.status == "queued",
                )
                .order_by(SyncJobModel.id.asc())
            )
        ).all()

        state_row = await session.scalar(
            select(SyncDatasetStateModel).where(
                SyncDatasetStateModel.dataset_kind == dataset_kind,
                SyncDatasetStateModel.target_code == target_code,
            )
        )
        max_win_days = (
            SyncSchedulePolicy.from_dict(state_row.schedule_policy).max_window_days
            if state_row is not None
            else 30
        )
        managed_start = state_row.managed_history_start_date if state_row is not None else None
        incoming_ads_scope = (
            str(params_dict.get("report_type") or "all").strip().lower()
            if dataset_kind == "ads"
            else None
        )

        def _ads_scope_covers(existing_scope: str | None, inc_scope: str | None) -> bool:
            if existing_scope is None and inc_scope is None:
                return True
            return existing_scope == "all" or existing_scope == inc_scope

        # 1. Check if an already-queued job is equivalent to or broader than incoming
        for q in queued_rows:
            q_mode = cast(SyncJobMode, q.mode)
            q_params = q.params or {}
            q_win = _parse_job_window(q_params)
            q_ads_scope = (
                str(q_params.get("report_type") or "all").strip().lower()
                if dataset_kind == "ads"
                else None
            )
            if mode_covered_by(mode, q_mode) and _ads_scope_covers(q_ads_scope, incoming_ads_scope):
                if incoming_win is None and q_win is None:
                    return SyncEnqueueOutcome(job=_to_job_record(q), action="deduplicated")
                if (
                    incoming_win is not None
                    and q_win is not None
                    and q_win.start <= incoming_win.start
                    and q_win.end >= incoming_win.end
                ):
                    return SyncEnqueueOutcome(job=_to_job_record(q), action="deduplicated")

            # Coalesce overlapping/adjacent analytical windows of the same mode and report scope
            # within both per-source max_window_days and managed historical boundary.
            if (
                q_mode == mode
                and q_ads_scope == incoming_ads_scope
                and incoming_win is not None
                and q_win is not None
                and incoming_win.start <= q_win.end + timedelta(days=1)
                and q_win.start <= incoming_win.end + timedelta(days=1)
            ):
                merged = DateInterval(
                    start=min(q_win.start, incoming_win.start),
                    end=max(q_win.end, incoming_win.end),
                )
                within_managed_horizon = (
                    mode == "backfill" or managed_start is None or merged.start >= managed_start
                )
                if merged.day_count <= max_win_days and within_managed_horizon:
                    updated_params = dict(q_params)
                    updated_params["date_start"] = merged.start.isoformat()
                    updated_params["date_end"] = merged.end.isoformat()
                    q.params = updated_params
                    q.priority = max(q.priority, priority)
                    q.available_at = min(q.available_at, avail)
                    q.updated_at = stamp
                    await session.flush()
                    return SyncEnqueueOutcome(job=_to_job_record(q), action="coalesced")

        # 2. Supersede narrower queued jobs (e.g., complete supersedes queued incremental,
        # or combined Ads 'all' supersedes standalone 'campaign'/'product' for covered window)
        superseded_ids: list[int] = []
        for q in queued_rows:
            q_mode = cast(SyncJobMode, q.mode)
            q_params = q.params or {}
            q_win = _parse_job_window(q_params)
            q_ads_scope = (
                str(q_params.get("report_type") or "all").strip().lower()
                if dataset_kind == "ads"
                else None
            )
            supersedes_by_mode = mode_supersedes(mode, q_mode) and _ads_scope_covers(
                incoming_ads_scope, q_ads_scope
            )
            supersedes_by_ads_scope = (
                dataset_kind == "ads"
                and mode == q_mode
                and incoming_ads_scope == "all"
                and q_ads_scope in ("campaign", "product")
                and incoming_win is not None
                and q_win is not None
                and incoming_win.start <= q_win.start
                and incoming_win.end >= q_win.end
            )
            if supersedes_by_mode or supersedes_by_ads_scope:
                q.status = "cancelled"
                q.error_code = "superseded"
                q.error_summary = f"Superseded by broader '{mode}' job request."
                q.finished_at = stamp
                q.updated_at = stamp
                superseded_ids.append(int(q.id))

        job = SyncJobModel(
            dataset_kind=dataset_kind,
            target_code=target_code,
            source_code=source_code,
            mode=mode,
            params=params_dict,
            trigger_kind=trigger_kind,
            triggered_by_principal_id=triggered_by_principal_id,
            correlation_id=correlation_id,
            status="queued",
            priority=priority,
            attempt=0,
            max_attempts=max_attempts,
            available_at=avail,
            created_at=stamp,
            updated_at=stamp,
        )
        session.add(job)
        await session.flush()
        return SyncEnqueueOutcome(
            job=_to_job_record(job),
            action="superseded_existing" if superseded_ids else "enqueued",
            superseded_job_ids=tuple(superseded_ids),
        )

    async def enqueue_job(
        self,
        *,
        dataset_kind: SyncDatasetKind,
        target_code: str,
        source_code: str,
        mode: SyncJobMode,
        params: Mapping[str, object] | None = None,
        trigger_kind: SyncTriggerKind = "cli",
        triggered_by_principal_id: str | None = None,
        correlation_id: str | None = None,
        priority: int = 0,
        max_attempts: int = 3,
        available_at: datetime | None = None,
    ) -> SyncEnqueueOutcome:
        stamp = _utc_now()
        async with self._session_factory() as session, session.begin():
            return await self._enqueue_one_in_session(
                session,
                dataset_kind=dataset_kind,
                target_code=target_code,
                source_code=source_code,
                mode=mode,
                params=params,
                trigger_kind=trigger_kind,
                triggered_by_principal_id=triggered_by_principal_id,
                correlation_id=correlation_id,
                priority=priority,
                max_attempts=max_attempts,
                available_at=available_at,
                stamp=stamp,
                acquire_locks=True,
            )

    async def enqueue_jobs_atomic(
        self,
        requests: Sequence[SyncEnqueueRequest],
    ) -> tuple[SyncEnqueueOutcome, ...]:
        """Atomically enqueue/deduplicate a batch of jobs within one PostgreSQL transaction."""
        if not requests:
            return ()
        stamp = _utc_now()
        lock_targets: set[tuple[str, str]] = set()
        for req in requests:
            lock_targets.add((req.dataset_kind, req.target_code))
            if (
                req.dataset_kind in ("woocommerce_metadata", "wpml_localization")
                and req.trigger_kind == "manual"
            ):
                lock_targets.add(("woocommerce_products", req.source_code))

        async with self._session_factory() as session, session.begin():
            for lk_kind, lk_target in sorted(lock_targets):
                await session.execute(
                    text("SELECT pg_advisory_xact_lock(:ns, :key)"),
                    {"ns": _ENQUEUE_LOCK_NS, "key": _target_lock_id(lk_kind, lk_target)},
                )
            outcomes: list[SyncEnqueueOutcome] = []
            for req in requests:
                out = await self._enqueue_one_in_session(
                    session,
                    dataset_kind=req.dataset_kind,
                    target_code=req.target_code,
                    source_code=req.source_code,
                    mode=req.mode,
                    params=req.params,
                    trigger_kind=req.trigger_kind,
                    triggered_by_principal_id=req.triggered_by_principal_id,
                    correlation_id=req.correlation_id,
                    priority=req.priority,
                    max_attempts=req.max_attempts,
                    available_at=req.available_at,
                    stamp=stamp,
                    acquire_locks=False,
                )
                outcomes.append(out)
            return tuple(outcomes)

    async def claim_next_job(
        self,
        *,
        worker_id: str,
        lease_seconds: int = 300,
        now: datetime | None = None,
    ) -> tuple[SyncJobRecord, SyncExecutionFence] | None:
        stamp = now or _utc_now()
        lease_until = stamp + timedelta(seconds=max(10, lease_seconds))
        lease_token = uuid.uuid4().hex

        async with self._session_factory() as session, session.begin():
            row = (
                await session.execute(
                    text(
                        """
                        SELECT j.id
                        FROM sync_jobs j
                        WHERE j.status = 'queued'
                          AND j.available_at <= :now
                          AND NOT EXISTS (
                              SELECT 1 FROM sync_jobs r
                              WHERE r.dataset_kind = j.dataset_kind
                                AND r.target_code = j.target_code
                                AND r.status = 'running'
                          )
                        ORDER BY j.priority DESC, j.available_at ASC, j.id ASC
                        FOR UPDATE SKIP LOCKED
                        LIMIT 1
                        """
                    ),
                    {"now": stamp},
                )
            ).first()
            if row is None:
                return None

            job = await session.get(SyncJobModel, int(row[0]))
            if job is None:
                return None
            job.status = "running"
            job.attempt = int(job.attempt) + 1
            job.worker_id = worker_id
            job.lease_token = lease_token
            job.claimed_at = stamp
            job.started_at = stamp
            job.heartbeat_at = stamp
            job.lease_expires_at = lease_until
            job.updated_at = stamp
            await session.flush()
            return _to_job_record(job), SyncExecutionFence(
                job_id=int(job.id),
                lease_token=lease_token,
            )

    async def heartbeat_job(
        self,
        *,
        fence: SyncExecutionFence,
        lease_seconds: int = 300,
        now: datetime | None = None,
    ) -> bool:
        stamp = now or _utc_now()
        lease_until = stamp + timedelta(seconds=max(10, lease_seconds))
        async with self._session_factory() as session, session.begin():
            updated_id = await session.scalar(
                update(SyncJobModel)
                .where(
                    SyncJobModel.id == fence.job_id,
                    SyncJobModel.status == "running",
                    SyncJobModel.lease_token == fence.lease_token,
                )
                .values(
                    heartbeat_at=stamp,
                    lease_expires_at=lease_until,
                    updated_at=stamp,
                )
                .returning(SyncJobModel.id)
            )
            return updated_id is not None

    async def reclaim_expired_leases(
        self,
        *,
        now: datetime | None = None,
        retry_delay_seconds: int = 60,
    ) -> tuple[int, ...]:
        stamp = now or _utc_now()
        reclaimed: list[int] = []
        async with self._session_factory() as session, session.begin():
            expired = (
                await session.scalars(
                    select(SyncJobModel)
                    .where(
                        SyncJobModel.status == "running",
                        SyncJobModel.lease_expires_at.is_not(None),
                        SyncJobModel.lease_expires_at <= stamp,
                    )
                    .with_for_update(skip_locked=True)
                )
            ).all()
            for job in expired:
                if int(job.attempt) < int(job.max_attempts):
                    job.status = "queued"
                    job.available_at = stamp + timedelta(seconds=max(0, retry_delay_seconds))
                    job.error_code = "lease_expired_requeued"
                    job.error_summary = (
                        f"Previous worker '{job.worker_id}' lease expired; re-queued for retry."
                    )
                else:
                    job.status = "abandoned"
                    job.finished_at = stamp
                    job.error_code = "lease_expired_abandoned"
                    job.error_summary = (
                        f"Worker '{job.worker_id}' lease expired after {job.attempt} attempt(s)."
                    )
                job.lease_token = None
                job.lease_expires_at = None
                job.updated_at = stamp
                reclaimed.append(int(job.id))
        return tuple(reclaimed)

    async def complete_job(
        self,
        *,
        fence: SyncExecutionFence,
        duration_seconds: Decimal,
        result_summary: Mapping[str, object] | None = None,
        native_run_refs: Sequence[NativeRunRef] = (),
        watermark_at: datetime | None = None,
        is_incremental_success: bool = False,
        is_complete_reconciliation: bool = False,
        requested_window: DateInterval | None = None,
        completed_window: DateInterval | None = None,
        max_observed_fact_date: date | None = None,
        state_metadata_patch: Mapping[str, object] | None = None,
        chained_jobs: Sequence[ChainedJobRequest] = (),
        now: datetime | None = None,
    ) -> SyncJobRecord:
        stamp = now or _utc_now()
        async with self._session_factory() as session, session.begin():
            await verify_execution_fence(session, fence)
            job = await session.get(SyncJobModel, fence.job_id)
            if job is None:
                raise SyncFenceViolationError(f"Sync job #{fence.job_id} not found.")

            job.status = "succeeded"
            job.finished_at = stamp
            job.duration_seconds = duration_seconds.quantize(Decimal("0.001"))
            result_summary_dict = dict(result_summary or {})
            job.native_run_refs = [r.to_dict() for r in native_run_refs]
            job.error_code = None
            job.error_summary = None
            job.lease_token = None
            job.lease_expires_at = None
            job.updated_at = stamp

            state = await session.scalar(
                select(SyncDatasetStateModel).where(
                    SyncDatasetStateModel.dataset_kind == job.dataset_kind,
                    SyncDatasetStateModel.target_code == job.target_code,
                )
            )
            if state is not None:
                state.last_attempted_at = stamp
                state.last_attempted_status = "succeeded"
                state.last_error_code = None
                state.last_error_summary = None
                state.consecutive_failures = 0
                state.last_job_id = int(job.id)
                state.last_succeeded_at = stamp
                if is_incremental_success:
                    state.last_incremental_succeeded_at = stamp
                if is_complete_reconciliation:
                    state.last_complete_reconciliation_at = stamp
                if watermark_at is not None and (
                    state.watermark_at is None or watermark_at > state.watermark_at
                ):
                    state.watermark_at = watermark_at
                if requested_window is not None:
                    state.last_requested_date_start = requested_window.start
                    state.last_requested_date_end = requested_window.end
                if completed_window is not None:
                    state.last_completed_date_start = completed_window.start
                    state.last_completed_date_end = completed_window.end
                if max_observed_fact_date is not None and (
                    state.max_observed_fact_date is None
                    or max_observed_fact_date > state.max_observed_fact_date
                ):
                    state.max_observed_fact_date = max_observed_fact_date

                # Rebuild derived coverage from authoritative native run tables when analytical
                if job.dataset_kind in ("gsc", "ga4", "ads"):
                    ivs, native_max, _, extra_meta = await _derive_native_coverage(
                        session,
                        dataset_kind=cast(SyncDatasetKind, job.dataset_kind),
                        target_code=str(job.target_code),
                    )
                    state.derived_coverage_intervals = [iv.to_dict() for iv in ivs]
                    if native_max is not None:
                        state.max_observed_fact_date = native_max
                    if state.managed_history_start_date is None and ivs:
                        state.managed_history_start_date = ivs[0].start
                    merged_meta = dict(state.state_metadata or {})
                    merged_meta.update(extra_meta)
                    if state_metadata_patch:
                        merged_meta.update(state_metadata_patch)
                    state.state_metadata = merged_meta
                elif state_metadata_patch:
                    merged_meta = dict(state.state_metadata or {})
                    merged_meta.update(state_metadata_patch)
                    state.state_metadata = merged_meta
                state.updated_at = stamp

            # Atomically enqueue required dependent jobs inside the same transaction so
            # worker crash/shutdown after parent completion can never omit dependent work.
            chained_ids: list[int] = []
            for req in chained_jobs:
                dep_id = await self._enqueue_chained_job_in_session(session, req, stamp=stamp)
                chained_ids.append(dep_id)
            if chained_ids:
                result_summary_dict["chained_job_ids"] = chained_ids
            job.result_summary = result_summary_dict

            await session.flush()
            return _to_job_record(job)

    async def _enqueue_chained_job_in_session(
        self,
        session: AsyncSession,
        req: ChainedJobRequest,
        *,
        stamp: datetime,
    ) -> int:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(:ns, :key)"),
            {"ns": _ENQUEUE_LOCK_NS, "key": _target_lock_id(req.dataset_kind, req.target_code)},
        )
        queued_rows = (
            await session.scalars(
                select(SyncJobModel)
                .where(
                    SyncJobModel.dataset_kind == req.dataset_kind,
                    SyncJobModel.target_code == req.target_code,
                    SyncJobModel.status == "queued",
                )
                .order_by(SyncJobModel.id.asc())
            )
        ).all()
        for q in queued_rows:
            if mode_covered_by(req.mode, cast(SyncJobMode, q.mode)):
                return int(q.id)
        for q in queued_rows:
            if mode_supersedes(req.mode, cast(SyncJobMode, q.mode)):
                q.status = "cancelled"
                q.error_code = "superseded"
                q.error_summary = f"Superseded by chained '{req.mode}' job request."
                q.finished_at = stamp
                q.updated_at = stamp

        dep_job = SyncJobModel(
            dataset_kind=req.dataset_kind,
            target_code=req.target_code,
            source_code=req.source_code,
            mode=req.mode,
            params=dict(req.params),
            trigger_kind="chained",
            triggered_by_principal_id=None,
            correlation_id=req.correlation_id,
            status="queued",
            priority=req.priority,
            attempt=0,
            max_attempts=3,
            available_at=stamp,
            created_at=stamp,
            updated_at=stamp,
        )
        session.add(dep_job)
        await session.flush()
        return int(dep_job.id)

    async def fail_job(
        self,
        *,
        fence: SyncExecutionFence,
        error_code: str,
        error_summary: str,
        retryable: bool = False,
        retry_delay_seconds: int = 60,
        duration_seconds: Decimal | None = None,
        native_run_refs: Sequence[NativeRunRef] = (),
        attempt_status: SyncAttemptStatus = "failed",
        state_metadata_patch: Mapping[str, object] | None = None,
        now: datetime | None = None,
    ) -> SyncJobRecord:
        stamp = now or _utc_now()
        async with self._session_factory() as session, session.begin():
            await verify_execution_fence(session, fence)
            job = await session.get(SyncJobModel, fence.job_id)
            if job is None:
                raise SyncFenceViolationError(f"Sync job #{fence.job_id} not found.")

            will_retry = retryable and int(job.attempt) < int(job.max_attempts)
            job.status = "queued" if will_retry else "failed"
            if will_retry:
                job.available_at = stamp + timedelta(seconds=max(0, retry_delay_seconds))
            else:
                job.finished_at = stamp
            if duration_seconds is not None:
                job.duration_seconds = duration_seconds.quantize(Decimal("0.001"))
            job.error_code = error_code[:64]
            job.error_summary = error_summary
            if native_run_refs:
                job.native_run_refs = [r.to_dict() for r in native_run_refs]
            job.lease_token = None
            job.lease_expires_at = None
            job.updated_at = stamp

            state = await session.scalar(
                select(SyncDatasetStateModel).where(
                    SyncDatasetStateModel.dataset_kind == job.dataset_kind,
                    SyncDatasetStateModel.target_code == job.target_code,
                )
            )
            if state is not None:
                # Never advance watermark_at or last_completed_date_end on failure!
                state.last_attempted_at = stamp
                state.last_attempted_status = attempt_status
                state.last_error_code = error_code[:64]
                state.last_error_summary = error_summary
                state.consecutive_failures = int(state.consecutive_failures) + 1
                state.last_job_id = int(job.id)
                if state_metadata_patch:
                    merged_meta = dict(state.state_metadata or {})
                    merged_meta.update(state_metadata_patch)
                    state.state_metadata = merged_meta
                state.updated_at = stamp

            await session.flush()
            return _to_job_record(job)

    async def defer_job_on_lock_conflict(
        self,
        *,
        fence: SyncExecutionFence,
        delay_seconds: int = 30,
        reason: str = "Deferred due to active execution lock contention.",
        now: datetime | None = None,
    ) -> SyncJobRecord:
        stamp = now or _utc_now()
        async with self._session_factory() as session, session.begin():
            await verify_execution_fence(session, fence)
            job = await session.get(SyncJobModel, fence.job_id)
            if job is None:
                raise SyncFenceViolationError(f"Sync job #{fence.job_id} not found.")

            # Lock contention is NOT an acquisition failure: refund the attempt increment
            # and do NOT increment state.consecutive_failures or alter health status.
            job.status = "queued"
            job.attempt = max(0, int(job.attempt) - 1)
            job.available_at = stamp + timedelta(seconds=max(5, delay_seconds))
            job.error_code = "lock_contention_deferred"
            job.error_summary = reason[:500]
            job.lease_token = None
            job.lease_expires_at = None
            job.updated_at = stamp
            await session.flush()
            return _to_job_record(job)

    async def update_dataset_schedule(
        self,
        *,
        dataset_kind: SyncDatasetKind,
        target_code: str,
        enabled: bool | None = None,
        schedule_policy: Mapping[str, object] | None = None,
        next_scheduled_at: datetime | None = None,
        clear_next_scheduled_at: bool = False,
        managed_history_start_date: date | None = None,
        now: datetime | None = None,
    ) -> SyncDatasetState:
        stamp = now or _utc_now()
        validated_policy: dict[str, object] | None = None
        if schedule_policy is not None:
            validated_policy = SyncSchedulePolicy.from_dict(schedule_policy).to_dict()

        async with self._session_factory() as session, session.begin():
            state = await session.scalar(
                select(SyncDatasetStateModel).where(
                    SyncDatasetStateModel.dataset_kind == dataset_kind,
                    SyncDatasetStateModel.target_code == target_code,
                )
            )
            if state is None:
                raise SyncValidationError(
                    f"Sync dataset state '{dataset_kind}:{target_code}' does not exist. "
                    "Run sync-bootstrap first."
                )
            if enabled is not None:
                state.enabled = enabled
            if validated_policy is not None:
                state.schedule_policy = validated_policy
            if clear_next_scheduled_at:
                state.next_scheduled_at = None
            elif next_scheduled_at is not None:
                state.next_scheduled_at = next_scheduled_at
            if managed_history_start_date is not None:
                state.managed_history_start_date = managed_history_start_date
            state.updated_at = stamp
            await session.flush()
            return _to_dataset_state(state)

    async def refresh_derived_coverage(
        self,
        *,
        dataset_kind: SyncDatasetKind,
        target_code: str,
    ) -> tuple[DateInterval, ...]:
        stamp = _utc_now()
        async with self._session_factory() as session, session.begin():
            ivs, max_fact, _, extra_meta = await _derive_native_coverage(
                session,
                dataset_kind=dataset_kind,
                target_code=target_code,
            )
            state = await session.scalar(
                select(SyncDatasetStateModel).where(
                    SyncDatasetStateModel.dataset_kind == dataset_kind,
                    SyncDatasetStateModel.target_code == target_code,
                )
            )
            if state is not None:
                state.derived_coverage_intervals = [iv.to_dict() for iv in ivs]
                if max_fact is not None:
                    state.max_observed_fact_date = max_fact
                if state.managed_history_start_date is None and ivs:
                    state.managed_history_start_date = ivs[0].start
                merged_meta = dict(state.state_metadata or {})
                merged_meta.update(extra_meta)
                state.state_metadata = merged_meta
                state.updated_at = stamp
            return ivs

    async def list_active_jobs(
        self,
        *,
        source_codes: Sequence[str] | None = None,
    ) -> tuple[SyncJobRecord, ...]:
        """Return currently queued or running sync_jobs ordered by status, priority, and age."""
        if source_codes is not None and not source_codes:
            return ()
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            stmt = select(SyncJobModel).where(SyncJobModel.status.in_(("running", "queued")))
            if source_codes is not None:
                stmt = stmt.where(SyncJobModel.source_code.in_(tuple(source_codes)))
            stmt = stmt.order_by(
                SyncJobModel.status.desc(),  # 'running' before 'queued'
                SyncJobModel.priority.desc(),
                SyncJobModel.available_at.asc(),
                SyncJobModel.id.asc(),
            )
            rows = (await session.scalars(stmt)).all()
            return tuple(_to_job_record(r) for r in rows)

    async def list_jobs_page(
        self,
        *,
        allowed_pairs: Sequence[tuple[SyncDatasetKind, str]] | None = None,
        source_code: str | None = None,
        dataset_kind: SyncDatasetKind | None = None,
        target_code: str | None = None,
        status: SyncJobStatus | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[tuple[SyncJobRecord, ...], int]:
        """Return a server-paginated, authorization-filtered page of sync_jobs and total count."""
        if allowed_pairs is not None and not allowed_pairs:
            return (), 0
        safe_page = max(1, page)
        safe_size = max(1, min(page_size, 100))
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            filters: list[Any] = []
            if allowed_pairs is not None:
                filters.append(
                    tuple_(SyncJobModel.dataset_kind, SyncJobModel.target_code).in_(
                        [(str(k), str(t)) for k, t in allowed_pairs]
                    )
                )
            if source_code is not None:
                filters.append(SyncJobModel.source_code == source_code)
            if dataset_kind is not None:
                filters.append(SyncJobModel.dataset_kind == dataset_kind)
            if target_code is not None:
                filters.append(SyncJobModel.target_code == target_code)
            if status is not None:
                filters.append(SyncJobModel.status == status)

            count_stmt = select(func.count(SyncJobModel.id)).where(*filters)
            total = int((await session.scalar(count_stmt)) or 0)
            if total == 0:
                return (), 0

            rows_stmt = (
                select(SyncJobModel)
                .where(*filters)
                .order_by(SyncJobModel.created_at.desc(), SyncJobModel.id.desc())
                .offset((safe_page - 1) * safe_size)
                .limit(safe_size)
            )
            rows = (await session.scalars(rows_stmt)).all()
            return tuple(_to_job_record(r) for r in rows), total

    async def list_store_metadata(
        self,
        *,
        source_codes: Sequence[str] | None = None,
    ) -> tuple[SyncStoreMetadata, ...]:
        """Return source metadata + latest product observation timestamp in a single query."""
        if source_codes is not None and not source_codes:
            return ()
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            stmt = (
                select(
                    SourceSystemModel.code,
                    SourceSystemModel.name,
                    SourceSystemModel.price_tax_basis,
                    func.max(SourceProductModel.last_seen_at).label("latest_product_observed_at"),
                )
                .outerjoin(
                    SourceProductModel,
                    SourceProductModel.source_system_id == SourceSystemModel.id,
                )
                .group_by(
                    SourceSystemModel.id,
                    SourceSystemModel.code,
                    SourceSystemModel.name,
                    SourceSystemModel.price_tax_basis,
                )
                .order_by(SourceSystemModel.code.asc())
            )
            if source_codes is not None:
                stmt = stmt.where(SourceSystemModel.code.in_(tuple(source_codes)))
            rows = (await session.execute(stmt)).all()
            return tuple(
                SyncStoreMetadata(
                    source_code=str(r.code),
                    source_name=str(r.name),
                    price_tax_basis=str(r.price_tax_basis),
                    latest_product_observed_at=r.latest_product_observed_at,
                )
                for r in rows
            )

    async def upsert_worker_runtime(
        self,
        *,
        worker_id: str,
        status: SyncWorkerRuntimeStatus,
        started_at: datetime,
        scheduler_enabled: bool,
        current_job_id: int | None = None,
        app_revision: str | None = None,
        now: datetime | None = None,
    ) -> SyncWorkerRuntimeRecord:
        """Upsert the single durable runtime heartbeat row for worker_id in place."""
        stamp = now or _utc_now()
        rev = app_revision[:64] if app_revision else None
        stopped_at = stamp if status == "stopped" else None
        async with self._session_factory() as session, session.begin():
            insert_stmt = pg_insert(SyncWorkerRuntimeModel).values(
                worker_id=worker_id[:128],
                status=status,
                started_at=started_at,
                last_heartbeat_at=stamp,
                stopped_at=stopped_at,
                scheduler_enabled=scheduler_enabled,
                current_job_id=current_job_id,
                app_revision=rev,
                updated_at=stamp,
            )
            upsert_stmt = insert_stmt.on_conflict_do_update(
                index_elements=[SyncWorkerRuntimeModel.worker_id],
                set_={
                    "status": status,
                    "started_at": started_at,
                    "last_heartbeat_at": stamp,
                    "stopped_at": stopped_at,
                    "scheduler_enabled": scheduler_enabled,
                    "current_job_id": current_job_id,
                    "app_revision": rev,
                    "updated_at": stamp,
                },
            )
            await session.execute(upsert_stmt)
            # Prune prior stopped or stale worker records so ordinary container restarts
            # do not accumulate historical rows in sync_worker_runtime.
            if status in ("idle", "executing"):
                await session.execute(
                    delete(SyncWorkerRuntimeModel).where(
                        SyncWorkerRuntimeModel.worker_id != worker_id[:128],
                        or_(
                            SyncWorkerRuntimeModel.status == "stopped",
                            SyncWorkerRuntimeModel.last_heartbeat_at < stamp - timedelta(minutes=5),
                        ),
                    )
                )
            row = await session.get(SyncWorkerRuntimeModel, worker_id[:128])
            assert row is not None
            return _to_worker_runtime(row)

    async def record_worker_shutdown(
        self,
        *,
        worker_id: str,
        now: datetime | None = None,
    ) -> SyncWorkerRuntimeRecord | None:
        """Mark worker_id gracefully stopped with stopped_at timestamp."""
        stamp = now or _utc_now()
        async with self._session_factory() as session, session.begin():
            row = await session.get(SyncWorkerRuntimeModel, worker_id[:128])
            if row is None:
                return None
            row.status = "stopped"
            row.stopped_at = stamp
            row.last_heartbeat_at = stamp
            row.current_job_id = None
            row.updated_at = stamp
            await session.flush()
            return _to_worker_runtime(row)

    async def list_worker_runtimes(self) -> tuple[SyncWorkerRuntimeRecord, ...]:
        """Return persisted worker runtime heartbeat records ordered newest first."""
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            rows = (
                await session.scalars(
                    select(SyncWorkerRuntimeModel).order_by(
                        SyncWorkerRuntimeModel.last_heartbeat_at.desc(),
                        SyncWorkerRuntimeModel.updated_at.desc(),
                    )
                )
            ).all()
            return tuple(_to_worker_runtime(r) for r in rows)


def _to_worker_runtime(m: SyncWorkerRuntimeModel) -> SyncWorkerRuntimeRecord:
    return SyncWorkerRuntimeRecord(
        worker_id=str(m.worker_id),
        status=cast(SyncWorkerRuntimeStatus, m.status),
        started_at=m.started_at,
        last_heartbeat_at=m.last_heartbeat_at,
        stopped_at=m.stopped_at,
        scheduler_enabled=bool(m.scheduler_enabled),
        current_job_id=int(m.current_job_id) if m.current_job_id is not None else None,
        app_revision=str(m.app_revision) if m.app_revision is not None else None,
        updated_at=m.updated_at,
    )


class SqlAlchemyReadOnlySyncMetadataLookup:
    """Read-only PostgreSQL metadata lookup for HTTP sync operations (zero connector imports)."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        statement_timeout_ms: int = 30_000,
    ) -> None:
        self._session_factory = session_factory
        self._statement_timeout_ms = statement_timeout_ms

    async def get_source_price_tax_basis(self, source_code: str) -> Any:
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            val = await session.scalar(
                select(SourceSystemModel.price_tax_basis).where(
                    SourceSystemModel.code == source_code
                )
            )
            return str(val) if val else "unspecified"

    async def get_reporting_timezone(
        self,
        *,
        dataset_kind: SyncDatasetKind,
        target_code: str,
    ) -> str:
        if dataset_kind == "gsc":
            return "America/Los_Angeles"
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            if dataset_kind == "ga4":
                tz = await session.scalar(
                    select(AnalyticsPropertyModel.time_zone).where(
                        AnalyticsPropertyModel.property_code == target_code
                    )
                )
                return str(tz) if tz else "Europe/Madrid"
            if dataset_kind == "ads":
                tz = await session.scalar(
                    select(AdsAccountModel.time_zone).where(
                        AdsAccountModel.account_code == target_code
                    )
                )
                return str(tz) if tz else "Europe/Madrid"
        return "Europe/Madrid"
