"""SQLAlchemy repositories for GSC properties, import runs, daily facts, and URL aliases."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import cast

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from product_intelligence.domain.gsc import (
    GscCatalogCandidate,
    GscConflictError,
    GscDailyAggregateRow,
    GscDataState,
    GscFactRecord,
    GscImportRunView,
    GscImportSummary,
    GscIngestionRepository,
    GscNotFoundError,
    GscPropertyConfig,
    GscPropertySourceKind,
    GscPropertyView,
    GscQueryRepository,
    GscSearchType,
    GscUrlAggregateRow,
    GscUrlAliasRecord,
    GscValidationError,
    NormalizedGscFactInput,
    SourceProductUrlAliasInput,
)
from product_intelligence.domain.policies import DEFAULT_ANALYTICAL_STATEMENT_TIMEOUT_MS
from product_intelligence.domain.products import IngestionStatus
from product_intelligence.domain.sync import SyncExecutionFence
from product_intelligence.infrastructure.db.catalog_lookups import (
    load_gsc_catalog_candidates,
    load_gsc_url_aliases,
)
from product_intelligence.infrastructure.db.gsc_lookup_cache import (
    get_shared_gsc_lookup_cache,
)
from product_intelligence.infrastructure.db.models import (
    GscImportRunModel,
    GscPageDailyFactModel,
    GscPropertyModel,
    SourceProductModel,
    SourceProductUrlAliasModel,
    SourceSystemModel,
)
from product_intelligence.infrastructure.db.session import open_readonly_session
from product_intelligence.infrastructure.db.sync_fencing import verify_execution_fence


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _to_property_config(model: GscPropertyModel) -> GscPropertyConfig:
    return GscPropertyConfig(
        property_code=model.property_code,
        display_name=model.display_name,
        site_url=model.site_url,
        canonical_hosts=tuple(str(h).lower() for h in model.canonical_hosts),
        snapshot_hosts=tuple(str(h).lower() for h in model.snapshot_hosts),
        eligible_source_codes=tuple(str(c) for c in model.eligible_source_codes),
        search_type=cast(GscSearchType, model.search_type),
        source_kind=cast(GscPropertySourceKind, model.source_kind),
    )


class SqlAlchemyGscIngestionRepository(GscIngestionRepository):
    """PostgreSQL implementation of GSC ingestion, snapshot replacement, and alias sync."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def upsert_property(self, config: GscPropertyConfig) -> GscPropertyConfig:
        async with self._session_factory() as session, session.begin():
            existing = await session.scalar(
                select(GscPropertyModel).where(
                    GscPropertyModel.property_code == config.property_code
                )
            )
            if existing is None:
                model = GscPropertyModel(
                    property_code=config.property_code,
                    display_name=config.display_name,
                    site_url=config.site_url,
                    canonical_hosts=[h.lower() for h in config.canonical_hosts],
                    snapshot_hosts=[h.lower() for h in config.snapshot_hosts],
                    eligible_source_codes=list(config.eligible_source_codes),
                    search_type=config.search_type,
                    source_kind=config.source_kind,
                )
                session.add(model)
                await session.flush()
                return _to_property_config(model)

            existing.display_name = config.display_name
            existing.site_url = config.site_url
            existing.canonical_hosts = [h.lower() for h in config.canonical_hosts]
            existing.snapshot_hosts = [h.lower() for h in config.snapshot_hosts]
            existing.eligible_source_codes = list(config.eligible_source_codes)
            existing.search_type = config.search_type
            existing.source_kind = config.source_kind
            await session.flush()
            return _to_property_config(existing)

    async def get_property(self, property_code: str) -> GscPropertyConfig | None:
        async with self._session_factory() as session:
            model = await session.scalar(
                select(GscPropertyModel).where(GscPropertyModel.property_code == property_code)
            )
            return _to_property_config(model) if model is not None else None

    async def record_failed_import(
        self,
        *,
        property_code: str,
        report_definition: str,
        fixture_name: str,
        date_start: date,
        date_end: date,
        search_type: GscSearchType,
        data_state: GscDataState,
        total_records: int,
        quality_metadata: dict[str, object],
        error_summary: str,
    ) -> int:
        async with self._session_factory() as session, session.begin():
            prop = await session.scalar(
                select(GscPropertyModel).where(GscPropertyModel.property_code == property_code)
            )
            if prop is None:
                raise GscNotFoundError(f"GSC property '{property_code}' is not configured.")
            now = _utc_now()
            run = GscImportRunModel(
                gsc_property_id=prop.id,
                report_definition=report_definition,
                fixture_name=fixture_name,
                date_start=date_start,
                date_end=date_end,
                search_type=search_type,
                data_state=data_state,
                status="failed",
                records_total=total_records,
                records_created=0,
                records_updated=0,
                records_unchanged=0,
                records_removed=0,
                quality_metadata=quality_metadata,
                error_summary=error_summary,
                started_at=now,
                finished_at=now,
            )
            session.add(run)
            await session.flush()
            return run.id

    async def import_facts_snapshot(
        self,
        *,
        property_code: str,
        report_definition: str,
        fixture_name: str,
        date_start: date,
        date_end: date,
        search_type: GscSearchType,
        data_state: GscDataState,
        quality_metadata: dict[str, object],
        facts: Sequence[NormalizedGscFactInput],
        fence: SyncExecutionFence | None = None,
    ) -> GscImportSummary:
        async with self._session_factory() as session, session.begin():
            await verify_execution_fence(session, fence)
            prop = await session.scalar(
                select(GscPropertyModel).where(GscPropertyModel.property_code == property_code)
            )
            if prop is None:
                raise GscNotFoundError(f"GSC property '{property_code}' is not configured.")
            await session.execute(
                text("SELECT pg_advisory_xact_lock(5, :lock_id)"),
                {"lock_id": int(prop.id)},
            )

            started_at = _utc_now()
            run = GscImportRunModel(
                gsc_property_id=prop.id,
                report_definition=report_definition,
                fixture_name=fixture_name,
                date_start=date_start,
                date_end=date_end,
                search_type=search_type,
                data_state=data_state,
                status="running",
                records_total=len(facts),
                quality_metadata=quality_metadata,
                started_at=started_at,
            )
            session.add(run)
            await session.flush()

            existing_models = (
                await session.scalars(
                    select(GscPageDailyFactModel).where(
                        GscPageDailyFactModel.gsc_property_id == prop.id,
                        GscPageDailyFactModel.report_definition == report_definition,
                        GscPageDailyFactModel.search_type == search_type,
                        GscPageDailyFactModel.report_date >= date_start,
                        GscPageDailyFactModel.report_date <= date_end,
                    )
                )
            ).all()

            existing_by_key: dict[tuple[date, str, str], GscPageDailyFactModel] = {
                (m.report_date, m.search_type, m.raw_page_url): m for m in existing_models
            }
            incoming_keys: set[tuple[date, str, str]] = set()

            created = 0
            updated = 0
            unchanged = 0

            for fact in facts:
                key = (fact.report_date, fact.search_type, fact.raw_page_url)
                if key in incoming_keys:
                    raise GscValidationError(f"Duplicate GSC fact key in snapshot: {key!r}.")
                incoming_keys.add(key)
                existing = existing_by_key.get(key)
                if existing is None:
                    session.add(
                        GscPageDailyFactModel(
                            gsc_property_id=prop.id,
                            last_import_run_id=run.id,
                            report_definition=report_definition,
                            report_date=fact.report_date,
                            search_type=fact.search_type,
                            raw_page_url=fact.raw_page_url,
                            normalized_path=fact.normalized_path,
                            clicks=fact.clicks,
                            impressions=fact.impressions,
                            reported_position=fact.reported_position,
                            position_impressions_sum=fact.position_impressions_sum,
                            content_hash=fact.content_hash,
                            imported_at=started_at,
                        )
                    )
                    created += 1
                elif existing.content_hash != fact.content_hash:
                    existing.last_import_run_id = run.id
                    existing.normalized_path = fact.normalized_path
                    existing.clicks = fact.clicks
                    existing.impressions = fact.impressions
                    existing.reported_position = fact.reported_position
                    existing.position_impressions_sum = fact.position_impressions_sum
                    existing.content_hash = fact.content_hash
                    existing.imported_at = started_at
                    updated += 1
                else:
                    existing.last_import_run_id = run.id
                    unchanged += 1

            removed = 0
            for key, model in existing_by_key.items():
                if key not in incoming_keys:
                    await session.delete(model)
                    removed += 1

            run.status = "succeeded"
            run.records_created = created
            run.records_updated = updated
            run.records_unchanged = unchanged
            run.records_removed = removed
            run.finished_at = _utc_now()

            await session.flush()
            return GscImportSummary(
                run_id=run.id,
                property_code=property_code,
                status="succeeded",
                records_total=len(facts),
                records_created=created,
                records_updated=updated,
                records_unchanged=unchanged,
                records_removed=removed,
            )

    async def sync_url_aliases(
        self,
        *,
        source_code: str,
        aliases: Sequence[SourceProductUrlAliasInput],
    ) -> tuple[int, int]:
        async with self._session_factory() as session, session.begin():
            source_system = await session.scalar(
                select(SourceSystemModel).where(SourceSystemModel.code == source_code)
            )
            if source_system is None:
                raise GscNotFoundError(f"Source system '{source_code}' does not exist.")

            sp_rows = (
                await session.execute(
                    select(SourceProductModel.id, SourceProductModel.external_id).where(
                        SourceProductModel.source_system_id == source_system.id
                    )
                )
            ).all()
            ext_to_sp_id = {row.external_id: row.id for row in sp_rows}

            # Check for path conflicts within incoming batch first
            incoming_targets_by_path: dict[str, set[int]] = defaultdict(set)
            resolved_items: list[tuple[SourceProductUrlAliasInput, int]] = []
            for alias in aliases:
                sp_id = ext_to_sp_id.get(alias.source_product_external_id)
                if sp_id is None:
                    continue
                incoming_targets_by_path[alias.normalized_path].add(sp_id)
                resolved_items.append((alias, sp_id))

            conflicts = [
                path for path, targets in incoming_targets_by_path.items() if len(targets) > 1
            ]
            if conflicts:
                raise GscConflictError(
                    f"URL alias conflict: {len(conflicts)} path(s) map to multiple products, "
                    f"e.g. {conflicts[0]!r}."
                )

            existing_models = (
                await session.scalars(
                    select(SourceProductUrlAliasModel).where(
                        SourceProductUrlAliasModel.source_system_id == source_system.id
                    )
                )
            ).all()

            # Check existing active aliases for conflicts against incoming
            existing_by_path: dict[str, list[SourceProductUrlAliasModel]] = defaultdict(list)
            for model in existing_models:
                existing_by_path[model.normalized_path].append(model)

            existing_by_key = {(m.normalized_path, m.source_product_id): m for m in existing_models}

            created = 0
            updated = 0
            for alias, sp_id in resolved_items:
                for existing_same_path in existing_by_path.get(alias.normalized_path, []):
                    if existing_same_path.source_product_id != sp_id:
                        raise GscConflictError(
                            f"URL ownership conflict for path '{alias.normalized_path}': "
                            f"previously bound to source_product_id="
                            f"{existing_same_path.source_product_id}, "
                            f"cannot reassign to {sp_id}."
                        )

                existing = existing_by_key.get((alias.normalized_path, sp_id))
                if existing is None:
                    session.add(
                        SourceProductUrlAliasModel(
                            source_system_id=source_system.id,
                            source_product_id=sp_id,
                            normalized_path=alias.normalized_path,
                            reference_url=alias.reference_url,
                            language_code=alias.language_code,
                            alias_type=alias.alias_type,
                            provenance=alias.provenance,
                            is_active=True,
                        )
                    )
                    created += 1
                else:
                    changed = (
                        existing.reference_url != alias.reference_url
                        or existing.language_code != alias.language_code
                        or existing.alias_type != alias.alias_type
                        or existing.provenance != alias.provenance
                        or not existing.is_active
                    )
                    if changed:
                        existing.reference_url = alias.reference_url
                        existing.language_code = alias.language_code
                        existing.alias_type = alias.alias_type
                        existing.provenance = alias.provenance
                        existing.is_active = True
                        updated += 1

            await session.flush()
            return created, updated


class SqlAlchemyGscQueryRepository(GscQueryRepository):
    """Read-only PostgreSQL repository for GSC analytics queries."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        statement_timeout_ms: int | None = DEFAULT_ANALYTICAL_STATEMENT_TIMEOUT_MS,
    ) -> None:
        self._session_factory = session_factory
        self._statement_timeout_ms = statement_timeout_ms

    async def list_properties(self) -> tuple[GscPropertyView, ...]:
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            props = (
                await session.scalars(
                    select(GscPropertyModel).order_by(GscPropertyModel.property_code.asc())
                )
            ).all()

            results: list[GscPropertyView] = []
            for prop in props:
                latest_run = await session.scalar(
                    select(GscImportRunModel)
                    .where(GscImportRunModel.gsc_property_id == prop.id)
                    .order_by(GscImportRunModel.started_at.desc(), GscImportRunModel.id.desc())
                    .limit(1)
                )
                fact_count = (
                    await session.scalar(
                        select(func.count(GscPageDailyFactModel.id)).where(
                            GscPageDailyFactModel.gsc_property_id == prop.id
                        )
                    )
                ) or 0
                results.append(
                    GscPropertyView(
                        property_code=prop.property_code,
                        display_name=prop.display_name,
                        site_url=prop.site_url,
                        canonical_hosts=tuple(str(h).lower() for h in prop.canonical_hosts),
                        snapshot_hosts=tuple(str(h).lower() for h in prop.snapshot_hosts),
                        eligible_source_codes=tuple(str(c) for c in prop.eligible_source_codes),
                        search_type=cast(GscSearchType, prop.search_type),
                        source_kind=cast(GscPropertySourceKind, prop.source_kind),
                        last_import_status=(
                            cast(IngestionStatus, latest_run.status)
                            if latest_run is not None
                            else None
                        ),
                        last_import_at=(
                            latest_run.finished_at or latest_run.started_at
                            if latest_run is not None
                            else None
                        ),
                        total_fact_rows=int(fact_count),
                    )
                )
            return tuple(results)

    async def get_property(self, property_code: str) -> GscPropertyConfig | None:
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            model = await session.scalar(
                select(GscPropertyModel).where(GscPropertyModel.property_code == property_code)
            )
            return _to_property_config(model) if model is not None else None

    async def list_facts_for_window(
        self,
        *,
        property_code: str,
        report_definition: str,
        search_type: GscSearchType,
        date_from: date,
        date_to: date,
    ) -> tuple[GscFactRecord, ...]:
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            rows = (
                await session.execute(
                    select(
                        GscPageDailyFactModel.id,
                        GscPageDailyFactModel.report_definition,
                        GscPageDailyFactModel.report_date,
                        GscPageDailyFactModel.search_type,
                        GscPageDailyFactModel.raw_page_url,
                        GscPageDailyFactModel.normalized_path,
                        GscPageDailyFactModel.clicks,
                        GscPageDailyFactModel.impressions,
                        GscPageDailyFactModel.reported_position,
                        GscPageDailyFactModel.position_impressions_sum,
                        GscPageDailyFactModel.imported_at,
                    )
                    .join(
                        GscPropertyModel,
                        GscPageDailyFactModel.gsc_property_id == GscPropertyModel.id,
                    )
                    .where(
                        GscPropertyModel.property_code == property_code,
                        GscPageDailyFactModel.report_definition == report_definition,
                        GscPageDailyFactModel.search_type == search_type,
                        GscPageDailyFactModel.report_date >= date_from,
                        GscPageDailyFactModel.report_date <= date_to,
                    )
                    .order_by(
                        GscPageDailyFactModel.report_date.asc(),
                        GscPageDailyFactModel.raw_page_url.asc(),
                    )
                )
            ).all()

            return tuple(
                GscFactRecord(
                    id=int(r.id),
                    property_code=property_code,
                    report_definition=str(r.report_definition),
                    report_date=r.report_date,
                    search_type=str(r.search_type),
                    raw_page_url=str(r.raw_page_url),
                    normalized_path=str(r.normalized_path),
                    clicks=int(r.clicks),
                    impressions=int(r.impressions),
                    reported_position=r.reported_position,
                    position_impressions_sum=r.position_impressions_sum,
                    imported_at=r.imported_at,
                )
                for r in rows
            )

    async def list_url_aggregates_for_window(
        self,
        *,
        property_code: str,
        report_definition: str,
        search_type: GscSearchType,
        date_from: date,
        date_to: date,
    ) -> tuple[GscUrlAggregateRow, ...]:
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            rows = (
                await session.execute(
                    select(
                        GscPageDailyFactModel.raw_page_url,
                        GscPageDailyFactModel.normalized_path,
                        func.count(GscPageDailyFactModel.id).label("observation_rows"),
                        func.sum(GscPageDailyFactModel.clicks).label("clicks"),
                        func.sum(GscPageDailyFactModel.impressions).label("impressions"),
                        func.sum(GscPageDailyFactModel.position_impressions_sum).label("pos_sum"),
                    )
                    .join(
                        GscPropertyModel,
                        GscPageDailyFactModel.gsc_property_id == GscPropertyModel.id,
                    )
                    .where(
                        GscPropertyModel.property_code == property_code,
                        GscPageDailyFactModel.report_definition == report_definition,
                        GscPageDailyFactModel.search_type == search_type,
                        GscPageDailyFactModel.report_date >= date_from,
                        GscPageDailyFactModel.report_date <= date_to,
                    )
                    .group_by(
                        GscPageDailyFactModel.raw_page_url,
                        GscPageDailyFactModel.normalized_path,
                    )
                )
            ).all()
            return tuple(
                GscUrlAggregateRow(
                    raw_page_url=str(r.raw_page_url),
                    normalized_path=str(r.normalized_path),
                    observation_rows=int(r.observation_rows),
                    clicks=int(r.clicks or 0),
                    impressions=int(r.impressions or 0),
                    position_impressions_sum=(
                        r.pos_sum
                        if isinstance(r.pos_sum, Decimal)
                        else Decimal(str(r.pos_sum or 0))
                    ),
                )
                for r in rows
            )

    async def list_daily_aggregates_for_window(
        self,
        *,
        property_code: str,
        report_definition: str,
        search_type: GscSearchType,
        date_from: date,
        date_to: date,
    ) -> tuple[GscDailyAggregateRow, ...]:
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            # uq_gsc_page_daily_facts_grain enforces uniqueness on
            # (gsc_property_id, report_definition, report_date, search_type, raw_page_url),
            # so row count per day equals distinct URL count without a 78k-row string sort.
            rows = (
                await session.execute(
                    select(
                        GscPageDailyFactModel.report_date,
                        func.count(GscPageDailyFactModel.id).label("observation_rows"),
                        func.sum(GscPageDailyFactModel.clicks).label("clicks"),
                        func.sum(GscPageDailyFactModel.impressions).label("impressions"),
                        func.sum(GscPageDailyFactModel.position_impressions_sum).label("pos_sum"),
                    )
                    .join(
                        GscPropertyModel,
                        GscPageDailyFactModel.gsc_property_id == GscPropertyModel.id,
                    )
                    .where(
                        GscPropertyModel.property_code == property_code,
                        GscPageDailyFactModel.report_definition == report_definition,
                        GscPageDailyFactModel.search_type == search_type,
                        GscPageDailyFactModel.report_date >= date_from,
                        GscPageDailyFactModel.report_date <= date_to,
                    )
                    .group_by(GscPageDailyFactModel.report_date)
                    .order_by(GscPageDailyFactModel.report_date.asc())
                )
            ).all()
            return tuple(
                GscDailyAggregateRow(
                    report_date=r.report_date,
                    observation_rows=int(r.observation_rows),
                    distinct_urls=int(r.observation_rows),
                    clicks=int(r.clicks or 0),
                    impressions=int(r.impressions or 0),
                    position_impressions_sum=(
                        r.pos_sum
                        if isinstance(r.pos_sum, Decimal)
                        else Decimal(str(r.pos_sum or 0))
                    ),
                )
                for r in rows
            )

    async def list_eligible_candidates(
        self,
        eligible_source_codes: Sequence[str],
    ) -> tuple[GscCatalogCandidate, ...]:
        if not eligible_source_codes:
            return ()
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            return await load_gsc_catalog_candidates(session, eligible_source_codes)

    async def list_url_aliases(
        self,
        eligible_source_codes: Sequence[str],
    ) -> tuple[GscUrlAliasRecord, ...]:
        if not eligible_source_codes:
            return ()
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            return await load_gsc_url_aliases(session, eligible_source_codes)

    async def get_lookup_index(
        self,
        eligible_source_codes: Sequence[str],
        allowed_catalog_hosts: frozenset[str],
    ) -> tuple[dict[str, list[GscCatalogCandidate]], dict[str, list[GscUrlAliasRecord]]]:
        if not eligible_source_codes:
            return {}, {}
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            return await get_shared_gsc_lookup_cache().get_or_build(
                session,
                eligible_source_codes=eligible_source_codes,
                allowed_catalog_hosts=allowed_catalog_hosts,
            )

    async def list_import_runs(
        self,
        *,
        property_code: str | None = None,
        limit: int = 20,
    ) -> tuple[GscImportRunView, ...]:
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            stmt = (
                select(
                    GscImportRunModel,
                    GscPropertyModel.property_code,
                    GscPropertyModel.display_name,
                )
                .join(
                    GscPropertyModel,
                    GscImportRunModel.gsc_property_id == GscPropertyModel.id,
                )
                .order_by(GscImportRunModel.started_at.desc(), GscImportRunModel.id.desc())
                .limit(limit)
            )
            if property_code is not None:
                stmt = stmt.where(GscPropertyModel.property_code == property_code)

            rows = (await session.execute(stmt)).all()
            return tuple(
                GscImportRunView(
                    id=run.id,
                    property_code=p_code,
                    display_name=p_name,
                    report_definition=run.report_definition,
                    fixture_name=run.fixture_name,
                    date_start=run.date_start,
                    date_end=run.date_end,
                    search_type=run.search_type,
                    data_state=run.data_state,
                    status=cast(IngestionStatus, run.status),
                    records_total=run.records_total,
                    records_created=run.records_created,
                    records_updated=run.records_updated,
                    records_unchanged=run.records_unchanged,
                    records_removed=run.records_removed,
                    quality_metadata=dict(run.quality_metadata),
                    error_summary=run.error_summary,
                    started_at=run.started_at,
                    finished_at=run.finished_at,
                )
                for run, p_code, p_name in rows
            )
