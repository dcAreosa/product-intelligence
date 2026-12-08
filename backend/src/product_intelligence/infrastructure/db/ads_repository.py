"""SQLAlchemy repositories for Google Ads accounts, import runs, and daily facts."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, cast

from sqlalchemy import delete, func, insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from product_intelligence.domain.ads import (
    ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
    ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
    AdsAccountConfig,
    AdsAccountView,
    AdsCampaignChannelAggregate,
    AdsCampaignFactRecord,
    AdsCatalogCandidate,
    AdsImportRunView,
    AdsImportSummary,
    AdsIngestionRepository,
    AdsItemIdStrategy,
    AdsLifecycleStatus,
    AdsNotFoundError,
    AdsProductFactRecord,
    AdsProductFeedAggregate,
    AdsQueryRepository,
    AdsReportType,
    AdsSourceKind,
    AdsSummaryInputs,
    AdsValidationError,
    NormalizedAdsCampaignFactInput,
    NormalizedAdsProductFactInput,
)
from product_intelligence.domain.policies import DEFAULT_ANALYTICAL_STATEMENT_TIMEOUT_MS
from product_intelligence.domain.products import IngestionStatus
from product_intelligence.domain.sync import SyncExecutionFence
from product_intelligence.infrastructure.db.catalog_lookups import load_ads_catalog_candidates
from product_intelligence.infrastructure.db.models import (
    AdsAccountModel,
    AdsCampaignDailyFactModel,
    AdsImportRunModel,
    AdsProductDailyFactModel,
)
from product_intelligence.infrastructure.db.session import open_readonly_session
from product_intelligence.infrastructure.db.sync_fencing import verify_execution_fence

_WRITE_CHUNK_SIZE = 1000
_ID_CHUNK_SIZE = 5000


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _chunks[T](items: Sequence[T], size: int) -> Sequence[Sequence[T]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


def _to_account_config(model: AdsAccountModel) -> AdsAccountConfig:
    return AdsAccountConfig(
        account_code=model.account_code,
        customer_id=model.customer_id,
        display_name=model.display_name,
        currency_code=model.currency_code,
        time_zone=model.time_zone,
        eligible_source_codes=tuple(str(c) for c in model.eligible_source_codes),
        merchant_ids=tuple(str(m) for m in model.merchant_ids),
        item_id_strategy=cast(AdsItemIdStrategy, model.item_id_strategy),
        source_kind=cast(AdsSourceKind, model.source_kind),
        lifecycle_status=cast(AdsLifecycleStatus, model.lifecycle_status),
        is_preferred=model.is_preferred,
        config_version=model.config_version,
    )


async def _load_catalog_candidates(
    session: AsyncSession,
    eligible_source_codes: Sequence[str],
) -> tuple[AdsCatalogCandidate, ...]:
    return await load_ads_catalog_candidates(session, eligible_source_codes)


class SqlAlchemyAdsIngestionRepository(AdsIngestionRepository):
    """PostgreSQL persistence for Google Ads accounts, audit runs, and transactional snapshots."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def upsert_account(self, config: AdsAccountConfig) -> AdsAccountConfig:
        async with self._session_factory() as session, session.begin():
            existing = await session.scalar(
                select(AdsAccountModel).where(AdsAccountModel.account_code == config.account_code)
            )
            if existing is None:
                model = AdsAccountModel(
                    account_code=config.account_code,
                    customer_id=config.customer_id,
                    display_name=config.display_name,
                    currency_code=config.currency_code,
                    time_zone=config.time_zone,
                    eligible_source_codes=list(config.eligible_source_codes),
                    merchant_ids=list(config.merchant_ids),
                    item_id_strategy=config.item_id_strategy,
                    source_kind=config.source_kind,
                    lifecycle_status=config.lifecycle_status,
                    is_preferred=config.is_preferred,
                    config_version=config.config_version,
                )
                session.add(model)
                await session.flush()
                return _to_account_config(model)

            existing.customer_id = config.customer_id
            existing.display_name = config.display_name
            existing.currency_code = config.currency_code
            existing.time_zone = config.time_zone
            existing.eligible_source_codes = list(config.eligible_source_codes)
            existing.merchant_ids = list(config.merchant_ids)
            existing.item_id_strategy = config.item_id_strategy
            existing.source_kind = config.source_kind
            existing.lifecycle_status = config.lifecycle_status
            existing.is_preferred = config.is_preferred
            existing.config_version = config.config_version
            await session.flush()
            return _to_account_config(existing)

    async def get_account(self, account_code: str) -> AdsAccountConfig | None:
        async with self._session_factory() as session:
            model = await session.scalar(
                select(AdsAccountModel).where(AdsAccountModel.account_code == account_code)
            )
            return _to_account_config(model) if model is not None else None

    async def list_eligible_catalog_candidates(
        self,
        eligible_source_codes: Sequence[str],
    ) -> Sequence[AdsCatalogCandidate]:
        async with self._session_factory() as session:
            return await _load_catalog_candidates(session, eligible_source_codes)

    async def preview_campaign_snapshot(
        self,
        *,
        account_code: str,
        report_definition: str,
        date_start: date,
        date_end: date,
        facts: Sequence[NormalizedAdsCampaignFactInput],
    ) -> AdsImportSummary:
        incoming_hashes: dict[tuple[date, str], str] = {}
        for fact in facts:
            key = (fact.report_date, fact.campaign_id)
            if key in incoming_hashes:
                raise AdsValidationError(f"Duplicate Google Ads campaign fact key: {key!r}.")
            incoming_hashes[key] = fact.content_hash

        async with self._session_factory() as session:
            account = await session.scalar(
                select(AdsAccountModel).where(AdsAccountModel.account_code == account_code)
            )
            if account is None:
                return AdsImportSummary(
                    run_id=None,
                    account_code=account_code,
                    report_type="campaign",
                    report_definition=report_definition,
                    status="succeeded",
                    records_total=len(facts),
                    records_created=len(facts),
                    records_updated=0,
                    records_unchanged=0,
                    records_removed=0,
                    dry_run=True,
                )

            existing_rows = (
                await session.execute(
                    select(
                        AdsCampaignDailyFactModel.report_date,
                        AdsCampaignDailyFactModel.campaign_id,
                        AdsCampaignDailyFactModel.content_hash,
                    ).where(
                        AdsCampaignDailyFactModel.account_id == account.id,
                        AdsCampaignDailyFactModel.report_definition == report_definition,
                        AdsCampaignDailyFactModel.report_date >= date_start,
                        AdsCampaignDailyFactModel.report_date <= date_end,
                    )
                )
            ).all()

        existing_map = {(r[0], r[1]): r[2] for r in existing_rows}
        created = sum(1 for k in incoming_hashes if k not in existing_map)
        updated = sum(
            1 for k, h in incoming_hashes.items() if k in existing_map and existing_map[k] != h
        )
        unchanged = sum(
            1 for k, h in incoming_hashes.items() if k in existing_map and existing_map[k] == h
        )
        removed = sum(1 for k in existing_map if k not in incoming_hashes)
        return AdsImportSummary(
            run_id=None,
            account_code=account_code,
            report_type="campaign",
            report_definition=report_definition,
            status="succeeded",
            records_total=len(facts),
            records_created=created,
            records_updated=updated,
            records_unchanged=unchanged,
            records_removed=removed,
            dry_run=True,
        )

    async def preview_product_snapshot(
        self,
        *,
        account_code: str,
        report_definition: str,
        date_start: date,
        date_end: date,
        facts: Sequence[NormalizedAdsProductFactInput],
    ) -> AdsImportSummary:
        incoming_hashes: dict[tuple[date, str, str, str, str, str], str] = {}
        for fact in facts:
            key = (
                fact.report_date,
                fact.campaign_id,
                fact.merchant_id,
                fact.product_item_id,
                fact.product_language,
                fact.product_feed_label,
            )
            if key in incoming_hashes:
                raise AdsValidationError(f"Duplicate Google Ads product fact key: {key!r}.")
            incoming_hashes[key] = fact.content_hash

        async with self._session_factory() as session:
            account = await session.scalar(
                select(AdsAccountModel).where(AdsAccountModel.account_code == account_code)
            )
            if account is None:
                return AdsImportSummary(
                    run_id=None,
                    account_code=account_code,
                    report_type="product",
                    report_definition=report_definition,
                    status="succeeded",
                    records_total=len(facts),
                    records_created=len(facts),
                    records_updated=0,
                    records_unchanged=0,
                    records_removed=0,
                    dry_run=True,
                )

            existing_rows = (
                await session.execute(
                    select(
                        AdsProductDailyFactModel.report_date,
                        AdsProductDailyFactModel.campaign_id,
                        AdsProductDailyFactModel.merchant_id,
                        AdsProductDailyFactModel.product_item_id,
                        AdsProductDailyFactModel.product_language,
                        AdsProductDailyFactModel.product_feed_label,
                        AdsProductDailyFactModel.content_hash,
                    ).where(
                        AdsProductDailyFactModel.account_id == account.id,
                        AdsProductDailyFactModel.report_definition == report_definition,
                        AdsProductDailyFactModel.report_date >= date_start,
                        AdsProductDailyFactModel.report_date <= date_end,
                    )
                )
            ).all()

        existing_map = {(r[0], r[1], r[2], r[3], r[4], r[5]): r[6] for r in existing_rows}
        created = sum(1 for k in incoming_hashes if k not in existing_map)
        updated = sum(
            1 for k, h in incoming_hashes.items() if k in existing_map and existing_map[k] != h
        )
        unchanged = sum(
            1 for k, h in incoming_hashes.items() if k in existing_map and existing_map[k] == h
        )
        removed = sum(1 for k in existing_map if k not in incoming_hashes)
        return AdsImportSummary(
            run_id=None,
            account_code=account_code,
            report_type="product",
            report_definition=report_definition,
            status="succeeded",
            records_total=len(facts),
            records_created=created,
            records_updated=updated,
            records_unchanged=unchanged,
            records_removed=removed,
            dry_run=True,
        )

    async def import_campaign_snapshot(
        self,
        *,
        account_code: str,
        report_definition: str,
        currency_code: str,
        date_start: date,
        date_end: date,
        quality_metadata: dict[str, object],
        facts: Sequence[NormalizedAdsCampaignFactInput],
        fence: SyncExecutionFence | None = None,
    ) -> AdsImportSummary:
        async with self._session_factory() as session, session.begin():
            await verify_execution_fence(session, fence)
            account = await session.scalar(
                select(AdsAccountModel).where(AdsAccountModel.account_code == account_code)
            )
            if account is None:
                raise AdsNotFoundError(f"Google Ads account '{account_code}' is not configured.")
            if account.currency_code != currency_code:
                raise AdsValidationError(
                    f"Currency mismatch for '{account_code}': expected "
                    f"{account.currency_code}, got {currency_code}."
                )
            await session.execute(
                text("SELECT pg_advisory_xact_lock(6, :lock_id)"),
                {"lock_id": int(account.id)},
            )
            return await self._import_campaign_snapshot_in_session(
                session,
                account=account,
                account_code=account_code,
                report_definition=report_definition,
                currency_code=currency_code,
                date_start=date_start,
                date_end=date_end,
                quality_metadata=quality_metadata,
                facts=facts,
            )

    async def _import_campaign_snapshot_in_session(
        self,
        session: AsyncSession,
        *,
        account: AdsAccountModel,
        account_code: str,
        report_definition: str,
        currency_code: str,
        date_start: date,
        date_end: date,
        quality_metadata: dict[str, object],
        facts: Sequence[NormalizedAdsCampaignFactInput],
    ) -> AdsImportSummary:
        if True:
            started_at = _utc_now()
            run = AdsImportRunModel(
                account_id=account.id,
                report_type="campaign",
                report_definition=report_definition,
                date_start=date_start,
                date_end=date_end,
                currency_code=currency_code,
                status="running",
                records_total=len(facts),
                quality_metadata=quality_metadata,
                started_at=started_at,
            )
            session.add(run)
            await session.flush()

            existing_rows = (
                await session.execute(
                    select(
                        AdsCampaignDailyFactModel.id,
                        AdsCampaignDailyFactModel.report_date,
                        AdsCampaignDailyFactModel.campaign_id,
                        AdsCampaignDailyFactModel.content_hash,
                    ).where(
                        AdsCampaignDailyFactModel.account_id == account.id,
                        AdsCampaignDailyFactModel.report_definition == report_definition,
                        AdsCampaignDailyFactModel.report_date >= date_start,
                        AdsCampaignDailyFactModel.report_date <= date_end,
                    )
                )
            ).all()
            existing_by_key = {(r[1], r[2]): (r[0], r[3]) for r in existing_rows}

            incoming_keys: set[tuple[date, str]] = set()
            to_insert: list[dict[str, Any]] = []
            to_update: list[dict[str, Any]] = []
            unchanged_ids: list[int] = []

            for fact in facts:
                key = (fact.report_date, fact.campaign_id)
                if key in incoming_keys:
                    raise AdsValidationError(
                        f"Duplicate campaign fact key inside import batch: {key!r}."
                    )
                incoming_keys.add(key)

                existing_entry = existing_by_key.get(key)
                if existing_entry is None:
                    to_insert.append(
                        {
                            "account_id": account.id,
                            "last_import_run_id": run.id,
                            "report_definition": report_definition,
                            "report_date": fact.report_date,
                            "campaign_id": fact.campaign_id,
                            "campaign_name": fact.campaign_name,
                            "campaign_status": fact.campaign_status,
                            "advertising_channel_type": fact.advertising_channel_type,
                            "currency_code": fact.currency_code,
                            "impressions": fact.impressions,
                            "clicks": fact.clicks,
                            "cost_micros": fact.cost_micros,
                            "conversions": fact.conversions,
                            "conversions_value": fact.conversions_value,
                            "content_hash": fact.content_hash,
                            "imported_at": started_at,
                        }
                    )
                elif existing_entry[1] != fact.content_hash:
                    to_update.append(
                        {
                            "id": existing_entry[0],
                            "last_import_run_id": run.id,
                            "campaign_name": fact.campaign_name,
                            "campaign_status": fact.campaign_status,
                            "advertising_channel_type": fact.advertising_channel_type,
                            "currency_code": fact.currency_code,
                            "impressions": fact.impressions,
                            "clicks": fact.clicks,
                            "cost_micros": fact.cost_micros,
                            "conversions": fact.conversions,
                            "conversions_value": fact.conversions_value,
                            "content_hash": fact.content_hash,
                            "imported_at": started_at,
                        }
                    )
                else:
                    unchanged_ids.append(existing_entry[0])

            removed_ids = [
                row_id for key, (row_id, _) in existing_by_key.items() if key not in incoming_keys
            ]

            for batch in _chunks(to_insert, _WRITE_CHUNK_SIZE):
                await session.execute(insert(AdsCampaignDailyFactModel), list(batch))
            for batch in _chunks(to_update, _WRITE_CHUNK_SIZE):
                await session.execute(update(AdsCampaignDailyFactModel), list(batch))
            for batch in _chunks(unchanged_ids, _ID_CHUNK_SIZE):
                await session.execute(
                    update(AdsCampaignDailyFactModel)
                    .where(AdsCampaignDailyFactModel.id.in_(list(batch)))
                    .values(last_import_run_id=run.id)
                )
            for batch in _chunks(removed_ids, _ID_CHUNK_SIZE):
                await session.execute(
                    delete(AdsCampaignDailyFactModel).where(
                        AdsCampaignDailyFactModel.id.in_(list(batch))
                    )
                )

            run.status = "succeeded"
            run.records_created = len(to_insert)
            run.records_updated = len(to_update)
            run.records_unchanged = len(unchanged_ids)
            run.records_removed = len(removed_ids)
            run.finished_at = _utc_now()
            await session.flush()

            return AdsImportSummary(
                run_id=run.id,
                account_code=account_code,
                report_type="campaign",
                report_definition=report_definition,
                status="succeeded",
                records_total=len(facts),
                records_created=len(to_insert),
                records_updated=len(to_update),
                records_unchanged=len(unchanged_ids),
                records_removed=len(removed_ids),
            )

    async def import_product_snapshot(
        self,
        *,
        account_code: str,
        report_definition: str,
        currency_code: str,
        date_start: date,
        date_end: date,
        quality_metadata: dict[str, object],
        facts: Sequence[NormalizedAdsProductFactInput],
        fence: SyncExecutionFence | None = None,
    ) -> AdsImportSummary:
        async with self._session_factory() as session, session.begin():
            await verify_execution_fence(session, fence)
            account = await session.scalar(
                select(AdsAccountModel).where(AdsAccountModel.account_code == account_code)
            )
            if account is None:
                raise AdsNotFoundError(f"Google Ads account '{account_code}' is not configured.")
            if account.currency_code != currency_code:
                raise AdsValidationError(
                    f"Currency mismatch for '{account_code}': expected "
                    f"{account.currency_code}, got {currency_code}."
                )
            await session.execute(
                text("SELECT pg_advisory_xact_lock(6, :lock_id)"),
                {"lock_id": int(account.id)},
            )
            return await self._import_product_snapshot_in_session(
                session,
                account=account,
                account_code=account_code,
                report_definition=report_definition,
                currency_code=currency_code,
                date_start=date_start,
                date_end=date_end,
                quality_metadata=quality_metadata,
                facts=facts,
            )

    async def import_combined_snapshot(
        self,
        *,
        account_code: str,
        campaign_report_definition: str,
        product_report_definition: str,
        currency_code: str,
        date_start: date,
        date_end: date,
        campaign_quality_metadata: dict[str, object],
        product_quality_metadata: dict[str, object],
        campaign_facts: Sequence[NormalizedAdsCampaignFactInput],
        product_facts: Sequence[NormalizedAdsProductFactInput],
        fence: SyncExecutionFence | None = None,
    ) -> tuple[AdsImportSummary, AdsImportSummary]:
        """Atomically publish both campaign and Shopping product snapshots in one transaction."""
        async with self._session_factory() as session, session.begin():
            await verify_execution_fence(session, fence)
            account = await session.scalar(
                select(AdsAccountModel).where(AdsAccountModel.account_code == account_code)
            )
            if account is None:
                raise AdsNotFoundError(f"Google Ads account '{account_code}' is not configured.")
            if account.currency_code != currency_code:
                raise AdsValidationError(
                    f"Currency mismatch for '{account_code}': expected "
                    f"{account.currency_code}, got {currency_code}."
                )
            await session.execute(
                text("SELECT pg_advisory_xact_lock(6, :lock_id)"),
                {"lock_id": int(account.id)},
            )
            camp_summary = await self._import_campaign_snapshot_in_session(
                session,
                account=account,
                account_code=account_code,
                report_definition=campaign_report_definition,
                currency_code=currency_code,
                date_start=date_start,
                date_end=date_end,
                quality_metadata=campaign_quality_metadata,
                facts=campaign_facts,
            )
            prod_summary = await self._import_product_snapshot_in_session(
                session,
                account=account,
                account_code=account_code,
                report_definition=product_report_definition,
                currency_code=currency_code,
                date_start=date_start,
                date_end=date_end,
                quality_metadata=product_quality_metadata,
                facts=product_facts,
            )
            return camp_summary, prod_summary

    async def _import_product_snapshot_in_session(
        self,
        session: AsyncSession,
        *,
        account: AdsAccountModel,
        account_code: str,
        report_definition: str,
        currency_code: str,
        date_start: date,
        date_end: date,
        quality_metadata: dict[str, object],
        facts: Sequence[NormalizedAdsProductFactInput],
    ) -> AdsImportSummary:
        if True:
            started_at = _utc_now()
            run = AdsImportRunModel(
                account_id=account.id,
                report_type="product",
                report_definition=report_definition,
                date_start=date_start,
                date_end=date_end,
                currency_code=currency_code,
                status="running",
                records_total=len(facts),
                quality_metadata=quality_metadata,
                started_at=started_at,
            )
            session.add(run)
            await session.flush()

            existing_rows = (
                await session.execute(
                    select(
                        AdsProductDailyFactModel.id,
                        AdsProductDailyFactModel.report_date,
                        AdsProductDailyFactModel.campaign_id,
                        AdsProductDailyFactModel.merchant_id,
                        AdsProductDailyFactModel.product_item_id,
                        AdsProductDailyFactModel.product_language,
                        AdsProductDailyFactModel.product_feed_label,
                        AdsProductDailyFactModel.content_hash,
                    ).where(
                        AdsProductDailyFactModel.account_id == account.id,
                        AdsProductDailyFactModel.report_definition == report_definition,
                        AdsProductDailyFactModel.report_date >= date_start,
                        AdsProductDailyFactModel.report_date <= date_end,
                    )
                )
            ).all()
            existing_by_key = {
                (r[1], r[2], r[3], r[4], r[5], r[6]): (r[0], r[7]) for r in existing_rows
            }

            incoming_keys: set[tuple[date, str, str, str, str, str]] = set()
            to_insert: list[dict[str, Any]] = []
            to_update: list[dict[str, Any]] = []
            unchanged_ids: list[int] = []

            for fact in facts:
                key = (
                    fact.report_date,
                    fact.campaign_id,
                    fact.merchant_id,
                    fact.product_item_id,
                    fact.product_language,
                    fact.product_feed_label,
                )
                if key in incoming_keys:
                    raise AdsValidationError(
                        f"Duplicate product fact key inside import batch: {key!r}."
                    )
                incoming_keys.add(key)

                existing_entry = existing_by_key.get(key)
                if existing_entry is None:
                    to_insert.append(
                        {
                            "account_id": account.id,
                            "last_import_run_id": run.id,
                            "report_definition": report_definition,
                            "report_date": fact.report_date,
                            "campaign_id": fact.campaign_id,
                            "campaign_name": fact.campaign_name,
                            "advertising_channel_type": fact.advertising_channel_type,
                            "merchant_id": fact.merchant_id,
                            "product_item_id": fact.product_item_id,
                            "raw_product_item_id": fact.raw_product_item_id,
                            "normalized_sku": fact.normalized_sku,
                            "product_language": fact.product_language,
                            "raw_product_language": fact.raw_product_language,
                            "product_feed_label": fact.product_feed_label,
                            "raw_feed_label": fact.raw_feed_label,
                            "currency_code": fact.currency_code,
                            "impressions": fact.impressions,
                            "clicks": fact.clicks,
                            "cost_micros": fact.cost_micros,
                            "conversions": fact.conversions,
                            "conversions_value": fact.conversions_value,
                            "content_hash": fact.content_hash,
                            "imported_at": started_at,
                        }
                    )
                elif existing_entry[1] != fact.content_hash:
                    to_update.append(
                        {
                            "id": existing_entry[0],
                            "last_import_run_id": run.id,
                            "campaign_name": fact.campaign_name,
                            "advertising_channel_type": fact.advertising_channel_type,
                            "raw_product_item_id": fact.raw_product_item_id,
                            "normalized_sku": fact.normalized_sku,
                            "raw_product_language": fact.raw_product_language,
                            "raw_feed_label": fact.raw_feed_label,
                            "currency_code": fact.currency_code,
                            "impressions": fact.impressions,
                            "clicks": fact.clicks,
                            "cost_micros": fact.cost_micros,
                            "conversions": fact.conversions,
                            "conversions_value": fact.conversions_value,
                            "content_hash": fact.content_hash,
                            "imported_at": started_at,
                        }
                    )
                else:
                    unchanged_ids.append(existing_entry[0])

            removed_ids = [
                row_id for key, (row_id, _) in existing_by_key.items() if key not in incoming_keys
            ]

            for batch in _chunks(to_insert, _WRITE_CHUNK_SIZE):
                await session.execute(insert(AdsProductDailyFactModel), list(batch))
            for batch in _chunks(to_update, _WRITE_CHUNK_SIZE):
                await session.execute(update(AdsProductDailyFactModel), list(batch))
            for batch in _chunks(unchanged_ids, _ID_CHUNK_SIZE):
                await session.execute(
                    update(AdsProductDailyFactModel)
                    .where(AdsProductDailyFactModel.id.in_(list(batch)))
                    .values(last_import_run_id=run.id)
                )
            for batch in _chunks(removed_ids, _ID_CHUNK_SIZE):
                await session.execute(
                    delete(AdsProductDailyFactModel).where(
                        AdsProductDailyFactModel.id.in_(list(batch))
                    )
                )

            run.status = "succeeded"
            run.records_created = len(to_insert)
            run.records_updated = len(to_update)
            run.records_unchanged = len(unchanged_ids)
            run.records_removed = len(removed_ids)
            run.finished_at = _utc_now()
            await session.flush()

            return AdsImportSummary(
                run_id=run.id,
                account_code=account_code,
                report_type="product",
                report_definition=report_definition,
                status="succeeded",
                records_total=len(facts),
                records_created=len(to_insert),
                records_updated=len(to_update),
                records_unchanged=len(unchanged_ids),
                records_removed=len(removed_ids),
            )

    async def record_failed_import(
        self,
        *,
        account_code: str,
        report_type: AdsReportType,
        report_definition: str,
        currency_code: str,
        date_start: date,
        date_end: date,
        total_records: int,
        quality_metadata: dict[str, object],
        error_summary: str,
    ) -> int:
        async with self._session_factory() as session, session.begin():
            account = await session.scalar(
                select(AdsAccountModel).where(AdsAccountModel.account_code == account_code)
            )
            if account is None:
                raise AdsNotFoundError(f"Google Ads account '{account_code}' is not configured.")
            now = _utc_now()
            run = AdsImportRunModel(
                account_id=account.id,
                report_type=report_type,
                report_definition=report_definition,
                date_start=date_start,
                date_end=date_end,
                currency_code=currency_code,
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


class SqlAlchemyAdsQueryRepository(AdsQueryRepository):
    """Read-only PostgreSQL query implementation for Google Ads accounts, runs, and facts."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        statement_timeout_ms: int | None = DEFAULT_ANALYTICAL_STATEMENT_TIMEOUT_MS,
    ) -> None:
        self._session_factory = session_factory
        self._statement_timeout_ms = statement_timeout_ms

    async def _build_account_view(
        self,
        session: AsyncSession,
        acct: AdsAccountModel,
    ) -> AdsAccountView:
        latest_run = await session.scalar(
            select(AdsImportRunModel)
            .where(AdsImportRunModel.account_id == acct.id)
            .order_by(AdsImportRunModel.started_at.desc(), AdsImportRunModel.id.desc())
            .limit(1)
        )
        camp_count = (
            await session.scalar(
                select(func.count(AdsCampaignDailyFactModel.id)).where(
                    AdsCampaignDailyFactModel.account_id == acct.id
                )
            )
            or 0
        )
        prod_count = (
            await session.scalar(
                select(func.count(AdsProductDailyFactModel.id)).where(
                    AdsProductDailyFactModel.account_id == acct.id
                )
            )
            or 0
        )
        return AdsAccountView(
            account_code=acct.account_code,
            customer_id=acct.customer_id,
            display_name=acct.display_name,
            currency_code=acct.currency_code,
            time_zone=acct.time_zone,
            eligible_source_codes=tuple(str(c) for c in acct.eligible_source_codes),
            merchant_ids=tuple(str(m) for m in acct.merchant_ids),
            item_id_strategy=cast(AdsItemIdStrategy, acct.item_id_strategy),
            source_kind=cast(AdsSourceKind, acct.source_kind),
            lifecycle_status=cast(AdsLifecycleStatus, acct.lifecycle_status),
            is_preferred=acct.is_preferred,
            config_version=acct.config_version,
            last_import_status=(
                cast(IngestionStatus, latest_run.status) if latest_run is not None else None
            ),
            last_import_at=latest_run.started_at if latest_run is not None else None,
            campaign_fact_rows=int(camp_count),
            product_fact_rows=int(prod_count),
        )

    async def list_accounts(self) -> Sequence[AdsAccountView]:
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            accounts = (
                await session.scalars(select(AdsAccountModel).order_by(AdsAccountModel.id.asc()))
            ).all()
            return [await self._build_account_view(session, acct) for acct in accounts]

    async def get_account_view(self, account_code: str) -> AdsAccountView | None:
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            acct = await session.scalar(
                select(AdsAccountModel).where(AdsAccountModel.account_code == account_code)
            )
            if acct is None:
                return None
            return await self._build_account_view(session, acct)

    async def get_account_config(self, account_code: str) -> AdsAccountConfig | None:
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            acct = await session.scalar(
                select(AdsAccountModel).where(AdsAccountModel.account_code == account_code)
            )
            return _to_account_config(acct) if acct is not None else None

    async def list_import_runs(
        self,
        *,
        account_code: str | None = None,
        limit: int = 20,
    ) -> Sequence[AdsImportRunView]:
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            stmt = (
                select(AdsImportRunModel, AdsAccountModel)
                .join(AdsAccountModel, AdsAccountModel.id == AdsImportRunModel.account_id)
                .order_by(AdsImportRunModel.started_at.desc(), AdsImportRunModel.id.desc())
                .limit(limit)
            )
            if account_code is not None:
                stmt = stmt.where(AdsAccountModel.account_code == account_code)
            rows = (await session.execute(stmt)).all()
            return [
                AdsImportRunView(
                    id=run.id,
                    account_code=acct.account_code,
                    display_name=acct.display_name,
                    report_type=cast(AdsReportType, run.report_type),
                    report_definition=run.report_definition,
                    date_start=run.date_start,
                    date_end=run.date_end,
                    currency_code=run.currency_code,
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
                for run, acct in rows
            ]

    async def get_date_bounds(
        self,
        *,
        account_code: str,
    ) -> tuple[date | None, date | None, date | None, date | None]:
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            acct = await session.scalar(
                select(AdsAccountModel).where(AdsAccountModel.account_code == account_code)
            )
            if acct is None:
                raise AdsNotFoundError(f"Google Ads account '{account_code}' does not exist.")
            c_min, c_max = (
                await session.execute(
                    select(
                        func.min(AdsCampaignDailyFactModel.report_date),
                        func.max(AdsCampaignDailyFactModel.report_date),
                    ).where(
                        AdsCampaignDailyFactModel.account_id == acct.id,
                        AdsCampaignDailyFactModel.report_definition
                        == ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
                    )
                )
            ).one()
            p_min, p_max = (
                await session.execute(
                    select(
                        func.min(AdsProductDailyFactModel.report_date),
                        func.max(AdsProductDailyFactModel.report_date),
                    ).where(
                        AdsProductDailyFactModel.account_id == acct.id,
                        AdsProductDailyFactModel.report_definition
                        == ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
                    )
                )
            ).one()
            return c_min, c_max, p_min, p_max

    async def list_campaign_facts(
        self,
        *,
        account_code: str,
        report_definition: str,
        date_from: date,
        date_to: date,
    ) -> Sequence[AdsCampaignFactRecord]:
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            acct = await session.scalar(
                select(AdsAccountModel).where(AdsAccountModel.account_code == account_code)
            )
            if acct is None:
                raise AdsNotFoundError(f"Google Ads account '{account_code}' does not exist.")
            models = (
                await session.scalars(
                    select(AdsCampaignDailyFactModel)
                    .where(
                        AdsCampaignDailyFactModel.account_id == acct.id,
                        AdsCampaignDailyFactModel.report_definition == report_definition,
                        AdsCampaignDailyFactModel.report_date >= date_from,
                        AdsCampaignDailyFactModel.report_date <= date_to,
                    )
                    .order_by(
                        AdsCampaignDailyFactModel.report_date.asc(),
                        AdsCampaignDailyFactModel.campaign_id.asc(),
                    )
                )
            ).all()
            return [
                AdsCampaignFactRecord(
                    id=m.id,
                    account_code=account_code,
                    report_definition=m.report_definition,
                    report_date=m.report_date,
                    campaign_id=m.campaign_id,
                    campaign_name=m.campaign_name,
                    campaign_status=m.campaign_status,
                    advertising_channel_type=m.advertising_channel_type,
                    currency_code=m.currency_code,
                    impressions=int(m.impressions),
                    clicks=int(m.clicks),
                    cost_micros=int(m.cost_micros),
                    conversions=Decimal(m.conversions),
                    conversions_value=Decimal(m.conversions_value),
                    imported_at=m.imported_at,
                )
                for m in models
            ]

    async def list_product_facts(
        self,
        *,
        account_code: str,
        report_definition: str,
        date_from: date,
        date_to: date,
    ) -> Sequence[AdsProductFactRecord]:
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            acct = await session.scalar(
                select(AdsAccountModel).where(AdsAccountModel.account_code == account_code)
            )
            if acct is None:
                raise AdsNotFoundError(f"Google Ads account '{account_code}' does not exist.")
            models = (
                await session.scalars(
                    select(AdsProductDailyFactModel)
                    .where(
                        AdsProductDailyFactModel.account_id == acct.id,
                        AdsProductDailyFactModel.report_definition == report_definition,
                        AdsProductDailyFactModel.report_date >= date_from,
                        AdsProductDailyFactModel.report_date <= date_to,
                    )
                    .order_by(
                        AdsProductDailyFactModel.report_date.asc(),
                        AdsProductDailyFactModel.campaign_id.asc(),
                        AdsProductDailyFactModel.product_item_id.asc(),
                    )
                )
            ).all()
            return [
                AdsProductFactRecord(
                    id=m.id,
                    account_code=account_code,
                    report_definition=m.report_definition,
                    report_date=m.report_date,
                    campaign_id=m.campaign_id,
                    campaign_name=m.campaign_name,
                    advertising_channel_type=m.advertising_channel_type,
                    merchant_id=m.merchant_id,
                    product_item_id=m.product_item_id,
                    raw_product_item_id=m.raw_product_item_id,
                    normalized_sku=m.normalized_sku,
                    product_language=m.product_language,
                    raw_product_language=m.raw_product_language,
                    product_feed_label=m.product_feed_label,
                    raw_feed_label=m.raw_feed_label,
                    currency_code=m.currency_code,
                    impressions=int(m.impressions),
                    clicks=int(m.clicks),
                    cost_micros=int(m.cost_micros),
                    conversions=Decimal(m.conversions),
                    conversions_value=Decimal(m.conversions_value),
                    imported_at=m.imported_at,
                )
                for m in models
            ]

    async def list_eligible_catalog_candidates(
        self,
        eligible_source_codes: Sequence[str],
    ) -> Sequence[AdsCatalogCandidate]:
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            return await _load_catalog_candidates(session, eligible_source_codes)

    async def _query_date_bounds(
        self,
        session: AsyncSession,
        account_id: int,
    ) -> tuple[date | None, date | None, date | None, date | None]:
        c_min, c_max = (
            await session.execute(
                select(
                    func.min(AdsCampaignDailyFactModel.report_date),
                    func.max(AdsCampaignDailyFactModel.report_date),
                ).where(
                    AdsCampaignDailyFactModel.account_id == account_id,
                    AdsCampaignDailyFactModel.report_definition
                    == ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
                )
            )
        ).one()
        p_min, p_max = (
            await session.execute(
                select(
                    func.min(AdsProductDailyFactModel.report_date),
                    func.max(AdsProductDailyFactModel.report_date),
                ).where(
                    AdsProductDailyFactModel.account_id == account_id,
                    AdsProductDailyFactModel.report_definition
                    == ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
                )
            )
        ).one()
        return c_min, c_max, p_min, p_max

    async def _query_channel_aggregates(
        self,
        session: AsyncSession,
        *,
        account_id: int,
        report_definition: str,
        date_from: date,
        date_to: date,
    ) -> tuple[AdsCampaignChannelAggregate, ...]:
        stmt = (
            select(
                AdsCampaignDailyFactModel.advertising_channel_type,
                func.count(AdsCampaignDailyFactModel.id),
                func.coalesce(func.sum(AdsCampaignDailyFactModel.impressions), 0),
                func.coalesce(func.sum(AdsCampaignDailyFactModel.clicks), 0),
                func.coalesce(func.sum(AdsCampaignDailyFactModel.cost_micros), 0),
                func.coalesce(func.sum(AdsCampaignDailyFactModel.conversions), 0),
                func.coalesce(func.sum(AdsCampaignDailyFactModel.conversions_value), 0),
            )
            .where(
                AdsCampaignDailyFactModel.account_id == account_id,
                AdsCampaignDailyFactModel.report_definition == report_definition,
                AdsCampaignDailyFactModel.report_date >= date_from,
                AdsCampaignDailyFactModel.report_date <= date_to,
            )
            .group_by(AdsCampaignDailyFactModel.advertising_channel_type)
        )
        rows = (await session.execute(stmt)).all()
        return tuple(
            AdsCampaignChannelAggregate(
                advertising_channel_type=str(r[0]),
                observation_rows=int(r[1]),
                impressions=int(r[2]),
                clicks=int(r[3]),
                cost_micros=int(r[4]),
                conversions=Decimal(r[5]).quantize(Decimal("0.000001")),
                conversions_value=Decimal(r[6]).quantize(Decimal("0.000001")),
            )
            for r in rows
        )

    async def _query_product_feed_aggregates(
        self,
        session: AsyncSession,
        *,
        account_id: int,
        report_definition: str,
        date_from: date,
        date_to: date,
        product_language: str | None = None,
        product_feed_label: str | None = None,
    ) -> tuple[AdsProductFeedAggregate, ...]:
        stmt = (
            select(
                AdsProductDailyFactModel.merchant_id,
                AdsProductDailyFactModel.product_item_id,
                func.min(AdsProductDailyFactModel.raw_product_item_id),
                AdsProductDailyFactModel.normalized_sku,
                AdsProductDailyFactModel.product_language,
                func.min(AdsProductDailyFactModel.raw_product_language),
                AdsProductDailyFactModel.product_feed_label,
                func.min(AdsProductDailyFactModel.raw_feed_label),
                func.count(AdsProductDailyFactModel.id),
                func.coalesce(func.sum(AdsProductDailyFactModel.impressions), 0),
                func.coalesce(func.sum(AdsProductDailyFactModel.clicks), 0),
                func.coalesce(func.sum(AdsProductDailyFactModel.cost_micros), 0),
                func.coalesce(func.sum(AdsProductDailyFactModel.conversions), 0),
                func.coalesce(func.sum(AdsProductDailyFactModel.conversions_value), 0),
            )
            .where(
                AdsProductDailyFactModel.account_id == account_id,
                AdsProductDailyFactModel.report_definition == report_definition,
                AdsProductDailyFactModel.report_date >= date_from,
                AdsProductDailyFactModel.report_date <= date_to,
            )
            .group_by(
                AdsProductDailyFactModel.merchant_id,
                AdsProductDailyFactModel.product_item_id,
                AdsProductDailyFactModel.normalized_sku,
                AdsProductDailyFactModel.product_language,
                AdsProductDailyFactModel.product_feed_label,
            )
        )
        if product_language is not None:
            stmt = stmt.where(AdsProductDailyFactModel.product_language == product_language)
        if product_feed_label is not None:
            stmt = stmt.where(AdsProductDailyFactModel.product_feed_label == product_feed_label)
        rows = (await session.execute(stmt)).all()
        return tuple(
            AdsProductFeedAggregate(
                merchant_id=str(r[0]),
                product_item_id=str(r[1]),
                raw_product_item_id=str(r[2]) if r[2] is not None else None,
                normalized_sku=str(r[3]) if r[3] is not None else None,
                product_language=str(r[4]),
                raw_product_language=str(r[5]) if r[5] is not None else None,
                product_feed_label=str(r[6]),
                raw_feed_label=str(r[7]) if r[7] is not None else None,
                observation_rows=int(r[8]),
                impressions=int(r[9]),
                clicks=int(r[10]),
                cost_micros=int(r[11]),
                conversions=Decimal(r[12]).quantize(Decimal("0.000001")),
                conversions_value=Decimal(r[13]).quantize(Decimal("0.000001")),
            )
            for r in rows
        )

    async def list_product_feed_aggregates(
        self,
        *,
        account_code: str,
        report_definition: str,
        date_from: date,
        date_to: date,
        product_language: str | None = None,
        product_feed_label: str | None = None,
    ) -> Sequence[AdsProductFeedAggregate]:
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            acct = await session.scalar(
                select(AdsAccountModel).where(AdsAccountModel.account_code == account_code)
            )
            if acct is None:
                raise AdsNotFoundError(f"Google Ads account '{account_code}' does not exist.")
            return await self._query_product_feed_aggregates(
                session,
                account_id=acct.id,
                report_definition=report_definition,
                date_from=date_from,
                date_to=date_to,
                product_language=product_language,
                product_feed_label=product_feed_label,
            )

    async def get_summary_inputs(
        self,
        *,
        account_code: str,
        campaign_report_definition: str,
        product_report_definition: str,
        date_from: date,
        date_to: date,
    ) -> AdsSummaryInputs:
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            acct = await session.scalar(
                select(AdsAccountModel).where(AdsAccountModel.account_code == account_code)
            )
            if acct is None:
                raise AdsNotFoundError(f"Google Ads account '{account_code}' does not exist.")
            acct_cfg = _to_account_config(acct)
            c_min, c_max, p_min, p_max = await self._query_date_bounds(session, acct.id)
            channel_aggs = await self._query_channel_aggregates(
                session,
                account_id=acct.id,
                report_definition=campaign_report_definition,
                date_from=date_from,
                date_to=date_to,
            )
            product_aggs = await self._query_product_feed_aggregates(
                session,
                account_id=acct.id,
                report_definition=product_report_definition,
                date_from=date_from,
                date_to=date_to,
            )
            candidates = await _load_catalog_candidates(session, acct_cfg.eligible_source_codes)
            return AdsSummaryInputs(
                account=acct_cfg,
                available_campaign_date_min=c_min,
                available_campaign_date_max=c_max,
                available_product_date_min=p_min,
                available_product_date_max=p_max,
                channel_aggregates=channel_aggs,
                product_aggregates=product_aggs,
                catalog_candidates=candidates,
            )
