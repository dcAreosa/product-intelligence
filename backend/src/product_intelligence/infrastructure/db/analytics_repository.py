from collections.abc import Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import cast

from sqlalchemy import case, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from product_intelligence.domain.analytics import (
    ACTIVE_GA4_REPORT_DEFINITION,
    AnalyticsImportRunView,
    AnalyticsIngestionRepository,
    AnalyticsNotFoundError,
    AnalyticsPropertyConfig,
    AnalyticsPropertyView,
    AnalyticsQueryRepository,
    AnalyticsValidationError,
    CatalogAttributionCandidate,
    Ga4DailyItemAggregateRow,
    Ga4FactRecord,
    Ga4ImportSummary,
    Ga4ItemAggregateRow,
    ItemIdStrategy,
    NormalizedGa4FactInput,
    PropertyLifecycleStatus,
    PropertySourceKind,
)
from product_intelligence.domain.policies import DEFAULT_ANALYTICAL_STATEMENT_TIMEOUT_MS
from product_intelligence.domain.products import IngestionStatus
from product_intelligence.domain.sync import SyncExecutionFence
from product_intelligence.infrastructure.db.catalog_lookups import load_ga4_catalog_candidates
from product_intelligence.infrastructure.db.models import (
    AnalyticsImportRunModel,
    AnalyticsPropertyModel,
    Ga4ItemDailyFactModel,
)
from product_intelligence.infrastructure.db.session import open_readonly_session
from product_intelligence.infrastructure.db.sync_fencing import verify_execution_fence


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _to_property_config(model: AnalyticsPropertyModel) -> AnalyticsPropertyConfig:
    return AnalyticsPropertyConfig(
        property_code=model.property_code,
        display_name=model.display_name,
        time_zone=model.time_zone,
        currency_code=model.currency_code,
        eligible_source_codes=tuple(model.eligible_source_codes),
        item_id_strategy=cast(ItemIdStrategy, model.item_id_strategy),
        source_kind=cast(PropertySourceKind, model.source_kind),
        config_version=model.config_version,
        ga4_property_id=model.ga4_property_id,
        lifecycle_status=cast(PropertyLifecycleStatus, model.lifecycle_status),
        is_preferred=bool(model.is_preferred),
    )


class SqlAlchemyAnalyticsIngestionRepository(AnalyticsIngestionRepository):
    """PostgreSQL persistence adapter for GA4 properties and atomic snapshot imports."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def upsert_property(self, config: AnalyticsPropertyConfig) -> AnalyticsPropertyConfig:
        cleaned_ga4_id = config.ga4_property_id.strip() if config.ga4_property_id else None
        if config.lifecycle_status == "legacy" and config.is_preferred:
            raise AnalyticsValidationError(
                f"Legacy GA4 property '{config.property_code}' cannot be marked as preferred."
            )

        async with self._session_factory() as session, session.begin():
            if cleaned_ga4_id is not None:
                duplicate_prop = await session.scalar(
                    select(AnalyticsPropertyModel).where(
                        AnalyticsPropertyModel.ga4_property_id == cleaned_ga4_id,
                        AnalyticsPropertyModel.property_code != config.property_code,
                    )
                )
                if duplicate_prop is not None:
                    raise AnalyticsValidationError(
                        f"GA4 property ID '{cleaned_ga4_id}' is already registered under "
                        f"property_code '{duplicate_prop.property_code}'."
                    )

            existing = await session.scalar(
                select(AnalyticsPropertyModel).where(
                    AnalyticsPropertyModel.property_code == config.property_code
                )
            )
            if existing is None:
                if config.is_preferred:
                    await self._clear_competing_preferred(
                        session=session,
                        property_code=config.property_code,
                        eligible_source_codes=config.eligible_source_codes,
                    )
                model = AnalyticsPropertyModel(
                    property_code=config.property_code,
                    ga4_property_id=cleaned_ga4_id,
                    display_name=config.display_name,
                    time_zone=config.time_zone,
                    currency_code=config.currency_code,
                    eligible_source_codes=list(config.eligible_source_codes),
                    item_id_strategy=config.item_id_strategy,
                    source_kind=config.source_kind,
                    lifecycle_status=config.lifecycle_status,
                    is_preferred=config.is_preferred,
                    config_version=config.config_version,
                )
                session.add(model)
                await session.flush()
                return _to_property_config(model)

            if (
                existing.ga4_property_id is not None
                and cleaned_ga4_id is not None
                and existing.ga4_property_id != cleaned_ga4_id
            ):
                raise AnalyticsValidationError(
                    f"Cannot reassign property_code '{config.property_code}' from GA4 property "
                    f"'{existing.ga4_property_id}' to '{cleaned_ga4_id}'; register a distinct "
                    "property_code instead."
                )

            if existing.ga4_property_id is None and cleaned_ga4_id is not None:
                prior_fixtures = (
                    await session.scalars(
                        select(AnalyticsImportRunModel.fixture_name)
                        .where(AnalyticsImportRunModel.property_id == existing.id)
                        .distinct()
                    )
                ).all()
                expected_prefix = "ga4_data_api:properties/"
                for fixture_name in prior_fixtures:
                    if fixture_name.startswith(expected_prefix):
                        prior_id = fixture_name[len(expected_prefix) :].strip()
                        if prior_id and prior_id != cleaned_ga4_id:
                            raise AnalyticsValidationError(
                                f"Cannot assign GA4 property '{cleaned_ga4_id}' to "
                                f"'{config.property_code}' because historical imports exist "
                                f"for property '{prior_id}'."
                            )

            if existing.currency_code != config.currency_code:
                fact_count = int(
                    await session.scalar(
                        select(func.count(Ga4ItemDailyFactModel.id)).where(
                            Ga4ItemDailyFactModel.property_id == existing.id
                        )
                    )
                    or 0
                )
                if fact_count > 0:
                    raise AnalyticsValidationError(
                        f"Cannot change currency_code for '{config.property_code}' from "
                        f"'{existing.currency_code}' to '{config.currency_code}' while "
                        f"{fact_count} historical fact rows exist."
                    )

            if config.is_preferred:
                await self._clear_competing_preferred(
                    session=session,
                    property_code=config.property_code,
                    eligible_source_codes=config.eligible_source_codes,
                )

            existing.ga4_property_id = cleaned_ga4_id or existing.ga4_property_id
            existing.display_name = config.display_name
            existing.time_zone = config.time_zone
            existing.currency_code = config.currency_code
            existing.eligible_source_codes = list(config.eligible_source_codes)
            existing.item_id_strategy = config.item_id_strategy
            existing.source_kind = config.source_kind
            existing.lifecycle_status = config.lifecycle_status
            existing.is_preferred = config.is_preferred
            existing.config_version = config.config_version
            existing.updated_at = _utc_now()
            await session.flush()
            return _to_property_config(existing)

    async def _clear_competing_preferred(
        self,
        *,
        session: AsyncSession,
        property_code: str,
        eligible_source_codes: Sequence[str],
    ) -> None:
        source_set = set(eligible_source_codes)
        if not source_set:
            return
        others = (
            await session.scalars(
                select(AnalyticsPropertyModel).where(
                    AnalyticsPropertyModel.property_code != property_code,
                    AnalyticsPropertyModel.is_preferred.is_(True),
                )
            )
        ).all()
        now = _utc_now()
        for other in others:
            if source_set & set(other.eligible_source_codes):
                other.is_preferred = False
                other.updated_at = now

    async def get_property(self, property_code: str) -> AnalyticsPropertyConfig | None:
        async with self._session_factory() as session:
            model = await session.scalar(
                select(AnalyticsPropertyModel).where(
                    AnalyticsPropertyModel.property_code == property_code
                )
            )
            return _to_property_config(model) if model is not None else None

    async def import_report_snapshot(
        self,
        *,
        property_code: str,
        report_definition: str,
        fixture_name: str,
        currency_code: str,
        date_start: date,
        date_end: date,
        quality_metadata: dict[str, object],
        facts: Sequence[NormalizedGa4FactInput],
        fence: SyncExecutionFence | None = None,
    ) -> Ga4ImportSummary:
        async with self._session_factory() as session, session.begin():
            await verify_execution_fence(session, fence)
            prop = await session.scalar(
                select(AnalyticsPropertyModel).where(
                    AnalyticsPropertyModel.property_code == property_code
                )
            )
            if prop is None:
                raise AnalyticsNotFoundError(f"Unknown analytics property '{property_code}'.")

            await session.execute(
                text("SELECT pg_advisory_xact_lock(3, :property_id)"),
                {"property_id": prop.id},
            )

            run = AnalyticsImportRunModel(
                property_id=prop.id,
                report_definition=report_definition,
                fixture_name=fixture_name,
                currency_code=currency_code,
                date_start=date_start,
                date_end=date_end,
                status="running",
                records_total=len(facts),
                quality_metadata=dict(quality_metadata),
                started_at=_utc_now(),
            )
            session.add(run)
            await session.flush()

            existing_rows = (
                await session.scalars(
                    select(Ga4ItemDailyFactModel).where(
                        Ga4ItemDailyFactModel.property_id == prop.id,
                        Ga4ItemDailyFactModel.report_definition == report_definition,
                        Ga4ItemDailyFactModel.currency_code == currency_code,
                        Ga4ItemDailyFactModel.report_date >= date_start,
                        Ga4ItemDailyFactModel.report_date <= date_end,
                    )
                )
            ).all()

            existing_by_key: dict[tuple[date, str, str], Ga4ItemDailyFactModel] = {
                (row.report_date, row.item_id, row.normalized_item_variant): row
                for row in existing_rows
            }
            incoming_keys: set[tuple[date, str, str]] = set()

            created = 0
            updated = 0
            unchanged = 0
            now = _utc_now()

            for fact in facts:
                key = (fact.report_date, fact.item_id, fact.normalized_item_variant)
                incoming_keys.add(key)
                existing = existing_by_key.get(key)
                if existing is None:
                    session.add(
                        Ga4ItemDailyFactModel(
                            property_id=prop.id,
                            last_import_run_id=run.id,
                            report_definition=report_definition,
                            report_date=fact.report_date,
                            item_id=fact.item_id,
                            item_variant=fact.item_variant,
                            normalized_item_variant=fact.normalized_item_variant,
                            currency_code=fact.currency_code,
                            items_viewed=fact.items_viewed,
                            items_added_to_cart=fact.items_added_to_cart,
                            items_purchased=fact.items_purchased,
                            item_revenue=fact.item_revenue,
                            content_hash=fact.content_hash,
                            imported_at=now,
                        )
                    )
                    created += 1
                elif (
                    existing.content_hash != fact.content_hash
                    or existing.item_variant != fact.item_variant
                ):
                    existing.item_variant = fact.item_variant
                    existing.items_viewed = fact.items_viewed
                    existing.items_added_to_cart = fact.items_added_to_cart
                    existing.items_purchased = fact.items_purchased
                    existing.item_revenue = fact.item_revenue
                    existing.content_hash = fact.content_hash
                    existing.last_import_run_id = run.id
                    existing.imported_at = now
                    updated += 1
                else:
                    unchanged += 1

            removed = 0
            for key, existing_row in existing_by_key.items():
                if key not in incoming_keys:
                    await session.delete(existing_row)
                    removed += 1

            run.status = "succeeded"
            run.records_created = created
            run.records_updated = updated
            run.records_unchanged = unchanged
            run.records_removed = removed
            run.finished_at = _utc_now()
            await session.flush()

            return Ga4ImportSummary(
                run_id=run.id,
                property_code=prop.property_code,
                status="succeeded",
                records_total=len(facts),
                records_created=created,
                records_updated=updated,
                records_unchanged=unchanged,
                records_removed=removed,
            )

    async def record_failed_import(
        self,
        *,
        property_code: str,
        report_definition: str,
        fixture_name: str,
        currency_code: str,
        date_start: date,
        date_end: date,
        total_records: int,
        quality_metadata: dict[str, object],
        error_summary: str,
    ) -> int:
        async with self._session_factory() as session, session.begin():
            prop = await session.scalar(
                select(AnalyticsPropertyModel).where(
                    AnalyticsPropertyModel.property_code == property_code
                )
            )
            if prop is None:
                raise AnalyticsNotFoundError(f"Unknown analytics property '{property_code}'.")

            now = _utc_now()
            run = AnalyticsImportRunModel(
                property_id=prop.id,
                report_definition=report_definition,
                fixture_name=fixture_name,
                currency_code=currency_code,
                date_start=date_start,
                date_end=date_end,
                status="failed",
                records_total=total_records,
                records_created=0,
                records_updated=0,
                records_unchanged=0,
                records_removed=0,
                quality_metadata=dict(quality_metadata),
                error_summary=error_summary,
                started_at=now,
                finished_at=now,
            )
            session.add(run)
            await session.flush()
            return run.id


class SqlAlchemyAnalyticsQueryRepository(AnalyticsQueryRepository):
    """Read-only SQLAlchemy query adapter for GA4 analytics facts and import history."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        statement_timeout_ms: int | None = DEFAULT_ANALYTICAL_STATEMENT_TIMEOUT_MS,
    ) -> None:
        self._session_factory = session_factory
        self._statement_timeout_ms = statement_timeout_ms

    async def list_properties(self) -> Sequence[AnalyticsPropertyView]:
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            props = (
                await session.scalars(
                    select(AnalyticsPropertyModel).order_by(
                        AnalyticsPropertyModel.is_preferred.desc(),
                        case(
                            (AnalyticsPropertyModel.lifecycle_status == "active", 0),
                            else_=1,
                        ),
                        AnalyticsPropertyModel.property_code.asc(),
                    )
                )
            ).all()
            if not props:
                return []

            latest_runs_stmt = (
                select(AnalyticsImportRunModel)
                .distinct(AnalyticsImportRunModel.property_id)
                .order_by(
                    AnalyticsImportRunModel.property_id,
                    AnalyticsImportRunModel.started_at.desc(),
                    AnalyticsImportRunModel.id.desc(),
                )
            )
            latest_runs = {
                run.property_id: run for run in (await session.scalars(latest_runs_stmt)).all()
            }

            fact_counts_stmt = (
                select(
                    Ga4ItemDailyFactModel.property_id,
                    func.count(Ga4ItemDailyFactModel.id),
                )
                .join(
                    AnalyticsPropertyModel,
                    Ga4ItemDailyFactModel.property_id == AnalyticsPropertyModel.id,
                )
                .where(
                    Ga4ItemDailyFactModel.currency_code == AnalyticsPropertyModel.currency_code,
                    Ga4ItemDailyFactModel.report_definition == ACTIVE_GA4_REPORT_DEFINITION,
                )
                .group_by(Ga4ItemDailyFactModel.property_id)
            )
            fact_counts = {
                row[0]: int(row[1]) for row in (await session.execute(fact_counts_stmt)).all()
            }

            views: list[AnalyticsPropertyView] = []
            for prop in props:
                latest = latest_runs.get(prop.id)
                views.append(
                    AnalyticsPropertyView(
                        property_code=prop.property_code,
                        display_name=prop.display_name,
                        time_zone=prop.time_zone,
                        currency_code=prop.currency_code,
                        eligible_source_codes=tuple(prop.eligible_source_codes),
                        item_id_strategy=cast(ItemIdStrategy, prop.item_id_strategy),
                        source_kind=cast(PropertySourceKind, prop.source_kind),
                        config_version=prop.config_version,
                        last_import_status=(
                            cast(IngestionStatus, latest.status) if latest is not None else None
                        ),
                        last_import_at=latest.started_at if latest is not None else None,
                        total_fact_rows=fact_counts.get(prop.id, 0),
                        ga4_property_id=prop.ga4_property_id,
                        lifecycle_status=cast(PropertyLifecycleStatus, prop.lifecycle_status),
                        is_preferred=bool(prop.is_preferred),
                    )
                )
            return views

    async def get_property(self, property_code: str) -> AnalyticsPropertyConfig | None:
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            model = await session.scalar(
                select(AnalyticsPropertyModel).where(
                    AnalyticsPropertyModel.property_code == property_code
                )
            )
            return _to_property_config(model) if model is not None else None

    async def list_facts_for_window(
        self,
        *,
        property_code: str,
        date_from: date,
        date_to: date,
        report_definition: str = ACTIVE_GA4_REPORT_DEFINITION,
    ) -> Sequence[Ga4FactRecord]:
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            stmt = (
                select(
                    Ga4ItemDailyFactModel.id,
                    AnalyticsPropertyModel.property_code,
                    Ga4ItemDailyFactModel.report_definition,
                    Ga4ItemDailyFactModel.report_date,
                    Ga4ItemDailyFactModel.item_id,
                    Ga4ItemDailyFactModel.item_variant,
                    Ga4ItemDailyFactModel.normalized_item_variant,
                    Ga4ItemDailyFactModel.currency_code,
                    Ga4ItemDailyFactModel.items_viewed,
                    Ga4ItemDailyFactModel.items_added_to_cart,
                    Ga4ItemDailyFactModel.items_purchased,
                    Ga4ItemDailyFactModel.item_revenue,
                    Ga4ItemDailyFactModel.imported_at,
                )
                .join(
                    AnalyticsPropertyModel,
                    Ga4ItemDailyFactModel.property_id == AnalyticsPropertyModel.id,
                )
                .where(
                    AnalyticsPropertyModel.property_code == property_code,
                    Ga4ItemDailyFactModel.currency_code == AnalyticsPropertyModel.currency_code,
                    Ga4ItemDailyFactModel.report_definition == report_definition,
                    Ga4ItemDailyFactModel.report_date >= date_from,
                    Ga4ItemDailyFactModel.report_date <= date_to,
                )
                .order_by(
                    Ga4ItemDailyFactModel.report_date.asc(),
                    Ga4ItemDailyFactModel.item_id.asc(),
                    Ga4ItemDailyFactModel.normalized_item_variant.asc(),
                )
            )
            rows = (await session.execute(stmt)).all()
            return [
                Ga4FactRecord(
                    id=int(r.id),
                    property_code=str(r.property_code),
                    report_definition=str(r.report_definition),
                    report_date=r.report_date,
                    item_id=str(r.item_id),
                    item_variant=r.item_variant,
                    normalized_item_variant=str(r.normalized_item_variant),
                    currency_code=str(r.currency_code),
                    items_viewed=int(r.items_viewed),
                    items_added_to_cart=int(r.items_added_to_cart),
                    items_purchased=int(r.items_purchased),
                    item_revenue=r.item_revenue,
                    imported_at=r.imported_at,
                )
                for r in rows
            ]

    async def list_item_aggregates_for_window(
        self,
        *,
        property_code: str,
        date_from: date,
        date_to: date,
        report_definition: str = ACTIVE_GA4_REPORT_DEFINITION,
    ) -> tuple[Ga4ItemAggregateRow, ...]:
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            stmt = (
                select(
                    Ga4ItemDailyFactModel.item_id,
                    Ga4ItemDailyFactModel.item_variant,
                    Ga4ItemDailyFactModel.normalized_item_variant,
                    Ga4ItemDailyFactModel.currency_code,
                    Ga4ItemDailyFactModel.report_definition,
                    func.count(Ga4ItemDailyFactModel.id).label("observation_rows"),
                    func.sum(Ga4ItemDailyFactModel.items_viewed).label("items_viewed"),
                    func.sum(Ga4ItemDailyFactModel.items_added_to_cart).label(
                        "items_added_to_cart"
                    ),
                    func.sum(Ga4ItemDailyFactModel.items_purchased).label("items_purchased"),
                    func.sum(Ga4ItemDailyFactModel.item_revenue).label("item_revenue"),
                )
                .join(
                    AnalyticsPropertyModel,
                    Ga4ItemDailyFactModel.property_id == AnalyticsPropertyModel.id,
                )
                .where(
                    AnalyticsPropertyModel.property_code == property_code,
                    Ga4ItemDailyFactModel.currency_code == AnalyticsPropertyModel.currency_code,
                    Ga4ItemDailyFactModel.report_definition == report_definition,
                    Ga4ItemDailyFactModel.report_date >= date_from,
                    Ga4ItemDailyFactModel.report_date <= date_to,
                )
                .group_by(
                    Ga4ItemDailyFactModel.item_id,
                    Ga4ItemDailyFactModel.item_variant,
                    Ga4ItemDailyFactModel.normalized_item_variant,
                    Ga4ItemDailyFactModel.currency_code,
                    Ga4ItemDailyFactModel.report_definition,
                )
                .order_by(
                    Ga4ItemDailyFactModel.item_id.asc(),
                    Ga4ItemDailyFactModel.normalized_item_variant.asc(),
                )
            )
            rows = (await session.execute(stmt)).all()
            return tuple(
                Ga4ItemAggregateRow(
                    item_id=str(r.item_id),
                    item_variant=r.item_variant,
                    normalized_item_variant=str(r.normalized_item_variant),
                    currency_code=str(r.currency_code),
                    report_definition=str(r.report_definition),
                    observation_rows=int(r.observation_rows),
                    items_viewed=int(r.items_viewed or 0),
                    items_added_to_cart=int(r.items_added_to_cart or 0),
                    items_purchased=int(r.items_purchased or 0),
                    item_revenue=(
                        r.item_revenue
                        if isinstance(r.item_revenue, Decimal)
                        else Decimal(str(r.item_revenue or "0.00"))
                    ),
                )
                for r in rows
            )

    async def list_daily_item_aggregates_for_window(
        self,
        *,
        property_code: str,
        date_from: date,
        date_to: date,
        report_definition: str = ACTIVE_GA4_REPORT_DEFINITION,
    ) -> tuple[Ga4DailyItemAggregateRow, ...]:
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            stmt = (
                select(
                    Ga4ItemDailyFactModel.report_date,
                    Ga4ItemDailyFactModel.item_id,
                    Ga4ItemDailyFactModel.item_variant,
                    Ga4ItemDailyFactModel.normalized_item_variant,
                    Ga4ItemDailyFactModel.currency_code,
                    Ga4ItemDailyFactModel.report_definition,
                    Ga4ItemDailyFactModel.items_viewed,
                    Ga4ItemDailyFactModel.items_added_to_cart,
                    Ga4ItemDailyFactModel.items_purchased,
                    Ga4ItemDailyFactModel.item_revenue,
                )
                .join(
                    AnalyticsPropertyModel,
                    Ga4ItemDailyFactModel.property_id == AnalyticsPropertyModel.id,
                )
                .where(
                    AnalyticsPropertyModel.property_code == property_code,
                    Ga4ItemDailyFactModel.currency_code == AnalyticsPropertyModel.currency_code,
                    Ga4ItemDailyFactModel.report_definition == report_definition,
                    Ga4ItemDailyFactModel.report_date >= date_from,
                    Ga4ItemDailyFactModel.report_date <= date_to,
                )
                .order_by(Ga4ItemDailyFactModel.report_date.asc())
            )
            rows = (await session.execute(stmt)).all()
            return tuple(
                Ga4DailyItemAggregateRow(
                    report_date=r.report_date,
                    item_id=str(r.item_id),
                    item_variant=r.item_variant,
                    normalized_item_variant=str(r.normalized_item_variant),
                    currency_code=str(r.currency_code),
                    report_definition=str(r.report_definition),
                    items_viewed=int(r.items_viewed),
                    items_added_to_cart=int(r.items_added_to_cart),
                    items_purchased=int(r.items_purchased),
                    item_revenue=r.item_revenue,
                )
                for r in rows
            )

    async def list_facts_page_for_window(
        self,
        *,
        property_code: str,
        date_from: date,
        date_to: date,
        report_definition: str = ACTIVE_GA4_REPORT_DEFINITION,
        item_id_contains: str | None = None,
        report_date: date | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[tuple[Ga4FactRecord, ...], int]:
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            filters = [
                AnalyticsPropertyModel.property_code == property_code,
                Ga4ItemDailyFactModel.currency_code == AnalyticsPropertyModel.currency_code,
                Ga4ItemDailyFactModel.report_definition == report_definition,
                Ga4ItemDailyFactModel.report_date >= date_from,
                Ga4ItemDailyFactModel.report_date <= date_to,
            ]
            if item_id_contains and item_id_contains.strip():
                filters.append(
                    func.strpos(
                        func.lower(Ga4ItemDailyFactModel.item_id),
                        item_id_contains.strip().lower(),
                    )
                    > 0
                )
            if report_date is not None:
                filters.append(Ga4ItemDailyFactModel.report_date == report_date)

            total = int(
                (
                    await session.scalar(
                        select(func.count(Ga4ItemDailyFactModel.id))
                        .join(
                            AnalyticsPropertyModel,
                            Ga4ItemDailyFactModel.property_id == AnalyticsPropertyModel.id,
                        )
                        .where(*filters)
                    )
                )
                or 0
            )
            if total == 0:
                return (), 0

            stmt = (
                select(
                    Ga4ItemDailyFactModel.id,
                    AnalyticsPropertyModel.property_code,
                    Ga4ItemDailyFactModel.report_definition,
                    Ga4ItemDailyFactModel.report_date,
                    Ga4ItemDailyFactModel.item_id,
                    Ga4ItemDailyFactModel.item_variant,
                    Ga4ItemDailyFactModel.normalized_item_variant,
                    Ga4ItemDailyFactModel.currency_code,
                    Ga4ItemDailyFactModel.items_viewed,
                    Ga4ItemDailyFactModel.items_added_to_cart,
                    Ga4ItemDailyFactModel.items_purchased,
                    Ga4ItemDailyFactModel.item_revenue,
                    Ga4ItemDailyFactModel.imported_at,
                )
                .join(
                    AnalyticsPropertyModel,
                    Ga4ItemDailyFactModel.property_id == AnalyticsPropertyModel.id,
                )
                .where(*filters)
                .order_by(
                    Ga4ItemDailyFactModel.report_date.desc(),
                    Ga4ItemDailyFactModel.item_id.asc(),
                    Ga4ItemDailyFactModel.normalized_item_variant.asc(),
                    Ga4ItemDailyFactModel.id.asc(),
                )
                .limit(limit)
                .offset(offset)
            )
            rows = (await session.execute(stmt)).all()
            items = tuple(
                Ga4FactRecord(
                    id=int(r.id),
                    property_code=str(r.property_code),
                    report_definition=str(r.report_definition),
                    report_date=r.report_date,
                    item_id=str(r.item_id),
                    item_variant=r.item_variant,
                    normalized_item_variant=str(r.normalized_item_variant),
                    currency_code=str(r.currency_code),
                    items_viewed=int(r.items_viewed),
                    items_added_to_cart=int(r.items_added_to_cart),
                    items_purchased=int(r.items_purchased),
                    item_revenue=r.item_revenue,
                    imported_at=r.imported_at,
                )
                for r in rows
            )
            return items, total

    async def list_quality_warnings_for_window(
        self,
        *,
        property_code: str,
        date_from: date,
        date_to: date,
        report_definition: str = ACTIVE_GA4_REPORT_DEFINITION,
    ) -> Sequence[dict[str, object]]:
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            stmt = (
                select(AnalyticsImportRunModel.quality_metadata)
                .join(
                    AnalyticsPropertyModel,
                    AnalyticsImportRunModel.property_id == AnalyticsPropertyModel.id,
                )
                .where(
                    AnalyticsPropertyModel.property_code == property_code,
                    AnalyticsImportRunModel.status == "succeeded",
                    AnalyticsImportRunModel.currency_code == AnalyticsPropertyModel.currency_code,
                    AnalyticsImportRunModel.report_definition == report_definition,
                    AnalyticsImportRunModel.date_end >= date_from,
                    AnalyticsImportRunModel.date_start <= date_to,
                )
                .order_by(
                    AnalyticsImportRunModel.started_at.desc(),
                    AnalyticsImportRunModel.id.desc(),
                )
            )
            rows = (await session.scalars(stmt)).all()
            return [meta for meta in rows if meta]

    async def list_eligible_catalog_candidates(
        self,
        source_codes: Sequence[str],
    ) -> Sequence[CatalogAttributionCandidate]:
        if not source_codes:
            return []
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            return await load_ga4_catalog_candidates(session, source_codes)

    async def list_import_runs(
        self,
        *,
        property_code: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[Sequence[AnalyticsImportRunView], int]:
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            base_stmt = select(
                AnalyticsImportRunModel,
                AnalyticsPropertyModel.property_code,
                AnalyticsPropertyModel.display_name,
            ).join(
                AnalyticsPropertyModel,
                AnalyticsImportRunModel.property_id == AnalyticsPropertyModel.id,
            )
            count_stmt = select(func.count(AnalyticsImportRunModel.id)).join(
                AnalyticsPropertyModel,
                AnalyticsImportRunModel.property_id == AnalyticsPropertyModel.id,
            )

            if property_code is not None:
                base_stmt = base_stmt.where(AnalyticsPropertyModel.property_code == property_code)
                count_stmt = count_stmt.where(AnalyticsPropertyModel.property_code == property_code)

            total = int(await session.scalar(count_stmt) or 0)
            rows = (
                await session.execute(
                    base_stmt.order_by(
                        AnalyticsImportRunModel.started_at.desc(),
                        AnalyticsImportRunModel.id.desc(),
                    )
                    .limit(limit)
                    .offset(offset)
                )
            ).all()

            items = [
                AnalyticsImportRunView(
                    id=run.id,
                    property_code=prop_code,
                    display_name=display_name,
                    report_definition=run.report_definition,
                    fixture_name=run.fixture_name,
                    currency_code=run.currency_code,
                    date_start=run.date_start,
                    date_end=run.date_end,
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
                for run, prop_code, display_name in rows
            ]
            return items, total
