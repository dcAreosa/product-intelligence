"""PostgreSQL integration tests for Phase 3A synchronization foundations.

Covers:
- Native-history bootstrap (`enabled=False`, never fabricating WooCommerce watermarks,
  derived GA4/GSC intervals, Ads campaign/product + combined intersection)
- Queue deduplication, analytical date-window coalescing, `complete` superseding queued
  `incremental`, and `uq_sync_jobs_running_target` single-running-job enforcement
- Publication-level execution fencing (stale lease blocked inside data-writing transactions
  for WooCommerce, GA4, Ads combined, and `complete_job`, committing zero stale rows)
- Atomic Google Ads combined campaign + Shopping product publication rollback on failure
- Safe tax-basis flip guard (`uncertain_pending_reconciliation` without verified flip)
- `PostgresExecutionLockManager` conflict blocking, independent target concurrency,
  shared GSC OAuth token-file exclusion across properties, and cleanup on exception &
  `asyncio.CancelledError`
"""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from product_intelligence.domain.ads import (
    AdsAccountConfig,
    NormalizedAdsCampaignFactInput,
    NormalizedAdsProductFactInput,
    compute_ads_campaign_content_hash,
    compute_ads_product_content_hash,
)
from product_intelligence.domain.analytics import (
    AnalyticsPropertyConfig,
    NormalizedGa4FactInput,
    compute_ga4_fact_content_hash,
)
from product_intelligence.domain.products import (
    NormalizedProductInput,
    SourceDescriptor,
    compute_product_content_hash,
)
from product_intelligence.domain.sync import (
    DateInterval,
    ExecutionLockKey,
    SyncFenceViolationError,
    SyncLockConflictError,
)
from product_intelligence.infrastructure.config import get_settings
from product_intelligence.infrastructure.db.ads_repository import (
    SqlAlchemyAdsIngestionRepository,
)
from product_intelligence.infrastructure.db.analytics_repository import (
    SqlAlchemyAnalyticsIngestionRepository,
)
from product_intelligence.infrastructure.db.models import (
    AdsCampaignDailyFactModel,
    AdsProductDailyFactModel,
    Ga4ItemDailyFactModel,
    SourceProductModel,
    SourceSystemModel,
    SyncJobModel,
)
from product_intelligence.infrastructure.db.product_repository import (
    SqlAlchemyProductIngestionRepository,
)
from product_intelligence.infrastructure.db.session import DatabaseManager
from product_intelligence.infrastructure.db.sync_lock_resolver import (
    gsc_token_file_lock_key,
    resolve_gsc_lock_keys,
)
from product_intelligence.infrastructure.db.sync_locks import (
    LOCK_NS_CATALOGUE,
    PostgresExecutionLockManager,
)
from product_intelligence.infrastructure.db.sync_repository import (
    SqlAlchemySyncStateRepository,
)


async def _truncate_sync_and_domain_tables(db_manager: DatabaseManager) -> None:
    async with db_manager.session_factory() as session, session.begin():
        await session.execute(
            text(
                """
                TRUNCATE TABLE
                    sync_jobs,
                    sync_dataset_states,
                    ads_product_daily_facts,
                    ads_campaign_daily_facts,
                    ads_import_runs,
                    ads_accounts,
                    ga4_item_daily_facts,
                    analytics_import_runs,
                    analytics_properties,
                    gsc_page_daily_facts,
                    gsc_import_runs,
                    gsc_properties,
                    source_product_categories,
                    source_categories,
                    source_product_url_aliases,
                    source_products,
                    canonical_products,
                    ingestion_runs,
                    source_systems
                RESTART IDENTITY CASCADE
                """
            )
        )


def _sample_product(external_id: str, sku: str, title: str, price: str) -> NormalizedProductInput:
    price_dec = Decimal(price)
    return NormalizedProductInput(
        external_id=external_id,
        sku=sku,
        gtin=None,
        mpn=None,
        dcatalogo_id=None,
        parent_external_id=None,
        variant_attributes=None,
        language_code="es",
        catalog_visibility="visible",
        title=title,
        description=None,
        short_description=None,
        status="publish",
        product_type="simple",
        price_amount=price_dec,
        regular_price_amount=price_dec,
        sale_price_amount=None,
        currency="EUR",
        stock_status="instock",
        stock_quantity=10,
        manage_stock=True,
        virtual=False,
        downloadable=False,
        attributes=None,
        category_name=None,
        categories=(),
        permalink=f"https://example.test/p/{sku.lower()}/",
        source_modified_at=datetime(2026, 12, 1, 10, 0, tzinfo=UTC),
        is_active=True,
        content_hash=compute_product_content_hash(
            sku=sku,
            gtin=None,
            mpn=None,
            dcatalogo_id=None,
            parent_external_id=None,
            variant_attributes=None,
            title=title,
            status="publish",
            product_type="simple",
            price_amount=price_dec,
            regular_price_amount=price_dec,
            sale_price_amount=None,
            currency="EUR",
            stock_status="instock",
            stock_quantity=10,
            manage_stock=True,
            virtual=False,
            downloadable=False,
            language_code="es",
            catalog_visibility="visible",
            description=None,
            short_description=None,
            attributes=None,
            source_modified_at=datetime(2026, 12, 1, 10, 0, tzinfo=UTC),
            is_active=True,
            category_name=None,
            categories=(),
            permalink=f"https://example.test/p/{sku.lower()}/",
        ),
        raw_payload={"id": int(external_id), "sku": sku},
    )


def _sample_ga4_fact(
    fact_date: date, item_id: str, revenue: str = "100.00"
) -> NormalizedGa4FactInput:
    rev = Decimal(revenue)
    return NormalizedGa4FactInput(
        report_date=fact_date,
        item_id=item_id,
        item_variant=None,
        normalized_item_variant="",
        currency_code="EUR",
        items_viewed=10,
        items_added_to_cart=2,
        items_purchased=1,
        item_revenue=rev,
        content_hash=compute_ga4_fact_content_hash(
            report_date=fact_date,
            item_id=item_id,
            normalized_item_variant="",
            currency_code="EUR",
            items_viewed=10,
            items_added_to_cart=2,
            items_purchased=1,
            item_revenue=rev,
        ),
    )


def _sample_ads_campaign_fact(
    fact_date: date, campaign_id: str, cost_micros: int = 5_000_000
) -> NormalizedAdsCampaignFactInput:
    return NormalizedAdsCampaignFactInput(
        report_date=fact_date,
        campaign_id=campaign_id,
        campaign_name=f"Campaign {campaign_id}",
        campaign_status="ENABLED",
        advertising_channel_type="SHOPPING",
        currency_code="EUR",
        impressions=100,
        clicks=10,
        cost_micros=cost_micros,
        conversions=Decimal("1.0"),
        conversions_value=Decimal("50.00"),
        content_hash=compute_ads_campaign_content_hash(
            report_date=fact_date,
            campaign_id=campaign_id,
            campaign_name=f"Campaign {campaign_id}",
            campaign_status="ENABLED",
            advertising_channel_type="SHOPPING",
            currency_code="EUR",
            impressions=100,
            clicks=10,
            cost_micros=cost_micros,
            conversions=Decimal("1.0"),
            conversions_value=Decimal("50.00"),
        ),
    )


def _sample_ads_product_fact(
    fact_date: date,
    campaign_id: str,
    product_item_id: str,
    cost_micros: int = 3_000_000,
) -> NormalizedAdsProductFactInput:
    return NormalizedAdsProductFactInput(
        report_date=fact_date,
        campaign_id=campaign_id,
        campaign_name=f"Campaign {campaign_id}",
        advertising_channel_type="SHOPPING",
        merchant_id="123456",
        product_item_id=product_item_id,
        raw_product_item_id=product_item_id,
        normalized_sku=product_item_id,
        product_language="es",
        raw_product_language="es",
        product_feed_label="ES",
        raw_feed_label="ES",
        currency_code="EUR",
        impressions=80,
        clicks=8,
        cost_micros=cost_micros,
        conversions=Decimal("1.0"),
        conversions_value=Decimal("40.00"),
        content_hash=compute_ads_product_content_hash(
            report_date=fact_date,
            campaign_id=campaign_id,
            campaign_name=f"Campaign {campaign_id}",
            advertising_channel_type="SHOPPING",
            merchant_id="123456",
            product_item_id=product_item_id,
            product_language="es",
            product_feed_label="ES",
            currency_code="EUR",
            impressions=80,
            clicks=8,
            cost_micros=cost_micros,
            conversions=Decimal("1.0"),
            conversions_value=Decimal("40.00"),
        ),
    )


@pytest.mark.asyncio
async def test_bootstrap_queue_coalescing_superseding_and_single_running_constraint() -> None:
    db_manager = DatabaseManager(get_settings().database_url)
    try:
        await _truncate_sync_and_domain_tables(db_manager)

        prod_repo = SqlAlchemyProductIngestionRepository(db_manager.session_factory)
        ga4_repo = SqlAlchemyAnalyticsIngestionRepository(db_manager.session_factory)
        ads_repo = SqlAlchemyAdsIngestionRepository(db_manager.session_factory)
        sync_repo = SqlAlchemySyncStateRepository(db_manager.session_factory)

        # Seed WooCommerce, GA4 (two runs with an internal gap), and Ads (campaign wider than prod)
        await prod_repo.import_batch(
            SourceDescriptor(
                code="zoca_woocommerce",
                name="Zoca",
                source_type="woocommerce",
            ),
            "test-woo-1",
            [_sample_product("101", "SKU-101", "Product 101", "19.90")],
        )
        ga4_prop = AnalyticsPropertyConfig(
            property_code="zoca-ga4",
            ga4_property_id="111222333",
            display_name="Zoca GA4",
            time_zone="Europe/Madrid",
            currency_code="EUR",
            eligible_source_codes=("zoca_woocommerce",),
            item_id_strategy="sku_then_external_id",
            lifecycle_status="active",
            is_preferred=True,
        )
        await ga4_repo.upsert_property(ga4_prop)
        await ga4_repo.import_report_snapshot(
            property_code="zoca-ga4",
            report_definition="ga4_item_daily_v1",
            fixture_name="test-ga4-1",
            currency_code="EUR",
            date_start=date(2026, 11, 1),
            date_end=date(2026, 11, 10),
            quality_metadata={},
            facts=[_sample_ga4_fact(date(2026, 11, 5), "SKU-101")],
        )
        await ga4_repo.import_report_snapshot(
            property_code="zoca-ga4",
            report_definition="ga4_item_daily_v1",
            fixture_name="test-ga4-2",
            currency_code="EUR",
            date_start=date(2026, 11, 20),
            date_end=date(2026, 11, 25),
            quality_metadata={},
            facts=[_sample_ga4_fact(date(2026, 11, 22), "SKU-101")],
        )

        ads_acct = AdsAccountConfig(
            account_code="zoca-ads",
            customer_id="1234567890",
            display_name="Zoca Ads",
            currency_code="EUR",
            time_zone="Europe/Madrid",
            eligible_source_codes=("zoca_woocommerce",),
            merchant_ids=("123456",),
            item_id_strategy="sku",
            lifecycle_status="active",
            is_preferred=True,
        )
        await ads_repo.upsert_account(ads_acct)
        await ads_repo.import_campaign_snapshot(
            account_code="zoca-ads",
            report_definition="ads_campaign_daily_v1",
            currency_code="EUR",
            date_start=date(2026, 11, 1),
            date_end=date(2026, 11, 20),
            quality_metadata={},
            facts=[_sample_ads_campaign_fact(date(2026, 11, 10), "C1")],
        )
        await ads_repo.import_product_snapshot(
            account_code="zoca-ads",
            report_definition="ads_product_daily_v1",
            currency_code="EUR",
            date_start=date(2026, 11, 5),
            date_end=date(2026, 11, 15),
            quality_metadata={},
            facts=[_sample_ads_product_fact(date(2026, 11, 10), "C1", "SKU-101")],
        )

        # Bootstrap from native runs
        summary = await sync_repo.bootstrap_dataset_states()
        assert summary.created_count >= 4
        by_key = {(s.dataset_kind, s.target_code): s for s in summary.states}

        woo_state = by_key[("woocommerce_products", "zoca_woocommerce")]
        assert woo_state.enabled is False
        assert woo_state.watermark_at is None  # Never fabricated from completed_at!
        assert woo_state.last_succeeded_at is not None

        ga4_state = by_key[("ga4", "zoca-ga4")]
        assert ga4_state.enabled is False
        assert ga4_state.derived_coverage_intervals == (
            DateInterval(date(2026, 11, 1), date(2026, 11, 10)),
            DateInterval(date(2026, 11, 20), date(2026, 11, 25)),
        )
        assert ga4_state.managed_history_start_date == date(2026, 11, 1)

        ads_state = by_key[("ads", "zoca-ads")]
        # Combined coverage is the intersection of campaign (1..20) and product (5..15)
        assert ads_state.derived_coverage_intervals == (
            DateInterval(date(2026, 11, 5), date(2026, 11, 15)),
        )

        # Analytical deduplication & window coalescing
        enq1 = await sync_repo.enqueue_job(
            dataset_kind="ga4",
            target_code="zoca-ga4",
            source_code="zoca_woocommerce",
            mode="rolling",
            params={"date_start": "2026-11-11", "date_end": "2026-11-15"},
        )
        assert enq1.action == "enqueued"

        enq_dup = await sync_repo.enqueue_job(
            dataset_kind="ga4",
            target_code="zoca-ga4",
            source_code="zoca_woocommerce",
            mode="rolling",
            params={"date_start": "2026-11-12", "date_end": "2026-11-14"},
        )
        assert enq_dup.action == "deduplicated"
        assert enq_dup.job.id == enq1.job.id

        enq_coal = await sync_repo.enqueue_job(
            dataset_kind="ga4",
            target_code="zoca-ga4",
            source_code="zoca_woocommerce",
            mode="rolling",
            params={"date_start": "2026-11-16", "date_end": "2026-11-19"},
        )
        assert enq_coal.action == "coalesced"
        assert enq_coal.job.id == enq1.job.id
        assert enq_coal.job.params["date_start"] == "2026-11-11"
        assert enq_coal.job.params["date_end"] == "2026-11-19"

        # Coalescing beyond per-source max_window_days (30d) retains a separate bounded job
        enq_over_cap = await sync_repo.enqueue_job(
            dataset_kind="ga4",
            target_code="zoca-ga4",
            source_code="zoca_woocommerce",
            mode="rolling",
            params={"date_start": "2026-11-20", "date_end": "2026-12-15"},
        )
        assert enq_over_cap.action == "enqueued"
        assert enq_over_cap.job.id != enq1.job.id

        # Ads report_type scope isolation: campaign & product do NOT deduplicate each other;
        # combined 'all' supersedes both for a covered window
        ads_camp = await sync_repo.enqueue_job(
            dataset_kind="ads",
            target_code="zoca-ads",
            source_code="zoca_woocommerce",
            mode="rolling",
            params={
                "date_start": "2026-11-10",
                "date_end": "2026-11-15",
                "report_type": "campaign",
            },
        )
        assert ads_camp.action == "enqueued"
        ads_prod = await sync_repo.enqueue_job(
            dataset_kind="ads",
            target_code="zoca-ads",
            source_code="zoca_woocommerce",
            mode="rolling",
            params={
                "date_start": "2026-11-10",
                "date_end": "2026-11-15",
                "report_type": "product",
            },
        )
        assert ads_prod.action == "enqueued"
        assert ads_prod.job.id != ads_camp.job.id
        ads_all = await sync_repo.enqueue_job(
            dataset_kind="ads",
            target_code="zoca-ads",
            source_code="zoca_woocommerce",
            mode="rolling",
            params={
                "date_start": "2026-11-10",
                "date_end": "2026-11-15",
                "report_type": "all",
            },
        )
        assert ads_all.action == "superseded_existing"
        assert set(ads_all.superseded_job_ids) == {ads_camp.job.id, ads_prod.job.id}

        # WooCommerce complete supersedes queued incremental
        woo_inc = await sync_repo.enqueue_job(
            dataset_kind="woocommerce_products",
            target_code="zoca_woocommerce",
            source_code="zoca_woocommerce",
            mode="incremental",
            params={},
        )
        assert woo_inc.action == "enqueued"

        woo_comp = await sync_repo.enqueue_job(
            dataset_kind="woocommerce_products",
            target_code="zoca_woocommerce",
            source_code="zoca_woocommerce",
            mode="complete",
            params={},
        )
        assert woo_comp.action == "superseded_existing"
        assert woo_comp.superseded_job_ids == (woo_inc.job.id,)

        # Single running job per (dataset_kind, target_code) enforced by partial unique index
        claimed_pair = await sync_repo.claim_next_job(worker_id="worker-a")
        assert claimed_pair is not None
        claimed, _fence = claimed_pair
        async with db_manager.session_factory() as session:
            with pytest.raises(IntegrityError):
                async with session.begin():
                    session.add(
                        SyncJobModel(
                            dataset_kind=claimed.dataset_kind,
                            target_code=claimed.target_code,
                            source_code=claimed.source_code,
                            mode=claimed.mode,
                            status="running",
                            trigger_kind="cli",
                            params={},
                            lease_token="manual-dup-token",
                        )
                    )
                    await session.flush()
    finally:
        await db_manager.dispose()


@pytest.mark.asyncio
async def test_publication_level_execution_fencing_blocks_stale_workers() -> None:
    db_manager = DatabaseManager(get_settings().database_url)
    try:
        await _truncate_sync_and_domain_tables(db_manager)

        prod_repo = SqlAlchemyProductIngestionRepository(db_manager.session_factory)
        ga4_repo = SqlAlchemyAnalyticsIngestionRepository(db_manager.session_factory)
        ads_repo = SqlAlchemyAdsIngestionRepository(db_manager.session_factory)
        sync_repo = SqlAlchemySyncStateRepository(db_manager.session_factory)

        source_desc = SourceDescriptor(
            code="zoca_woocommerce",
            name="Zoca",
            source_type="woocommerce",
        )
        await prod_repo.import_batch(
            source_desc,
            "test-woo-init",
            [_sample_product("101", "SKU-101", "Initial Title", "10.00")],
        )
        await ga4_repo.upsert_property(
            AnalyticsPropertyConfig(
                property_code="zoca-ga4",
                ga4_property_id="111222333",
                display_name="Zoca GA4",
                time_zone="Europe/Madrid",
                currency_code="EUR",
                eligible_source_codes=("zoca_woocommerce",),
                item_id_strategy="sku_then_external_id",
            )
        )
        await ads_repo.upsert_account(
            AdsAccountConfig(
                account_code="zoca-ads",
                customer_id="1234567890",
                display_name="Zoca Ads",
                currency_code="EUR",
                time_zone="Europe/Madrid",
                eligible_source_codes=("zoca_woocommerce",),
                merchant_ids=("123456",),
                item_id_strategy="sku",
            )
        )
        await sync_repo.bootstrap_dataset_states()

        # Enqueue and claim job #1 with short lease
        t0 = datetime.now(UTC)
        await sync_repo.enqueue_job(
            dataset_kind="woocommerce_products",
            target_code="zoca_woocommerce",
            source_code="zoca_woocommerce",
            mode="complete",
        )
        claimed1 = await sync_repo.claim_next_job(worker_id="worker-1", lease_seconds=60)
        assert claimed1 is not None
        job1, stale_fence = claimed1

        # Simulate lease expiry and reclaim -> job #1 is requeued, then worker-2 claims it
        async with db_manager.session_factory() as session, session.begin():
            await session.execute(
                text("UPDATE sync_jobs SET lease_expires_at = :exp WHERE id = :jid"),
                {"exp": t0 - timedelta(seconds=10), "jid": job1.id},
            )
        reclaimed = await sync_repo.reclaim_expired_leases()
        assert reclaimed == (job1.id,)

        claimed2 = await sync_repo.claim_next_job(
            worker_id="worker-2",
            lease_seconds=60,
            now=t0 + timedelta(seconds=300),
        )
        assert claimed2 is not None
        _job2, fresh_fence = claimed2
        assert fresh_fence.lease_token != stale_fence.lease_token

        # Stale worker #1 attempts WooCommerce, GA4, Ads combined, and complete_job -> ALL blocked!
        with pytest.raises(SyncFenceViolationError):
            await prod_repo.import_batch(
                source_desc,
                "test-woo-stale",
                [_sample_product("101", "SKU-101", "STALE OVERWRITE", "999.00")],
                fence=stale_fence,
            )

        with pytest.raises(SyncFenceViolationError):
            await ga4_repo.import_report_snapshot(
                property_code="zoca-ga4",
                report_definition="ga4_item_daily_v1",
                fixture_name="test-ga4-stale",
                currency_code="EUR",
                date_start=date(2026, 11, 1),
                date_end=date(2026, 11, 2),
                quality_metadata={},
                facts=[_sample_ga4_fact(date(2026, 11, 1), "SKU-101")],
                fence=stale_fence,
            )

        with pytest.raises(SyncFenceViolationError):
            await ads_repo.import_combined_snapshot(
                account_code="zoca-ads",
                campaign_report_definition="ads_campaign_daily_v1",
                product_report_definition="ads_product_daily_v1",
                currency_code="EUR",
                date_start=date(2026, 11, 1),
                date_end=date(2026, 11, 2),
                campaign_quality_metadata={},
                product_quality_metadata={},
                campaign_facts=[_sample_ads_campaign_fact(date(2026, 11, 1), "C1")],
                product_facts=[_sample_ads_product_fact(date(2026, 11, 1), "C1", "SKU-101")],
                fence=stale_fence,
            )

        with pytest.raises(SyncFenceViolationError):
            await sync_repo.complete_job(
                fence=stale_fence,
                duration_seconds=Decimal("1.5"),
                watermark_at=t0,
            )

        # Verify ZERO stale writes occurred in DB!
        async with db_manager.session_factory() as session:
            title = await session.scalar(
                select(SourceProductModel.title).where(SourceProductModel.external_id == "101")
            )
            assert title == "Initial Title"
            assert await session.scalar(select(func.count(Ga4ItemDailyFactModel.id))) == 0
            assert await session.scalar(select(func.count(AdsCampaignDailyFactModel.id))) == 0

        # Fresh worker #2 succeeds with fresh_fence!
        await prod_repo.import_batch(
            source_desc,
            "test-woo-fresh",
            [_sample_product("101", "SKU-101", "Fresh Title", "25.00")],
            fence=fresh_fence,
        )
        completed = await sync_repo.complete_job(
            fence=fresh_fence,
            duration_seconds=Decimal("2.0"),
            watermark_at=t0 + timedelta(seconds=130),
        )
        assert completed.status == "succeeded"

        async with db_manager.session_factory() as session:
            title = await session.scalar(
                select(SourceProductModel.title).where(SourceProductModel.external_id == "101")
            )
            assert title == "Fresh Title"
    finally:
        await db_manager.dispose()


@pytest.mark.asyncio
async def test_ads_combined_snapshot_rolls_back_both_tables_on_product_failure() -> None:
    db_manager = DatabaseManager(get_settings().database_url)
    try:
        await _truncate_sync_and_domain_tables(db_manager)
        ads_repo = SqlAlchemyAdsIngestionRepository(db_manager.session_factory)
        await ads_repo.upsert_account(
            AdsAccountConfig(
                account_code="zoca-ads",
                customer_id="1234567890",
                display_name="Zoca Ads",
                currency_code="EUR",
                time_zone="Europe/Madrid",
                eligible_source_codes=(),
                merchant_ids=("123456",),
                item_id_strategy="sku",
            )
        )

        # Seed valid combined snapshot first
        camp_sum, prod_sum = await ads_repo.import_combined_snapshot(
            account_code="zoca-ads",
            campaign_report_definition="ads_campaign_daily_v1",
            product_report_definition="ads_product_daily_v1",
            currency_code="EUR",
            date_start=date(2026, 11, 1),
            date_end=date(2026, 11, 1),
            campaign_quality_metadata={},
            product_quality_metadata={},
            campaign_facts=[_sample_ads_campaign_fact(date(2026, 11, 1), "C1", 5_000_000)],
            product_facts=[_sample_ads_product_fact(date(2026, 11, 1), "C1", "SKU-101", 3_000_000)],
        )
        assert camp_sum.records_created == 1
        assert prod_sum.records_created == 1

        # Now inject a failure during product snapshot persistence after campaign rows write
        with (
            patch.object(
                ads_repo,
                "_import_product_snapshot_in_session",
                side_effect=RuntimeError("simulated product write failure"),
            ),
            pytest.raises(RuntimeError, match="simulated product write failure"),
        ):
            await ads_repo.import_combined_snapshot(
                account_code="zoca-ads",
                campaign_report_definition="ads_campaign_daily_v1",
                product_report_definition="ads_product_daily_v1",
                currency_code="EUR",
                date_start=date(2026, 11, 1),
                date_end=date(2026, 11, 1),
                campaign_quality_metadata={},
                product_quality_metadata={},
                campaign_facts=[_sample_ads_campaign_fact(date(2026, 11, 1), "C1", 9_999_999)],
                product_facts=[
                    _sample_ads_product_fact(date(2026, 11, 1), "C1", "SKU-101", 8_888_888)
                ],
            )

        # Verify BOTH tables retained their exact prior snapshot (5_000_000 & 3_000_000)!
        async with db_manager.session_factory() as session:
            camp_cost = await session.scalar(select(AdsCampaignDailyFactModel.cost_micros))
            prod_cost = await session.scalar(select(AdsProductDailyFactModel.cost_micros))
            assert camp_cost == 5_000_000
            assert prod_cost == 3_000_000
    finally:
        await db_manager.dispose()


@pytest.mark.asyncio
async def test_tax_basis_flip_guard_marks_uncertain_pending_reconciliation() -> None:
    db_manager = DatabaseManager(get_settings().database_url)
    try:
        await _truncate_sync_and_domain_tables(db_manager)
        prod_repo = SqlAlchemyProductIngestionRepository(db_manager.session_factory)
        await prod_repo.import_batch(
            SourceDescriptor(
                code="zoca_woocommerce",
                name="Zoca",
                source_type="woocommerce",
            ),
            "test-woo-tax",
            [_sample_product("101", "SKU-101", "Prod", "10.00")],
        )

        now_v = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
        # Initial verification from unspecified -> tax_exclusive succeeds
        r1 = await prod_repo.update_source_price_tax_basis(
            "zoca_woocommerce",
            price_tax_basis="tax_exclusive",
            provenance="initial",
            verified_at=now_v,
        )
        assert r1.effective_basis == "tax_exclusive"

        # Unverified flip tax_exclusive -> tax_inclusive MUST NOT silently relabel
        r2 = await prod_repo.update_source_price_tax_basis(
            "zoca_woocommerce",
            price_tax_basis="tax_inclusive",
            provenance="metadata_only_sync",
            verified_at=now_v,
            allow_verified_flip=False,
        )
        assert r2.effective_basis == "uncertain_pending_reconciliation"
        async with db_manager.session_factory() as session:
            basis = await session.scalar(
                select(SourceSystemModel.price_tax_basis).where(
                    SourceSystemModel.code == "zoca_woocommerce"
                )
            )
            assert basis == "uncertain_pending_reconciliation"

        # Coordinated verified flip succeeds
        r3 = await prod_repo.update_source_price_tax_basis(
            "zoca_woocommerce",
            price_tax_basis="tax_inclusive",
            provenance="reconciled_full_scan",
            verified_at=now_v,
            allow_verified_flip=True,
        )
        assert r3.effective_basis == "tax_inclusive"
    finally:
        await db_manager.dispose()


@pytest.mark.asyncio
async def test_execution_lock_manager_conflicts_shared_token_and_cancellation_cleanup() -> None:
    db_url = get_settings().database_url
    db_manager = DatabaseManager(db_url)
    lock_mgr = PostgresExecutionLockManager(db_url)
    try:
        key_a = ExecutionLockKey(namespace=LOCK_NS_CATALOGUE, key=1001, label="store-a")
        key_b = ExecutionLockKey(namespace=LOCK_NS_CATALOGUE, key=1002, label="store-b")

        # 1. Overlapping lock on same target blocks; independent target succeeds
        async with lock_mgr.acquire([key_a]):
            with pytest.raises(SyncLockConflictError):
                async with lock_mgr.acquire([key_a]):
                    pass
            # Independent target acquires cleanly concurrently
            async with lock_mgr.acquire([key_b]):
                pass

        # 2. Shared GSC OAuth token-file exclusion across two different properties
        token_path = "/tmp/shared-gsc-token.json"
        locks_prop1 = await resolve_gsc_lock_keys(
            db_manager.session_factory, "prop-one", token_path=token_path
        )
        locks_prop2 = await resolve_gsc_lock_keys(
            db_manager.session_factory, "prop-two", token_path=token_path
        )
        assert gsc_token_file_lock_key(token_path) in locks_prop1
        assert gsc_token_file_lock_key(token_path) in locks_prop2

        async with lock_mgr.acquire(locks_prop1):
            with pytest.raises(SyncLockConflictError):
                async with lock_mgr.acquire(locks_prop2):
                    pass

        # 3. Cleanup on raised exception releases lock immediately
        with pytest.raises(ValueError, match="boom"):
            async with lock_mgr.acquire([key_a]):
                raise ValueError("boom")
        async with lock_mgr.acquire([key_a]):
            pass

        # 4. Cleanup on asyncio.CancelledError releases lock immediately
        acquired_ev = asyncio.Event()

        async def _holder() -> None:
            async with lock_mgr.acquire([key_a]):
                acquired_ev.set()
                await asyncio.sleep(30)

        task = asyncio.create_task(_holder())
        await acquired_ev.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        # Lock MUST now be free immediately!
        async with lock_mgr.acquire([key_a]):
            pass
    finally:
        await db_manager.dispose()
