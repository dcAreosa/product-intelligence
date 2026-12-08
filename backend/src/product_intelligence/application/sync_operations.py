"""Application service for operational sync status, job history, and controlled triggers."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Literal, cast
from zoneinfo import ZoneInfo

from product_intelligence.application.sync_diagnostics import sanitize_error_summary
from product_intelligence.application.sync_scheduler import (
    PRIORITY_CATCHUP_OR_GAP,
    PRIORITY_COMPLETE_CATALOGUE,
    PRIORITY_CURRENT_REFRESH,
    PRIORITY_TAX_RECONCILE,
    SyncSchedulingMetadataLookup,
)
from product_intelligence.domain.auth import AnalyticalAuthorizationError, PrincipalContext
from product_intelligence.domain.categories import PriceTaxBasis
from product_intelligence.domain.sync import (
    DateInterval,
    NativeRunRef,
    SyncAttemptStatus,
    SyncDatasetKind,
    SyncDatasetState,
    SyncEnqueueRequest,
    SyncJobMode,
    SyncJobRecord,
    SyncJobStatus,
    SyncParentDependencyActiveError,
    SyncStateRepository,
    SyncStoreMetadata,
    SyncTriggerKind,
    SyncValidationError,
    SyncWorkerObservabilitySummary,
    classify_worker_runtime,
)
from product_intelligence.domain.sync_planning import (
    GSC_REPORTING_TIMEZONE,
    OPERATIONAL_SCHEDULE_TIMEZONE,
    SyncSchedulePolicy,
    plan_analytical_sync_windows,
    plan_woocommerce_acquisition,
)

DatasetConfigurationStatus = Literal[
    "configured",
    "pending_initial_sync",
    "tax_reconciliation_required",
]
DatasetExecutionActivity = Literal["idle", "queued", "running"]
DatasetExecutionHealth = Literal["healthy", "degraded", "failing", "never_run"]
DatasetScheduleMode = Literal["interval_and_nightly", "daily_rolling", "dependency_chained"]
DatasetHealthSummaryStatus = Literal["healthy", "attention_required", "idle"]
OverallSyncStatus = Literal[
    "healthy",
    "syncing",
    "attention_required",
    "worker_unavailable",
    "idle",
]
TriggerOutcomeKind = Literal[
    "enqueued",
    "deduplicated",
    "superseded_existing",
    "coalesced",
    "satisfied_by_parent",
    "skipped",
]
ManualSyncMode = Literal["default", "complete"]


class SyncTargetNotFoundError(LookupError):
    """Raised when a requested store or synchronization dataset target does not exist."""


@dataclass(frozen=True, slots=True)
class CuratedJobSummary:
    """Strictly allowlisted operational counters and window summary for a sync job."""

    requested_date_start: date | None = None
    requested_date_end: date | None = None
    report_type: str | None = None
    fetched_count: int | None = None
    imported_count: int | None = None
    created_count: int | None = None
    updated_count: int | None = None
    unchanged_count: int | None = None
    deactivated_count: int | None = None
    chained_job_ids: tuple[int, ...] = ()
    price_tax_basis: str | None = None


@dataclass(frozen=True, slots=True)
class SyncJobView:
    """Curated, sanitized operational view of a single synchronization job."""

    job_id: int
    dataset_kind: SyncDatasetKind
    target_code: str
    source_code: str
    mode: SyncJobMode
    trigger_kind: SyncTriggerKind
    triggered_by_principal_id: str | None
    correlation_id: str | None
    status: SyncJobStatus
    attempt: int
    max_attempts: int
    created_at: datetime
    available_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    duration_seconds: Decimal | None
    elapsed_seconds: Decimal | None
    error_code: str | None
    error_summary: str | None
    native_run_refs: tuple[NativeRunRef, ...]
    summary: CuratedJobSummary


@dataclass(frozen=True, slots=True)
class SyncDatasetStatusView:
    """Operational dataset view preserving independent config, activity, health, and freshness."""

    dataset_kind: SyncDatasetKind
    target_code: str
    source_code: str
    display_label: str
    purpose: str
    configuration_status: DatasetConfigurationStatus
    execution_activity: DatasetExecutionActivity
    execution_health: DatasetExecutionHealth
    special_conditions: tuple[str, ...]
    schedule_enabled: bool
    schedule_timezone: str
    schedule_mode: DatasetScheduleMode
    schedule_summary: str
    next_scheduled_at: datetime | None
    next_incremental_at: datetime | None
    next_complete_reconciliation_at: datetime | None
    depends_on_dataset_kind: SyncDatasetKind | None
    dependency_note: str | None
    last_attempted_at: datetime | None
    last_attempted_status: SyncAttemptStatus | None
    last_succeeded_at: datetime | None
    consecutive_failures: int
    last_error_code: str | None
    last_error_summary: str | None
    # Catalogue freshness (WooCommerce)
    last_incremental_succeeded_at: datetime | None
    last_complete_reconciliation_at: datetime | None
    watermark_at: datetime | None
    latest_product_observed_at: datetime | None
    latest_product_observation_note: str | None
    price_tax_basis: str | None
    # Analytical coverage & freshness (GSC, GA4, Ads)
    managed_history_start_date: date | None
    last_requested_window: DateInterval | None
    last_completed_window: DateInterval | None
    max_observed_fact_date: date | None
    derived_coverage_intervals: tuple[DateInterval, ...]
    ads_campaign_coverage_intervals: tuple[DateInterval, ...]
    ads_product_coverage_intervals: tuple[DateInterval, ...]
    reporting_timezone: str | None
    coverage_note: str | None
    # Active execution state (supporting multiple queued jobs)
    running_job: SyncJobView | None
    queued_job_count: int
    next_queued_job: SyncJobView | None
    supported_manual_modes: tuple[ManualSyncMode, ...]


@dataclass(frozen=True, slots=True)
class SyncStoreGroupView:
    """Authorized store grouping of configured synchronization datasets."""

    source_code: str
    source_name: str
    price_tax_basis: str
    datasets: tuple[SyncDatasetStatusView, ...]


@dataclass(frozen=True, slots=True)
class SyncOperationalStatusView:
    """Top-level operational synchronization status snapshot."""

    server_time: datetime
    can_trigger_sync: bool
    overall_status: OverallSyncStatus
    dataset_health_status: DatasetHealthSummaryStatus
    configured_dataset_count: int
    active_job_count: int
    running_job_count: int
    queued_job_count: int
    attention_dataset_count: int
    worker_runtime: SyncWorkerObservabilitySummary
    stores: tuple[SyncStoreGroupView, ...]


@dataclass(frozen=True, slots=True)
class SyncJobHistoryPageView:
    """Authorized, server-paginated execution history page."""

    items: tuple[SyncJobView, ...]
    total: int
    page: int
    page_size: int


@dataclass(frozen=True, slots=True)
class SyncTriggerOutcomeView:
    """Result of requesting asynchronous execution for one configured dataset."""

    dataset_kind: SyncDatasetKind
    target_code: str
    source_code: str
    outcome: TriggerOutcomeKind
    job: SyncJobView | None
    accepted_jobs: tuple[SyncJobView, ...]
    superseded_job_ids: tuple[int, ...]
    parent_job_id: int | None
    chained_note: str | None
    execution_note: str


@dataclass(frozen=True, slots=True)
class SyncTriggerAllOutcomeView:
    """Aggregate result of a store-scoped Sync all request."""

    source_code: str
    correlation_id: str
    items: tuple[SyncTriggerOutcomeView, ...]
    enqueued_count: int
    reused_count: int
    superseded_count: int
    satisfied_by_parent_count: int
    skipped_count: int
    execution_note: str


_DATASET_LABELS: dict[SyncDatasetKind, tuple[str, str]] = {
    "woocommerce_products": (
        "WooCommerce Catalogue",
        "Product catalog snapshots, pricing, stock, SKU identifiers, and primary imagery.",
    ),
    "woocommerce_metadata": (
        "WooCommerce Metadata",
        "Authoritative category hierarchy and verified store price tax basis.",
    ),
    "wpml_localization": (
        "WPML Localization",
        "Multilingual localized product URLs and alias mappings for organic attribution.",
    ),
    "gsc": (
        "Google Search Console",
        "Daily organic search clicks, impressions, CTR, and average position by URL.",
    ),
    "ga4": (
        "Google Analytics 4",
        "Daily item-level ecommerce engagement, cart activity, purchases, and revenue.",
    ),
    "ads": (
        "Google Ads Shopping",
        "Combined daily campaign totals and Shopping product spend, clicks, and conversion value.",
    ),
}


def _opt_int(mapping: Mapping[str, object], *keys: str) -> int | None:
    for key in keys:
        val = mapping.get(key)
        if isinstance(val, bool):
            continue
        if isinstance(val, int):
            return val
        if isinstance(val, str) and val.isdigit():
            return int(val)
    return None


def _opt_date(mapping: Mapping[str, object], key: str) -> date | None:
    val = mapping.get(key)
    if isinstance(val, str) and val:
        try:
            return date.fromisoformat(val)
        except ValueError:
            return None
    return None


def extract_curated_job_summary(job: SyncJobRecord) -> CuratedJobSummary:
    """Project only allowlisted operational counters/window fields from params & result_summary."""
    params = job.params or {}
    res = job.result_summary or {}
    raw_chained = res.get("chained_job_ids")
    chained_ids: tuple[int, ...] = ()
    if isinstance(raw_chained, list):
        typed_chained = cast(list[object], raw_chained)
        chained_ids = tuple(
            int(item)
            for item in typed_chained
            if isinstance(item, int) and not isinstance(item, bool)
        )
    report_type_val = params.get("report_type") or res.get("report_type")
    tax_basis_val = res.get("price_tax_basis")
    return CuratedJobSummary(
        requested_date_start=_opt_date(params, "date_start"),
        requested_date_end=_opt_date(params, "date_end"),
        report_type=str(report_type_val) if isinstance(report_type_val, str) else None,
        fetched_count=_opt_int(
            res, "fetched", "rows_fetched", "categories_fetched", "validated_translations"
        ),
        imported_count=_opt_int(res, "imported", "campaign_total", "product_total"),
        created_count=_opt_int(res, "created"),
        updated_count=_opt_int(res, "updated"),
        unchanged_count=_opt_int(res, "unchanged"),
        deactivated_count=_opt_int(res, "deactivated"),
        chained_job_ids=chained_ids,
        price_tax_basis=str(tax_basis_val) if isinstance(tax_basis_val, str) else None,
    )


def _to_job_view(job: SyncJobRecord, *, now_utc: datetime) -> SyncJobView:
    elapsed: Decimal | None = None
    if job.status == "running" and job.started_at is not None:
        sec = max(0.0, (now_utc - job.started_at).total_seconds())
        elapsed = Decimal(f"{sec:.3f}")
    elif job.duration_seconds is not None:
        elapsed = job.duration_seconds
    sanitized_err = sanitize_error_summary(job.error_summary) if job.error_summary else None
    return SyncJobView(
        job_id=job.id,
        dataset_kind=job.dataset_kind,
        target_code=job.target_code,
        source_code=job.source_code,
        mode=job.mode,
        trigger_kind=job.trigger_kind,
        triggered_by_principal_id=job.triggered_by_principal_id,
        correlation_id=job.correlation_id,
        status=job.status,
        attempt=job.attempt,
        max_attempts=job.max_attempts,
        created_at=job.created_at,
        available_at=job.available_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
        duration_seconds=job.duration_seconds,
        elapsed_seconds=elapsed,
        error_code=job.error_code,
        error_summary=sanitized_err,
        native_run_refs=job.native_run_refs,
        summary=extract_curated_job_summary(job),
    )


def _compute_next_daily_slot(
    *,
    policy: SyncSchedulePolicy,
    now_utc: datetime,
) -> datetime | None:
    if policy.daily_hour is None:
        return None
    tz = ZoneInfo(policy.schedule_timezone or OPERATIONAL_SCHEDULE_TIMEZONE)
    local_now = now_utc.astimezone(tz)
    candidate = datetime.combine(
        local_now.date(),
        time(hour=policy.daily_hour, minute=policy.daily_minute),
        tzinfo=tz,
    )
    if candidate <= local_now:
        candidate = datetime.combine(
            local_now.date() + timedelta(days=1),
            time(hour=policy.daily_hour, minute=policy.daily_minute),
            tzinfo=tz,
        )
    return candidate.astimezone(UTC)


def _parse_intervals_from_metadata(
    meta: Mapping[str, object],
    key: str,
) -> tuple[DateInterval, ...]:
    raw = meta.get(key)
    if not isinstance(raw, list):
        return ()
    out: list[DateInterval] = []
    for item in cast(list[object], raw):
        if isinstance(item, Mapping):
            typed_map = cast(Mapping[str, object], item)
            if "start" in typed_map and "end" in typed_map:
                out.append(DateInterval.from_dict(typed_map))
    return tuple(out)


def _principal_allows_state(principal: PrincipalContext, state: SyncDatasetState) -> bool:
    if not principal.allows_source(state.source_code):
        return False
    if state.dataset_kind == "gsc":
        return principal.allows_gsc_property(state.target_code)
    if state.dataset_kind == "ga4":
        return principal.allows_ga4_property(state.target_code)
    if state.dataset_kind == "ads":
        return principal.allows_ads_account(state.target_code)
    return True


def _build_schedule_summary(
    dataset_kind: SyncDatasetKind,
    policy: SyncSchedulePolicy,
    reporting_tz: str | None,
) -> tuple[DatasetScheduleMode, str]:
    tz_label = policy.schedule_timezone or OPERATIONAL_SCHEDULE_TIMEZONE
    if dataset_kind in ("woocommerce_metadata", "wpml_localization"):
        return (
            "dependency_chained",
            "Runs automatically after successful complete WooCommerce reconciliation.",
        )
    if dataset_kind == "woocommerce_products":
        parts: list[str] = []
        if policy.interval_minutes is not None:
            parts.append(
                f"Incremental every {policy.interval_minutes} min "
                f"({policy.overlap_minutes} min overlap)"
            )
        if policy.daily_hour is not None:
            parts.append(
                f"nightly complete at {policy.daily_hour:02d}:{policy.daily_minute:02d} {tz_label}"
            )
        return ("interval_and_nightly", " + ".join(parts) if parts else "Manual only")

    slot = (
        f"{policy.daily_hour:02d}:{policy.daily_minute:02d} {tz_label}"
        if policy.daily_hour is not None
        else tz_label
    )
    lag = policy.availability_lag_days
    win = policy.rolling_window_days or 1
    oldest = lag + win - 1
    tz_suffix = f" ({reporting_tz})" if reporting_tz else ""
    extra = ", report=all" if dataset_kind == "ads" else ""
    return (
        "daily_rolling",
        f"Daily at {slot} · rolling T-{oldest}..T-{lag}{tz_suffix}{extra}",
    )


class SyncOperationsService:
    """Orchestrates authorized read-only sync status/history and controlled manual enqueues."""

    def __init__(
        self,
        *,
        sync_repository: SyncStateRepository,
        metadata_lookup: SyncSchedulingMetadataLookup,
        default_principal: PrincipalContext,
        worker_stale_seconds: int = 90,
    ) -> None:
        self._repo = sync_repository
        self._metadata = metadata_lookup
        self._default_principal = default_principal
        self._worker_stale_seconds = worker_stale_seconds

    async def get_operational_status(
        self,
        *,
        source_code: str | None = None,
        principal: PrincipalContext | None = None,
        now_utc: datetime | None = None,
    ) -> SyncOperationalStatusView:
        """Return authorized operational status grouped by store with worker runtime evidence."""
        caller = principal or self._default_principal
        now = now_utc or datetime.now(UTC)

        if source_code is not None:
            caller.require_source(source_code)

        all_states = await self._repo.list_dataset_states(source_code=source_code)
        authorized_states = tuple(s for s in all_states if _principal_allows_state(caller, s))
        authorized_sources = tuple(sorted({s.source_code for s in authorized_states}))

        active_jobs = await self._repo.list_active_jobs(source_codes=authorized_sources)
        store_meta_list = await self._repo.list_store_metadata(source_codes=authorized_sources)
        store_meta_by_code: dict[str, SyncStoreMetadata] = {
            m.source_code: m for m in store_meta_list
        }
        worker_records = await self._repo.list_worker_runtimes()
        worker_obs = classify_worker_runtime(
            worker_records,
            now_utc=now,
            stale_seconds=self._worker_stale_seconds,
        )

        # Index active jobs by (dataset_kind, target_code), enforcing dataset-level authorization.
        authorized_keys = {(s.dataset_kind, s.target_code) for s in authorized_states}
        running_by_key: dict[tuple[SyncDatasetKind, str], SyncJobRecord] = {}
        queued_by_key: dict[tuple[SyncDatasetKind, str], list[SyncJobRecord]] = {}
        for job in active_jobs:
            key = (job.dataset_kind, job.target_code)
            if key not in authorized_keys:
                continue
            if job.status == "running":
                running_by_key[key] = job
            elif job.status == "queued":
                queued_by_key.setdefault(key, []).append(job)

        grouped: dict[str, list[SyncDatasetStatusView]] = {}
        attention_count = 0
        running_total = 0
        queued_total = 0

        for state in authorized_states:
            key = (state.dataset_kind, state.target_code)
            store_meta = store_meta_by_code.get(state.source_code)
            policy = SyncSchedulePolicy.from_dict(state.schedule_policy)
            reporting_tz = (
                str(state.state_metadata.get("reporting_timezone"))
                if state.state_metadata.get("reporting_timezone")
                else (GSC_REPORTING_TIMEZONE if state.dataset_kind == "gsc" else None)
            )
            sched_mode, sched_summary = _build_schedule_summary(
                state.dataset_kind, policy, reporting_tz
            )
            running_job = running_by_key.get(key)
            queued_list = queued_by_key.get(key, [])
            if running_job is not None:
                running_total += 1
            queued_total += len(queued_list)

            tax_basis = store_meta.price_tax_basis if store_meta else None
            special: list[str] = []
            if (
                state.dataset_kind in ("woocommerce_products", "woocommerce_metadata")
                and tax_basis == "uncertain_pending_reconciliation"
            ):
                special.append("tax_reconciliation_required")
            if state.dataset_kind == "woocommerce_products" and state.watermark_at is None:
                special.append("watermark_uninitialized")

            config_status: DatasetConfigurationStatus
            if "tax_reconciliation_required" in special:
                config_status = "tax_reconciliation_required"
            elif state.last_succeeded_at is None or "watermark_uninitialized" in special:
                config_status = "pending_initial_sync"
            else:
                config_status = "configured"

            exec_activity: DatasetExecutionActivity = (
                "running" if running_job is not None else ("queued" if queued_list else "idle")
            )

            # Execution health is independent of current activity: never hide an unresolved failure.
            exec_health: DatasetExecutionHealth
            if state.consecutive_failures >= 2 or state.last_attempted_status in (
                "failed",
                "aborted",
            ):
                exec_health = "failing"
            elif (
                state.consecutive_failures == 1
                or state.last_attempted_status == "attention_required"
            ):
                exec_health = "degraded"
            elif state.last_succeeded_at is not None:
                exec_health = "healthy"
            else:
                exec_health = "never_run"

            if exec_health in ("failing", "degraded") or "tax_reconciliation_required" in special:
                attention_count += 1

            # Schedule timestamps: never expose fixed reference times for chained datasets.
            is_chained = state.dataset_kind in ("woocommerce_metadata", "wpml_localization")
            next_sched: datetime | None = (
                None if is_chained else (state.next_scheduled_at if state.enabled else None)
            )
            next_inc: datetime | None = (
                state.next_scheduled_at
                if (state.dataset_kind == "woocommerce_products" and state.enabled)
                else None
            )
            next_comp: datetime | None = (
                _compute_next_daily_slot(policy=policy, now_utc=now)
                if (state.dataset_kind == "woocommerce_products" and state.enabled)
                else None
            )

            last_req_win = (
                DateInterval(
                    start=state.last_requested_date_start,
                    end=state.last_requested_date_end,
                )
                if state.last_requested_date_start and state.last_requested_date_end
                else None
            )
            last_comp_win = (
                DateInterval(
                    start=state.last_completed_date_start,
                    end=state.last_completed_date_end,
                )
                if state.last_completed_date_start and state.last_completed_date_end
                else None
            )

            coverage_note: str | None = None
            if state.dataset_kind == "gsc":
                coverage_note = (
                    "Acquired date windows reflect successful API requests; empty responses do "
                    "not confirm finalized zero-activity dates."
                )
            elif state.dataset_kind == "ads":
                coverage_note = (
                    "Combined coverage reflects dates where both campaign and Shopping product "
                    "snapshots succeeded."
                )

            label, purpose = _DATASET_LABELS[state.dataset_kind]
            is_woo_products = state.dataset_kind == "woocommerce_products"
            ds_view = SyncDatasetStatusView(
                dataset_kind=state.dataset_kind,
                target_code=state.target_code,
                source_code=state.source_code,
                display_label=label,
                purpose=purpose,
                configuration_status=config_status,
                execution_activity=exec_activity,
                execution_health=exec_health,
                special_conditions=tuple(special),
                schedule_enabled=state.enabled,
                schedule_timezone=policy.schedule_timezone,
                schedule_mode=sched_mode,
                schedule_summary=sched_summary,
                next_scheduled_at=next_sched,
                next_incremental_at=next_inc,
                next_complete_reconciliation_at=next_comp,
                depends_on_dataset_kind=("woocommerce_products" if is_chained else None),
                dependency_note=(
                    "Triggered atomically upon successful complete WooCommerce reconciliation."
                    if is_chained
                    else None
                ),
                last_attempted_at=state.last_attempted_at,
                last_attempted_status=state.last_attempted_status,
                last_succeeded_at=state.last_succeeded_at,
                consecutive_failures=state.consecutive_failures,
                last_error_code=state.last_error_code,
                last_error_summary=(
                    sanitize_error_summary(state.last_error_summary)
                    if state.last_error_summary
                    else None
                ),
                last_incremental_succeeded_at=state.last_incremental_succeeded_at,
                last_complete_reconciliation_at=state.last_complete_reconciliation_at,
                watermark_at=state.watermark_at,
                latest_product_observed_at=(
                    store_meta.latest_product_observed_at
                    if (is_woo_products and store_meta)
                    else None
                ),
                latest_product_observation_note=(
                    "Most recent individual product observation timestamp; not a global "
                    "catalogue freshness guarantee."
                    if is_woo_products
                    else None
                ),
                price_tax_basis=(
                    tax_basis
                    if state.dataset_kind in ("woocommerce_products", "woocommerce_metadata")
                    else None
                ),
                managed_history_start_date=state.managed_history_start_date,
                last_requested_window=last_req_win,
                last_completed_window=last_comp_win,
                max_observed_fact_date=state.max_observed_fact_date,
                derived_coverage_intervals=state.derived_coverage_intervals,
                ads_campaign_coverage_intervals=(
                    _parse_intervals_from_metadata(
                        state.state_metadata, "campaign_coverage_intervals"
                    )
                    if state.dataset_kind == "ads"
                    else ()
                ),
                ads_product_coverage_intervals=(
                    _parse_intervals_from_metadata(
                        state.state_metadata, "product_coverage_intervals"
                    )
                    if state.dataset_kind == "ads"
                    else ()
                ),
                reporting_timezone=reporting_tz,
                coverage_note=coverage_note,
                running_job=_to_job_view(running_job, now_utc=now) if running_job else None,
                queued_job_count=len(queued_list),
                next_queued_job=(
                    _to_job_view(queued_list[0], now_utc=now) if queued_list else None
                ),
                supported_manual_modes=(
                    ("default", "complete") if is_woo_products else ("default",)
                ),
            )
            grouped.setdefault(state.source_code, []).append(ds_view)

        stores = tuple(
            SyncStoreGroupView(
                source_code=sc,
                source_name=(
                    store_meta_by_code[sc].source_name if sc in store_meta_by_code else sc
                ),
                price_tax_basis=(
                    store_meta_by_code[sc].price_tax_basis
                    if sc in store_meta_by_code
                    else "unspecified"
                ),
                datasets=tuple(grouped[sc]),
            )
            for sc in sorted(grouped)
        )

        active_total = running_total + queued_total
        worker_available = worker_obs.status in ("available_idle", "available_executing")
        any_schedule_enabled = any(s.enabled for s in authorized_states)

        dataset_health: DatasetHealthSummaryStatus
        if attention_count > 0:
            dataset_health = "attention_required"
        elif authorized_states:
            dataset_health = "healthy"
        else:
            dataset_health = "idle"

        # Overall operational status explicitly distinguishes dataset health from worker
        # availability: healthy datasets never claim overall "healthy" if the worker is
        # unavailable while schedules are enabled or jobs are waiting.
        overall: OverallSyncStatus
        if attention_count > 0:
            overall = "attention_required"
        elif not worker_available and (active_total > 0 or any_schedule_enabled):
            overall = "worker_unavailable"
        elif active_total > 0:
            overall = "syncing"
        elif authorized_states:
            overall = "healthy" if worker_available else "worker_unavailable"
        else:
            overall = "idle"

        return SyncOperationalStatusView(
            server_time=now,
            can_trigger_sync=caller.can_trigger_sync,
            overall_status=overall,
            dataset_health_status=dataset_health,
            configured_dataset_count=len(authorized_states),
            active_job_count=active_total,
            running_job_count=running_total,
            queued_job_count=queued_total,
            attention_dataset_count=attention_count,
            worker_runtime=worker_obs,
            stores=stores,
        )

    async def list_job_history(
        self,
        *,
        source_code: str | None = None,
        dataset_kind: SyncDatasetKind | None = None,
        target_code: str | None = None,
        status: SyncJobStatus | None = None,
        page: int = 1,
        page_size: int = 20,
        principal: PrincipalContext | None = None,
        now_utc: datetime | None = None,
    ) -> SyncJobHistoryPageView:
        """Return server-paginated, authorization-filtered synchronization execution history."""
        caller = principal or self._default_principal
        now = now_utc or datetime.now(UTC)

        if source_code is not None:
            caller.require_source(source_code)

        all_states = await self._repo.list_dataset_states(source_code=source_code)
        authorized_pairs: tuple[tuple[SyncDatasetKind, str], ...] = tuple(
            (s.dataset_kind, s.target_code)
            for s in all_states
            if _principal_allows_state(caller, s)
        )
        if not authorized_pairs:
            return SyncJobHistoryPageView(items=(), total=0, page=page, page_size=page_size)

        if (
            dataset_kind is not None
            and target_code is not None
            and (dataset_kind, target_code) not in authorized_pairs
        ):
            raise AnalyticalAuthorizationError(
                f"Principal '{caller.principal_id}' is not authorized for "
                f"dataset '{dataset_kind}:{target_code}'."
            )

        rows, total = await self._repo.list_jobs_page(
            allowed_pairs=authorized_pairs,
            source_code=source_code,
            dataset_kind=dataset_kind,
            target_code=target_code,
            status=status,
            page=page,
            page_size=page_size,
        )
        return SyncJobHistoryPageView(
            items=tuple(_to_job_view(r, now_utc=now) for r in rows),
            total=total,
            page=page,
            page_size=page_size,
        )

    async def _require_parent_and_dependents_authorized(
        self,
        caller: PrincipalContext,
        source_code: str,
    ) -> None:
        """Ensure a parent catalogue job cannot implicitly schedule unauthorized dependents."""
        caller.require_source(source_code)
        store_states = await self._repo.list_dataset_states(source_code=source_code)
        for dep in store_states:
            if dep.dataset_kind in (
                "woocommerce_metadata",
                "wpml_localization",
            ) and not _principal_allows_state(caller, dep):
                raise AnalyticalAuthorizationError(
                    f"Principal '{caller.principal_id}' is not authorized for implicit "
                    f"dependent dataset '{dep.dataset_kind}:{dep.target_code}'."
                )

    async def _find_active_parent_complete_job(
        self,
        source_code: str,
    ) -> SyncJobRecord | None:
        active = await self._repo.list_active_jobs(source_codes=(source_code,))
        for job in active:
            if (
                job.dataset_kind == "woocommerce_products"
                and job.target_code == source_code
                and job.mode in ("complete", "tax_reconcile")
            ):
                return job
        return None

    async def trigger_dataset(
        self,
        *,
        dataset_kind: SyncDatasetKind,
        target_code: str,
        mode: ManualSyncMode = "default",
        correlation_id: str | None = None,
        principal: PrincipalContext | None = None,
        now_utc: datetime | None = None,
    ) -> SyncTriggerOutcomeView:
        """Enqueue a policy-bounded asynchronous synchronization job for one dataset."""
        caller = principal or self._default_principal
        caller.require_sync_trigger()
        now = now_utc or datetime.now(UTC)
        corr = correlation_id or f"manual-{uuid.uuid4().hex[:12]}"

        if mode == "complete" and dataset_kind != "woocommerce_products":
            raise SyncValidationError(
                "Explicit 'complete' mode is supported only for 'woocommerce_products'."
            )

        state = await self._repo.get_dataset_state(
            dataset_kind=dataset_kind,
            target_code=target_code,
        )
        if state is None:
            raise SyncTargetNotFoundError(
                f"Synchronization dataset '{dataset_kind}:{target_code}' is not configured."
            )
        if not _principal_allows_state(caller, state):
            raise AnalyticalAuthorizationError(
                f"Principal '{caller.principal_id}' is not authorized to trigger "
                f"'{dataset_kind}:{target_code}'."
            )

        if dataset_kind == "woocommerce_products":
            return await self._trigger_woocommerce_products(
                state=state,
                requested_mode=mode,
                caller=caller,
                correlation_id=corr,
                now=now,
            )

        if dataset_kind in ("woocommerce_metadata", "wpml_localization"):
            return await self._trigger_catalogue_dependent(
                state=state,
                caller=caller,
                correlation_id=corr,
                now=now,
            )

        return await self._trigger_analytical(
            state=state,
            caller=caller,
            correlation_id=corr,
            now=now,
        )

    async def _trigger_woocommerce_products(
        self,
        *,
        state: SyncDatasetState,
        requested_mode: ManualSyncMode,
        caller: PrincipalContext,
        correlation_id: str,
        now: datetime,
    ) -> SyncTriggerOutcomeView:
        policy = SyncSchedulePolicy.from_dict(state.schedule_policy)
        tax_basis: PriceTaxBasis = await self._metadata.get_source_price_tax_basis(
            state.source_code
        )
        if requested_mode == "complete":
            job_mode: SyncJobMode = (
                "tax_reconcile" if tax_basis == "uncertain_pending_reconciliation" else "complete"
            )
            params: dict[str, object] = {"reason": "manual_complete_reconciliation"}
            priority = (
                PRIORITY_TAX_RECONCILE
                if job_mode == "tax_reconcile"
                else PRIORITY_COMPLETE_CATALOGUE
            )
        elif tax_basis == "uncertain_pending_reconciliation":
            job_mode = "tax_reconcile"
            params = {"reason": "tax_basis_uncertain_pending_reconciliation"}
            priority = PRIORITY_TAX_RECONCILE
        else:
            plan = plan_woocommerce_acquisition(
                now_utc=now,
                watermark_at=state.watermark_at,
                policy=policy,
            )
            job_mode = plan.mode
            params = {"reason": plan.reason}
            priority = (
                PRIORITY_COMPLETE_CATALOGUE if job_mode == "complete" else PRIORITY_CURRENT_REFRESH
            )

        if job_mode in ("complete", "tax_reconcile"):
            await self._require_parent_and_dependents_authorized(caller, state.source_code)

        outcome = await self._repo.enqueue_job(
            dataset_kind="woocommerce_products",
            target_code=state.target_code,
            source_code=state.source_code,
            mode=job_mode,
            params=params,
            trigger_kind="manual",
            triggered_by_principal_id=caller.principal_id,
            correlation_id=correlation_id,
            priority=priority,
            max_attempts=policy.max_attempts,
        )
        job_view = _to_job_view(outcome.job, now_utc=now)
        chained_note = (
            "WooCommerce metadata and WPML localization will chain atomically upon completion."
            if outcome.job.mode in ("complete", "tax_reconcile")
            else None
        )
        return SyncTriggerOutcomeView(
            dataset_kind=state.dataset_kind,
            target_code=state.target_code,
            source_code=state.source_code,
            outcome=outcome.action,
            job=job_view,
            accepted_jobs=(job_view,),
            superseded_job_ids=outcome.superseded_job_ids,
            parent_job_id=None,
            chained_note=chained_note,
            execution_note=(
                "Accepted for asynchronous worker execution; acquisition has not yet completed."
            ),
        )

    async def _trigger_catalogue_dependent(
        self,
        *,
        state: SyncDatasetState,
        caller: PrincipalContext,
        correlation_id: str,
        now: datetime,
    ) -> SyncTriggerOutcomeView:
        # Mandatory dependency guard: never bypass an active complete/tax_reconcile parent.
        active_parent = await self._find_active_parent_complete_job(state.source_code)
        if active_parent is not None:
            return SyncTriggerOutcomeView(
                dataset_kind=state.dataset_kind,
                target_code=state.target_code,
                source_code=state.source_code,
                outcome="satisfied_by_parent",
                job=None,
                accepted_jobs=(),
                superseded_job_ids=(),
                parent_job_id=active_parent.id,
                chained_note=(
                    f"Will chain atomically when WooCommerce complete reconciliation "
                    f"job #{active_parent.id} succeeds."
                ),
                execution_note=(
                    "No independent child job enqueued; dependent execution is gated on "
                    f"parent job #{active_parent.id}."
                ),
            )

        # WPML localization requires a completed catalogue reconciliation first.
        if state.dataset_kind == "wpml_localization":
            parent_state = await self._repo.get_dataset_state(
                dataset_kind="woocommerce_products",
                target_code=state.source_code,
            )
            if parent_state is not None and parent_state.last_complete_reconciliation_at is None:
                parent_outcome = await self._trigger_woocommerce_products(
                    state=parent_state,
                    requested_mode="complete",
                    caller=caller,
                    correlation_id=correlation_id,
                    now=now,
                )
                assert parent_outcome.job is not None
                return SyncTriggerOutcomeView(
                    dataset_kind=state.dataset_kind,
                    target_code=state.target_code,
                    source_code=state.source_code,
                    outcome="satisfied_by_parent",
                    job=None,
                    accepted_jobs=(parent_outcome.job,),
                    superseded_job_ids=parent_outcome.superseded_job_ids,
                    parent_job_id=parent_outcome.job.job_id,
                    chained_note=(
                        "Catalogue complete reconciliation has not completed yet; enqueued "
                        f"parent job #{parent_outcome.job.job_id} which will chain WPML "
                        "localization atomically on success."
                    ),
                    execution_note=(
                        "Accepted parent complete reconciliation for asynchronous worker "
                        "execution; WPML localization will chain upon parent completion."
                    ),
                )

        policy = SyncSchedulePolicy.from_dict(state.schedule_policy)
        job_mode: SyncJobMode = (
            "metadata" if state.dataset_kind == "woocommerce_metadata" else "complete"
        )
        try:
            outcome = await self._repo.enqueue_job(
                dataset_kind=state.dataset_kind,
                target_code=state.target_code,
                source_code=state.source_code,
                mode=job_mode,
                params={"reason": f"manual_{state.dataset_kind}"},
                trigger_kind="manual",
                triggered_by_principal_id=caller.principal_id,
                correlation_id=correlation_id,
                priority=PRIORITY_CURRENT_REFRESH,
                max_attempts=policy.max_attempts,
            )
        except SyncParentDependencyActiveError as exc:
            return SyncTriggerOutcomeView(
                dataset_kind=state.dataset_kind,
                target_code=state.target_code,
                source_code=state.source_code,
                outcome="satisfied_by_parent",
                job=None,
                accepted_jobs=(),
                superseded_job_ids=(),
                parent_job_id=exc.parent_job_id,
                chained_note=(
                    f"Will chain atomically when WooCommerce complete reconciliation "
                    f"job #{exc.parent_job_id} succeeds."
                ),
                execution_note=(
                    "No independent child job enqueued; dependent execution is gated on "
                    f"concurrently active parent job #{exc.parent_job_id}."
                ),
            )
        job_view = _to_job_view(outcome.job, now_utc=now)
        return SyncTriggerOutcomeView(
            dataset_kind=state.dataset_kind,
            target_code=state.target_code,
            source_code=state.source_code,
            outcome=outcome.action,
            job=job_view,
            accepted_jobs=(job_view,),
            superseded_job_ids=outcome.superseded_job_ids,
            parent_job_id=None,
            chained_note=None,
            execution_note=(
                "Accepted for asynchronous worker execution; acquisition has not yet completed."
            ),
        )

    async def _trigger_analytical(
        self,
        *,
        state: SyncDatasetState,
        caller: PrincipalContext,
        correlation_id: str,
        now: datetime,
    ) -> SyncTriggerOutcomeView:
        policy = SyncSchedulePolicy.from_dict(state.schedule_policy)
        reporting_tz = await self._metadata.get_reporting_timezone(
            dataset_kind=state.dataset_kind,
            target_code=state.target_code,
        )
        plan = plan_analytical_sync_windows(
            now_utc=now,
            reporting_timezone=reporting_tz,
            policy=policy,
            covered_intervals=state.derived_coverage_intervals,
            managed_history_start=state.managed_history_start_date,
        )

        accepted_views: list[SyncJobView] = []
        superseded: list[int] = []
        primary_action: TriggerOutcomeKind = "enqueued"
        for idx, planned in enumerate(plan.planned_acquisitions):
            job_mode: SyncJobMode = planned.mode
            interval = planned.window
            prio = PRIORITY_CURRENT_REFRESH if job_mode == "rolling" else PRIORITY_CATCHUP_OR_GAP
            params: dict[str, object] = {
                "date_start": interval.start.isoformat(),
                "date_end": interval.end.isoformat(),
                "reason": planned.reason,
            }
            if state.dataset_kind == "ads":
                params["report_type"] = "all"
            enq = await self._repo.enqueue_job(
                dataset_kind=state.dataset_kind,
                target_code=state.target_code,
                source_code=state.source_code,
                mode=job_mode,
                params=params,
                trigger_kind="manual",
                triggered_by_principal_id=caller.principal_id,
                correlation_id=correlation_id,
                priority=prio,
                max_attempts=policy.max_attempts,
            )
            if idx == 0:
                primary_action = enq.action
            accepted_views.append(_to_job_view(enq.job, now_utc=now))
            superseded.extend(enq.superseded_job_ids)

        return SyncTriggerOutcomeView(
            dataset_kind=state.dataset_kind,
            target_code=state.target_code,
            source_code=state.source_code,
            outcome=primary_action,
            job=accepted_views[0] if accepted_views else None,
            accepted_jobs=tuple(accepted_views),
            superseded_job_ids=tuple(superseded),
            parent_job_id=None,
            chained_note=None,
            execution_note=(
                f"Accepted {len(accepted_views)} bounded job(s) for asynchronous worker execution; "
                "acquisition has not yet completed."
            ),
        )

    async def trigger_store_all(
        self,
        *,
        source_code: str,
        correlation_id: str | None = None,
        principal: PrincipalContext | None = None,
        now_utc: datetime | None = None,
    ) -> SyncTriggerAllOutcomeView:
        """Enqueue a coherent store-scoped current refresh across all authorized datasets.

        1. Complete WooCommerce catalogue reconciliation (including tax-basis handling).
        2. Success-dependent WooCommerce metadata & WPML localization satisfied via parent chain.
        3. Independent GSC, GA4, and Ads rolling acquisitions + bounded catch-up.
        """
        caller = principal or self._default_principal
        caller.require_sync_trigger()
        caller.require_source(source_code)
        now = now_utc or datetime.now(UTC)
        corr = correlation_id or f"sync-all-{uuid.uuid4().hex[:12]}"

        # Resolve ALL configured and authorized scope BEFORE enqueueing any job.
        store_states = await self._repo.list_dataset_states(source_code=source_code)
        if not store_states:
            raise SyncTargetNotFoundError(
                f"No synchronization datasets are configured for store '{source_code}'."
            )
        authorized_states = tuple(s for s in store_states if _principal_allows_state(caller, s))
        if not authorized_states:
            raise AnalyticalAuthorizationError(
                f"Principal '{caller.principal_id}' is not authorized for any dataset "
                f"in store '{source_code}'."
            )

        by_kind: dict[SyncDatasetKind, list[SyncDatasetState]] = {}
        for st in authorized_states:
            by_kind.setdefault(st.dataset_kind, []).append(st)

        # If WooCommerce products is present, validate implicit dependent auth before enqueueing.
        if "woocommerce_products" in by_kind:
            await self._require_parent_and_dependents_authorized(caller, source_code)

        # Build the full atomic batch plan before opening the single write transaction.
        batch_requests: list[SyncEnqueueRequest] = []
        # Map each dataset to the indices in batch_requests that belong to it.
        dataset_req_slices: list[tuple[SyncDatasetState, list[int]]] = []
        has_woo_products = bool(by_kind.get("woocommerce_products"))

        # 1. Complete WooCommerce catalogue reconciliation (or tax_reconcile)
        for woo_state in by_kind.get("woocommerce_products", ()):
            policy = SyncSchedulePolicy.from_dict(woo_state.schedule_policy)
            tax_basis: PriceTaxBasis = await self._metadata.get_source_price_tax_basis(
                woo_state.source_code
            )
            job_mode: SyncJobMode = (
                "tax_reconcile" if tax_basis == "uncertain_pending_reconciliation" else "complete"
            )
            priority = (
                PRIORITY_TAX_RECONCILE
                if job_mode == "tax_reconcile"
                else PRIORITY_COMPLETE_CATALOGUE
            )
            idx = len(batch_requests)
            batch_requests.append(
                SyncEnqueueRequest(
                    dataset_kind="woocommerce_products",
                    target_code=woo_state.target_code,
                    source_code=woo_state.source_code,
                    mode=job_mode,
                    params={"reason": "manual_sync_all_complete_reconciliation"},
                    trigger_kind="manual",
                    triggered_by_principal_id=caller.principal_id,
                    correlation_id=corr,
                    priority=priority,
                    max_attempts=policy.max_attempts,
                )
            )
            dataset_req_slices.append((woo_state, [idx]))

        # 2. Success-dependent metadata & WPML localization
        for dep_kind in ("woocommerce_metadata", "wpml_localization"):
            for dep_state in by_kind.get(dep_kind, ()):
                if has_woo_products:
                    dataset_req_slices.append((dep_state, []))
                else:
                    policy = SyncSchedulePolicy.from_dict(dep_state.schedule_policy)
                    dep_mode: SyncJobMode = (
                        "metadata"
                        if dep_state.dataset_kind == "woocommerce_metadata"
                        else "complete"
                    )
                    idx = len(batch_requests)
                    batch_requests.append(
                        SyncEnqueueRequest(
                            dataset_kind=dep_state.dataset_kind,
                            target_code=dep_state.target_code,
                            source_code=dep_state.source_code,
                            mode=dep_mode,
                            params={"reason": f"manual_sync_all_{dep_state.dataset_kind}"},
                            trigger_kind="manual",
                            triggered_by_principal_id=caller.principal_id,
                            correlation_id=corr,
                            priority=PRIORITY_CURRENT_REFRESH,
                            max_attempts=policy.max_attempts,
                        )
                    )
                    dataset_req_slices.append((dep_state, [idx]))

        # 3. Independent analytical datasets (remain eligible even if WooCommerce later fails)
        for analytical_kind in ("gsc", "ga4", "ads"):
            for an_state in by_kind.get(analytical_kind, ()):
                policy = SyncSchedulePolicy.from_dict(an_state.schedule_policy)
                reporting_tz = await self._metadata.get_reporting_timezone(
                    dataset_kind=an_state.dataset_kind,
                    target_code=an_state.target_code,
                )
                plan = plan_analytical_sync_windows(
                    now_utc=now,
                    reporting_timezone=reporting_tz,
                    policy=policy,
                    covered_intervals=an_state.derived_coverage_intervals,
                    managed_history_start=an_state.managed_history_start_date,
                )
                indices: list[int] = []
                for planned in plan.planned_acquisitions:
                    an_mode: SyncJobMode = planned.mode
                    an_prio = (
                        PRIORITY_CURRENT_REFRESH
                        if an_mode == "rolling"
                        else PRIORITY_CATCHUP_OR_GAP
                    )
                    an_params: dict[str, object] = {
                        "date_start": planned.window.start.isoformat(),
                        "date_end": planned.window.end.isoformat(),
                        "reason": planned.reason,
                    }
                    if an_state.dataset_kind == "ads":
                        an_params["report_type"] = "all"
                    indices.append(len(batch_requests))
                    batch_requests.append(
                        SyncEnqueueRequest(
                            dataset_kind=an_state.dataset_kind,
                            target_code=an_state.target_code,
                            source_code=an_state.source_code,
                            mode=an_mode,
                            params=an_params,
                            trigger_kind="manual",
                            triggered_by_principal_id=caller.principal_id,
                            correlation_id=corr,
                            priority=an_prio,
                            max_attempts=policy.max_attempts,
                        )
                    )
                dataset_req_slices.append((an_state, indices))

        # Execute the entire aggregate store refresh atomically in ONE PostgreSQL transaction.
        batch_outcomes = await self._repo.enqueue_jobs_atomic(batch_requests)

        items: list[SyncTriggerOutcomeView] = []
        woo_parent_job_id: int | None = None
        for st, indices in dataset_req_slices:
            if st.dataset_kind == "woocommerce_products" and indices:
                enq = batch_outcomes[indices[0]]
                job_view = _to_job_view(enq.job, now_utc=now)
                woo_parent_job_id = job_view.job_id
                items.append(
                    SyncTriggerOutcomeView(
                        dataset_kind=st.dataset_kind,
                        target_code=st.target_code,
                        source_code=st.source_code,
                        outcome=enq.action,
                        job=job_view,
                        accepted_jobs=(job_view,),
                        superseded_job_ids=enq.superseded_job_ids,
                        parent_job_id=None,
                        chained_note=(
                            "WooCommerce metadata and WPML localization will chain atomically "
                            "upon completion."
                        ),
                        execution_note=(
                            "Accepted for asynchronous worker execution; acquisition has not "
                            "yet completed."
                        ),
                    )
                )
            elif not indices and st.dataset_kind in ("woocommerce_metadata", "wpml_localization"):
                items.append(
                    SyncTriggerOutcomeView(
                        dataset_kind=st.dataset_kind,
                        target_code=st.target_code,
                        source_code=st.source_code,
                        outcome="satisfied_by_parent",
                        job=None,
                        accepted_jobs=(),
                        superseded_job_ids=(),
                        parent_job_id=woo_parent_job_id,
                        chained_note=(
                            f"Will chain atomically when WooCommerce complete reconciliation "
                            f"job #{woo_parent_job_id} succeeds."
                        ),
                        execution_note=(
                            "Satisfied through parent WooCommerce complete reconciliation "
                            f"job #{woo_parent_job_id}; will not bypass parent retry/failure."
                        ),
                    )
                )
            elif indices:
                accepted_views = tuple(
                    _to_job_view(batch_outcomes[i].job, now_utc=now) for i in indices
                )
                superseded_all: list[int] = []
                for i in indices:
                    superseded_all.extend(batch_outcomes[i].superseded_job_ids)
                items.append(
                    SyncTriggerOutcomeView(
                        dataset_kind=st.dataset_kind,
                        target_code=st.target_code,
                        source_code=st.source_code,
                        outcome=batch_outcomes[indices[0]].action,
                        job=accepted_views[0],
                        accepted_jobs=accepted_views,
                        superseded_job_ids=tuple(superseded_all),
                        parent_job_id=None,
                        chained_note=None,
                        execution_note=(
                            f"Accepted {len(accepted_views)} bounded job(s) for asynchronous "
                            "worker execution; acquisition has not yet completed."
                        ),
                    )
                )

        enqueued_count = sum(1 for it in items if it.outcome == "enqueued")
        reused_count = sum(1 for it in items if it.outcome in ("deduplicated", "coalesced"))
        superseded_count = sum(1 for it in items if it.outcome == "superseded_existing")
        parent_count = sum(1 for it in items if it.outcome == "satisfied_by_parent")
        skipped_count = sum(1 for it in items if it.outcome == "skipped")

        return SyncTriggerAllOutcomeView(
            source_code=source_code,
            correlation_id=corr,
            items=tuple(items),
            enqueued_count=enqueued_count,
            reused_count=reused_count,
            superseded_count=superseded_count,
            satisfied_by_parent_count=parent_count,
            skipped_count=skipped_count,
            execution_note=(
                "Store refresh accepted for asynchronous worker execution; HTTP 202 indicates "
                "queue acceptance, not completed acquisition."
            ),
        )
