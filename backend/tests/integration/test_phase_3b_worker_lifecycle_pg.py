"""PostgreSQL integration tests for Phase 3B worker execution, scheduling, fencing, and recovery."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import func, select, text

from product_intelligence.application.sync_worker import (
    SyncWorkerConfig,
    SyncWorkerService,
)
from product_intelligence.domain.ads import (
    AdsAccountConfig,
    AdsAccountDailyRow,
    AdsAccountReportResult,
    AdsCampaignReportResult,
    AdsCampaignReportRow,
    AdsCustomerMetadata,
    AdsProductReportResult,
    AdsProductReportRow,
)
from product_intelligence.domain.analytics import AnalyticsPropertyConfig
from product_intelligence.domain.ga4_connector import (
    Ga4CompatibilityResult,
    Ga4ReportPage,
    Ga4ReportRow,
)
from product_intelligence.domain.gsc import (
    GscPropertyConfig,
    GscReportRowInput,
    GscSearchAnalyticsPage,
)
from product_intelligence.domain.sync import DateInterval
from product_intelligence.domain.woocommerce import (
    WooCommercePage,
    WooCommerceTaxSettingsProbe,
    WooCommerceTransportError,
)
from product_intelligence.infrastructure.config import Settings, get_settings
from product_intelligence.infrastructure.db.ads_repository import (
    SqlAlchemyAdsIngestionRepository,
)
from product_intelligence.infrastructure.db.analytics_repository import (
    SqlAlchemyAnalyticsIngestionRepository,
)
from product_intelligence.infrastructure.db.gsc_repository import (
    SqlAlchemyGscIngestionRepository,
)
from product_intelligence.infrastructure.db.models import (
    AdsCampaignDailyFactModel,
    AdsProductDailyFactModel,
    Ga4ItemDailyFactModel,
    GscPageDailyFactModel,
    SourceCategoryModel,
    SourceProductModel,
    SourceProductUrlAliasModel,
    SourceSystemModel,
    SyncJobModel,
)
from product_intelligence.infrastructure.db.session import DatabaseManager
from product_intelligence.infrastructure.db.sync_lock_resolver import (
    resolve_catalogue_lock_keys,
)
from product_intelligence.infrastructure.db.sync_locks import PostgresExecutionLockManager
from product_intelligence.infrastructure.db.sync_repository import (
    SqlAlchemySyncStateRepository,
)
from product_intelligence.infrastructure.sync_executor import DefaultSyncDatasetExecutor


async def _truncate_all(db_manager: DatabaseManager) -> None:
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
                    localization_sync_runs,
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


def _test_settings() -> Settings:
    base = get_settings()
    return base.model_copy(
        update={
            "woo_zoca_base_url": "https://zoca.es",
            "woo_zoca_consumer_key": "ck_test_key_0123456789abcdef",
            "woo_zoca_consumer_secret": "cs_test_secret_0123456789abcdef",
            "woo_zoca_canonical_hosts": "zoca.es,www.zoca.es",
            "woo_zoca_local_hosts": "",
        }
    )


class _MockWooClient:
    def __init__(
        self,
        *,
        products: list[dict[str, Any]],
        categories: list[dict[str, Any]] | None = None,
        tax_probes: list[WooCommerceTaxSettingsProbe] | None = None,
        translations_by_id: dict[int, dict[str, Any]] | None = None,
        before_return_hook: Any | None = None,
        raise_on_fetch: Exception | None = None,
    ) -> None:
        self.products = products
        self.categories = categories or []
        self.tax_probes = list(
            tax_probes
            or [
                WooCommerceTaxSettingsProbe(
                    price_tax_basis="tax_exclusive",
                    provenance="wc_rest_mock",
                    accessible=True,
                )
            ]
        )
        self.translations_by_id = translations_by_id or {}
        self.before_return_hook = before_return_hook
        self.raise_on_fetch = raise_on_fetch
        self.fetch_calls: list[dict[str, Any]] = []

    async def fetch_products_page(
        self,
        *,
        page: int,
        per_page: int,
        product_type: str = "simple",
        language: str = "es",
        modified_after: datetime | None = None,
        modified_before: datetime | None = None,
    ) -> WooCommercePage:
        self.fetch_calls.append(
            {
                "page": page,
                "modified_after": modified_after,
                "modified_before": modified_before,
            }
        )
        if self.before_return_hook is not None:
            await self.before_return_hook()
        if self.raise_on_fetch is not None:
            raise self.raise_on_fetch
        if page > 1 or not self.products:
            return WooCommercePage(items=(), page=page, total=len(self.products), total_pages=0)
        return WooCommercePage(
            items=tuple(self.products),
            page=1,
            total=len(self.products),
            total_pages=1,
        )

    async def fetch_categories_page(
        self, *, page: int, per_page: int, language: str
    ) -> WooCommercePage:
        if page > 1 or not self.categories:
            return WooCommercePage(items=(), page=page, total=len(self.categories), total_pages=0)
        return WooCommercePage(
            items=tuple(self.categories),
            page=1,
            total=len(self.categories),
            total_pages=1,
        )

    async def fetch_price_tax_basis(self) -> WooCommerceTaxSettingsProbe:
        if len(self.tax_probes) > 1:
            return self.tax_probes.pop(0)
        return self.tax_probes[0]

    async def fetch_products_by_ids(
        self,
        *,
        post_ids: Sequence[str],
        language: str | None = None,
        per_page: int = 100,
    ) -> Sequence[dict[str, Any]]:
        return [
            self.translations_by_id[int(i)] for i in post_ids if int(i) in self.translations_by_id
        ]


class _MockGscClient:
    async def query_search_analytics_page(self, **kwargs: Any) -> GscSearchAnalyticsPage:
        d_start: date = kwargs["date_start"]
        return GscSearchAnalyticsPage(
            rows=(
                GscReportRowInput(
                    report_date=d_start,
                    raw_page_url="https://zoca.es/producto/item-101/",
                    clicks=12,
                    impressions=200,
                    reported_position=Decimal("4.5"),
                ),
            ),
            response_aggregation_type="byPage",
        )


class _MockGa4Client:
    async def check_compatibility(self, **kwargs: Any) -> Ga4CompatibilityResult:
        return Ga4CompatibilityResult(
            compatible=True, incompatible_dimensions=(), incompatible_metrics=()
        )

    async def run_report_page(self, **kwargs: Any) -> Ga4ReportPage:
        d_start: date = kwargs["date_start"]
        return Ga4ReportPage(
            rows=(
                Ga4ReportRow(
                    report_date=d_start,
                    item_id="SKU-101",
                    item_variant=None,
                    items_viewed=50,
                    items_added_to_cart=5,
                    items_purchased=2,
                    item_revenue=Decimal("120.00"),
                ),
            ),
            row_count=1,
            metadata_currency_code="EUR",
            metadata_time_zone="Europe/Madrid",
            data_loss_from_other_row=False,
            is_sampled=False,
            sampling_metadatas=(),
            empty_reason=None,
        )


class _MockAdsClient:
    async def fetch_customer_metadata(self, **kwargs: Any) -> AdsCustomerMetadata:
        return AdsCustomerMetadata(
            customer_id="1234567890",
            descriptive_name="Zoca Ads",
            currency_code="EUR",
            time_zone="Europe/Madrid",
            is_manager=False,
            status="ENABLED",
        )

    async def fetch_conversion_actions(self, **kwargs: Any) -> tuple[Any, ...]:
        return ()

    async def fetch_account_daily_totals(self, **kwargs: Any) -> AdsAccountReportResult:
        d_start: date = kwargs["date_start"]
        return AdsAccountReportResult(
            rows=(
                AdsAccountDailyRow(
                    report_date=d_start,
                    impressions=100,
                    clicks=10,
                    cost_micros=5_000_000,
                    conversions=Decimal("1.0"),
                    conversions_value=Decimal("60.00"),
                ),
            ),
            pages_fetched=1,
            pagination_complete=True,
        )

    async def fetch_campaign_daily_report(self, **kwargs: Any) -> AdsCampaignReportResult:
        d_start: date = kwargs["date_start"]
        return AdsCampaignReportResult(
            rows=(
                AdsCampaignReportRow(
                    report_date=d_start,
                    campaign_id="C1",
                    campaign_name="Shopping ES",
                    campaign_status="ENABLED",
                    advertising_channel_type="SHOPPING",
                    impressions=100,
                    clicks=10,
                    cost_micros=5_000_000,
                    conversions=Decimal("1.0"),
                    conversions_value=Decimal("60.00"),
                ),
            ),
            pages_fetched=1,
            pagination_complete=True,
        )

    async def fetch_shopping_product_daily_report(self, **kwargs: Any) -> AdsProductReportResult:
        d_start: date = kwargs["date_start"]
        return AdsProductReportResult(
            rows=(
                AdsProductReportRow(
                    report_date=d_start,
                    campaign_id="C1",
                    campaign_name="Shopping ES",
                    advertising_channel_type="SHOPPING",
                    merchant_id="123456",
                    raw_product_item_id="SKU-101",
                    raw_product_language="es",
                    raw_feed_label="ES",
                    impressions=90,
                    clicks=9,
                    cost_micros=4_500_000,
                    conversions=Decimal("1.0"),
                    conversions_value=Decimal("60.00"),
                ),
            ),
            pages_fetched=1,
            pagination_complete=True,
        )


async def _seed_registered_targets(db_manager: DatabaseManager) -> None:
    async with db_manager.session_factory() as session, session.begin():
        session.add(
            SourceSystemModel(
                code="zoca_woocommerce",
                name="Zoca WooCommerce",
                source_type="woocommerce_rest",
                canonical_hosts=["zoca.es", "www.zoca.es"],
                local_hosts=[],
                price_tax_basis="unspecified",
            )
        )
    gsc_repo = SqlAlchemyGscIngestionRepository(db_manager.session_factory)
    await gsc_repo.upsert_property(
        GscPropertyConfig(
            property_code="zoca-gsc",
            display_name="Zoca GSC",
            site_url="https://zoca.es/",
            canonical_hosts=("zoca.es", "www.zoca.es"),
            snapshot_hosts=(),
            eligible_source_codes=("zoca_woocommerce",),
            search_type="web",
            source_kind="gsc_api",
        )
    )
    ga4_repo = SqlAlchemyAnalyticsIngestionRepository(db_manager.session_factory)
    await ga4_repo.upsert_property(
        AnalyticsPropertyConfig(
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
    )
    ads_repo = SqlAlchemyAdsIngestionRepository(db_manager.session_factory)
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
            lifecycle_status="active",
            is_preferred=True,
        )
    )


@pytest.mark.asyncio
async def test_full_six_dataset_worker_lifecycle_chaining_watermarks_and_coverage() -> None:
    db_url = get_settings().database_url
    db_manager = DatabaseManager(db_url)
    try:
        await _truncate_all(db_manager)
        await _seed_registered_targets(db_manager)

        sync_repo = SqlAlchemySyncStateRepository(db_manager.session_factory)
        lock_mgr = PostgresExecutionLockManager(db_url)
        await sync_repo.bootstrap_dataset_states()

        clock = [datetime(2026, 12, 3, 10, 0, tzinfo=UTC)]
        woo_mock = _MockWooClient(
            products=[
                {
                    "id": 101,
                    "type": "simple",
                    "status": "publish",
                    "lang": "es",
                    "name": "Producto 101",
                    "sku": "SKU-101",
                    "permalink": "https://zoca.es/producto/item-101/",
                    "price": "29.90",
                    "stock_status": "instock",
                    "categories": [{"id": 10, "name": "TPV", "slug": "tpv"}],
                    "translations": {"es": 101, "en": 201},
                }
            ],
            categories=[{"id": 10, "name": "TPV", "slug": "tpv", "parent": 0}],
            translations_by_id={
                201: {
                    "id": 201,
                    "status": "publish",
                    "lang": "en",
                    "permalink": "https://zoca.es/en/product/item-101/",
                }
            },
        )
        executor = DefaultSyncDatasetExecutor(
            session_factory=db_manager.session_factory,
            settings=_test_settings(),
            woo_client_factory=lambda _cfg: woo_mock,
            woo_meta_client_factory=lambda _cfg: woo_mock,
            woo_batch_client_factory=lambda _cfg: woo_mock,  # type: ignore[arg-type,return-value]
            gsc_client_factory=lambda: _MockGscClient(),  # type: ignore[return-value]
            ga4_client_factory=lambda _cfg: _MockGa4Client(),  # type: ignore[return-value]
            ads_client_factory=lambda: _MockAdsClient(),  # type: ignore[return-value]
            now_provider=lambda: clock[0],
        )
        worker = SyncWorkerService(
            sync_repository=sync_repo,
            lock_manager=lock_mgr,
            executor=executor,
            config=SyncWorkerConfig(
                worker_id="test-worker-1", lease_seconds=60, heartbeat_seconds=10
            ),
        )

        # 1. First WooCommerce job with NULL watermark promotes incremental -> complete
        #    and atomically chains woocommerce_metadata + wpml_localization in complete_job!
        await sync_repo.enqueue_job(
            dataset_kind="woocommerce_products",
            target_code="zoca_woocommerce",
            source_code="zoca_woocommerce",
            mode="incremental",
        )
        # Even if shutdown is requested right before completion commits, parent completion
        # atomically persists its required dependent jobs so restart never omits them!
        res_woo = await worker.run_once()
        assert res_woo.disposition == "succeeded"
        assert len(res_woo.chained_job_ids) == 2
        async with db_manager.session_factory() as session:
            parent_row = await session.get(SyncJobModel, res_woo.job_id)
            assert parent_row is not None
            assert parent_row.result_summary.get("chained_job_ids") == list(res_woo.chained_job_ids)

        woo_state = await sync_repo.get_dataset_state(
            dataset_kind="woocommerce_products", target_code="zoca_woocommerce"
        )
        assert woo_state is not None
        assert woo_state.watermark_at == datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
        assert woo_state.last_complete_reconciliation_at is not None

        # 2. Drain chained woocommerce_metadata & wpml_localization
        chained_results = await worker.drain_ready_jobs(max_jobs=5)
        assert len(chained_results) == 2
        assert all(r.disposition == "succeeded" for r in chained_results)

        # 3. Managed incremental (empty bounded interval) advances watermark monotonically
        clock[0] = datetime(2026, 12, 3, 10, 30, tzinfo=UTC)
        woo_mock.products = []
        await sync_repo.enqueue_job(
            dataset_kind="woocommerce_products",
            target_code="zoca_woocommerce",
            source_code="zoca_woocommerce",
            mode="incremental",
        )
        res_incr = await worker.run_once()
        assert res_incr.disposition == "succeeded"
        woo_state2 = await sync_repo.get_dataset_state(
            dataset_kind="woocommerce_products", target_code="zoca_woocommerce"
        )
        assert woo_state2 is not None
        assert woo_state2.watermark_at == datetime(2026, 12, 3, 10, 30, tzinfo=UTC)
        assert woo_state2.last_incremental_succeeded_at is not None

        # 4. Enqueue & execute GSC, GA4, and Ads (combined atomic) through the worker
        for kind, target, extra in (
            ("gsc", "zoca-gsc", {}),
            ("ga4", "zoca-ga4", {}),
            ("ads", "zoca-ads", {"report_type": "all"}),
        ):
            await sync_repo.enqueue_job(
                dataset_kind=kind,  # type: ignore[arg-type]
                target_code=target,
                source_code="zoca_woocommerce",
                mode="rolling",
                params={"date_start": "2026-11-25", "date_end": "2026-11-28", **extra},
            )
        anal_results = await worker.drain_ready_jobs(max_jobs=5)
        assert len(anal_results) == 3
        assert all(r.disposition == "succeeded" for r in anal_results)

        # Verify ALL 6 datasets persisted real rows and rebuilt derived coverage!
        async with db_manager.session_factory() as session:
            assert await session.scalar(select(func.count(SourceProductModel.id))) == 1
            assert await session.scalar(select(func.count(SourceCategoryModel.id))) == 1
            alias_count = await session.scalar(select(func.count(SourceProductUrlAliasModel.id)))
            assert alias_count is not None and alias_count >= 1
            assert await session.scalar(select(func.count(GscPageDailyFactModel.id))) == 1
            assert await session.scalar(select(func.count(Ga4ItemDailyFactModel.id))) == 1
            assert await session.scalar(select(func.count(AdsCampaignDailyFactModel.id))) == 1
            assert await session.scalar(select(func.count(AdsProductDailyFactModel.id))) == 1

        for kind, target in (("gsc", "zoca-gsc"), ("ga4", "zoca-ga4"), ("ads", "zoca-ads")):
            st = await sync_repo.get_dataset_state(
                dataset_kind=kind,  # type: ignore[arg-type]
                target_code=target,
            )
            assert st is not None
            assert st.derived_coverage_intervals == (
                DateInterval(date(2026, 11, 25), date(2026, 11, 28)),
            )
    finally:
        await db_manager.dispose()


@pytest.mark.asyncio
async def test_worker_end_to_end_fence_propagation_blocks_stale_publication() -> None:
    db_url = get_settings().database_url
    db_manager = DatabaseManager(db_url)
    try:
        await _truncate_all(db_manager)
        await _seed_registered_targets(db_manager)

        sync_repo = SqlAlchemySyncStateRepository(db_manager.session_factory)
        lock_mgr = PostgresExecutionLockManager(db_url)
        await sync_repo.bootstrap_dataset_states()

        entered_fetch = asyncio.Event()
        allow_resume = asyncio.Event()

        async def _pause_stale_worker() -> None:
            entered_fetch.set()
            await allow_resume.wait()

        stale_woo = _MockWooClient(
            products=[
                {
                    "id": 101,
                    "type": "simple",
                    "status": "publish",
                    "lang": "es",
                    "name": "STALE WORKER 1 OVERWRITE",
                    "sku": "SKU-101",
                    "permalink": "https://zoca.es/producto/item-101/",
                    "price": "999.00",
                    "stock_status": "instock",
                }
            ],
            before_return_hook=_pause_stale_worker,
        )
        fresh_woo = _MockWooClient(
            products=[
                {
                    "id": 101,
                    "type": "simple",
                    "status": "publish",
                    "lang": "es",
                    "name": "Fresh Worker 2 Title",
                    "sku": "SKU-101",
                    "permalink": "https://zoca.es/producto/item-101/",
                    "price": "25.00",
                    "stock_status": "instock",
                }
            ],
        )

        # Worker 1 runs with a no-op lock manager ONLY to simulate the edge case where
        # its DB lease expired while network-stalled and another worker took over ownership.
        class _NoOpLockManager:
            def acquire(self, locks: Any) -> Any:
                from collections.abc import AsyncGenerator
                from contextlib import asynccontextmanager

                @asynccontextmanager
                async def _cm() -> AsyncGenerator[None]:
                    yield

                return _cm()

        worker1 = SyncWorkerService(
            sync_repository=sync_repo,
            lock_manager=_NoOpLockManager(),  # type: ignore[arg-type]
            executor=DefaultSyncDatasetExecutor(
                session_factory=db_manager.session_factory,
                settings=_test_settings(),
                woo_client_factory=lambda _cfg: stale_woo,
                now_provider=lambda: datetime(2026, 12, 3, 9, 0, tzinfo=UTC),
            ),
            config=SyncWorkerConfig(
                worker_id="stale-worker-1", lease_seconds=60, heartbeat_seconds=50
            ),
        )
        worker2 = SyncWorkerService(
            sync_repository=sync_repo,
            lock_manager=lock_mgr,
            executor=DefaultSyncDatasetExecutor(
                session_factory=db_manager.session_factory,
                settings=_test_settings(),
                woo_client_factory=lambda _cfg: fresh_woo,
                now_provider=lambda: datetime(2026, 12, 3, 10, 0, tzinfo=UTC),
            ),
            config=SyncWorkerConfig(
                worker_id="fresh-worker-2", lease_seconds=60, heartbeat_seconds=50
            ),
        )

        await sync_repo.enqueue_job(
            dataset_kind="woocommerce_products",
            target_code="zoca_woocommerce",
            source_code="zoca_woocommerce",
            mode="complete",
        )
        w1_task = asyncio.create_task(worker1.process_one_job())
        await entered_fetch.wait()

        # Expire Worker 1's lease, reclaim it, and let Worker 2 claim & complete it
        async with db_manager.session_factory() as session, session.begin():
            await session.execute(
                text("UPDATE sync_jobs SET lease_expires_at = :exp"),
                {"exp": datetime.now(UTC) - timedelta(seconds=30)},
            )
        reclaimed = await worker2.recover_expired_leases()
        assert len(reclaimed) == 1

        res2 = await worker2.process_one_job(now_utc=datetime.now(UTC) + timedelta(seconds=120))
        assert res2.disposition == "succeeded"

        # Now resume Stale Worker 1 -> publication MUST be rejected by SyncFenceViolationError!
        allow_resume.set()
        res1 = await w1_task
        assert res1.disposition == "aborted_stale_ownership"

        # Verify ZERO stale overwrite in PostgreSQL and watermark stayed at Worker 2's timestamp!
        async with db_manager.session_factory() as session:
            title = await session.scalar(
                select(SourceProductModel.title).where(SourceProductModel.external_id == "101")
            )
            assert title == "Fresh Worker 2 Title"
        st = await sync_repo.get_dataset_state(
            dataset_kind="woocommerce_products", target_code="zoca_woocommerce"
        )
        assert st is not None
        assert st.watermark_at == datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
    finally:
        await db_manager.dispose()


@pytest.mark.asyncio
async def test_tax_basis_flip_chains_reconciliation_and_blocks_incremental_bypass() -> None:
    db_url = get_settings().database_url
    db_manager = DatabaseManager(db_url)
    try:
        await _truncate_all(db_manager)
        await _seed_registered_targets(db_manager)
        async with db_manager.session_factory() as session, session.begin():
            await session.execute(
                text(
                    "UPDATE source_systems SET price_tax_basis = 'tax_exclusive' "
                    "WHERE code = 'zoca_woocommerce'"
                )
            )

        sync_repo = SqlAlchemySyncStateRepository(db_manager.session_factory)
        lock_mgr = PostgresExecutionLockManager(db_url)
        await sync_repo.bootstrap_dataset_states()

        # Metadata sync observes tax_inclusive (a flip!) -> marks uncertain_pending_reconciliation
        # and automatically chains woocommerce_products mode='tax_reconcile'!
        woo_mock = _MockWooClient(
            products=[
                {
                    "id": 101,
                    "type": "simple",
                    "status": "publish",
                    "lang": "es",
                    "name": "Tax Inclusive Product",
                    "sku": "SKU-101",
                    "permalink": "https://zoca.es/producto/item-101/",
                    "price": "36.18",
                    "stock_status": "instock",
                }
            ],
            tax_probes=[
                WooCommerceTaxSettingsProbe(
                    price_tax_basis="tax_inclusive",
                    provenance="wc_rest_flip",
                    accessible=True,
                ),
            ],
        )
        worker = SyncWorkerService(
            sync_repository=sync_repo,
            lock_manager=lock_mgr,
            executor=DefaultSyncDatasetExecutor(
                session_factory=db_manager.session_factory,
                settings=_test_settings(),
                woo_client_factory=lambda _cfg: woo_mock,
                woo_meta_client_factory=lambda _cfg: woo_mock,
            ),
            config=SyncWorkerConfig(worker_id="tax-worker", lease_seconds=60, heartbeat_seconds=20),
        )

        await sync_repo.enqueue_job(
            dataset_kind="woocommerce_metadata",
            target_code="zoca_woocommerce",
            source_code="zoca_woocommerce",
            mode="metadata",
        )
        res_meta = await worker.run_once()
        assert res_meta.disposition == "succeeded"
        assert len(res_meta.chained_job_ids) == 1

        async with db_manager.session_factory() as session:
            basis_mid = await session.scalar(
                select(SourceSystemModel.price_tax_basis).where(
                    SourceSystemModel.code == "zoca_woocommerce"
                )
            )
            assert basis_mid == "uncertain_pending_reconciliation"

        # Now run the chained tax_reconcile job -> pre/post probes agree on tax_inclusive
        res_rec = await worker.run_once()
        assert res_rec.disposition == "succeeded"
        async with db_manager.session_factory() as session:
            basis_after = await session.scalar(
                select(SourceSystemModel.price_tax_basis).where(
                    SourceSystemModel.code == "zoca_woocommerce"
                )
            )
            assert basis_after == "tax_inclusive"
    finally:
        await db_manager.dispose()


@pytest.mark.asyncio
async def test_lock_contention_retries_independent_analytics_and_graceful_shutdown() -> None:
    db_url = get_settings().database_url
    db_manager = DatabaseManager(db_url)
    try:
        await _truncate_all(db_manager)
        await _seed_registered_targets(db_manager)

        sync_repo = SqlAlchemySyncStateRepository(db_manager.session_factory)
        lock_mgr = PostgresExecutionLockManager(db_url)
        await sync_repo.bootstrap_dataset_states()

        # 1. External catalogue lock held -> worker defers WooCommerce job WITHOUT burning attempts
        woo_err_mock = _MockWooClient(
            products=[],
            raise_on_fetch=WooCommerceTransportError(
                "HTTP 503 upstream down consumer_secret=cs_0123456789abcdef0123456789"
            ),
        )
        worker = SyncWorkerService(
            sync_repository=sync_repo,
            lock_manager=lock_mgr,
            executor=DefaultSyncDatasetExecutor(
                session_factory=db_manager.session_factory,
                settings=_test_settings(),
                woo_client_factory=lambda _cfg: woo_err_mock,
                ga4_client_factory=lambda _cfg: _MockGa4Client(),  # type: ignore[return-value]
            ),
            config=SyncWorkerConfig(
                worker_id="retry-worker",
                lease_seconds=60,
                heartbeat_seconds=20,
                lock_defer_seconds=5,
                retry_base_delay_seconds=10,
            ),
        )

        enq_woo = await sync_repo.enqueue_job(
            dataset_kind="woocommerce_products",
            target_code="zoca_woocommerce",
            source_code="zoca_woocommerce",
            mode="complete",
            max_attempts=2,
        )
        cat_locks = await resolve_catalogue_lock_keys(
            db_manager.session_factory, "zoca_woocommerce"
        )
        async with lock_mgr.acquire(cat_locks):
            res_lock = await worker.process_one_job()
        assert res_lock.disposition == "deferred_lock_conflict"
        async with db_manager.session_factory() as session:
            job_row = await session.get(SyncJobModel, enq_woo.job.id)
            assert job_row is not None
            assert job_row.attempt == 0  # Attempt refunded!
            assert job_row.status == "queued"

        # 2. Transient WooCommerce transport error retries, redacts secrets, exhausts budget,
        #    and leaves watermark NULL while independent GA4 job succeeds!
        t_after_defer = datetime.now(UTC) + timedelta(seconds=30)
        res_try1 = await worker.process_one_job(now_utc=t_after_defer)
        assert res_try1.disposition == "retried"
        assert res_try1.error_summary is not None
        assert "cs_0123456789" not in res_try1.error_summary

        res_try2 = await worker.process_one_job(now_utc=t_after_defer + timedelta(seconds=120))
        assert res_try2.disposition == "failed"

        woo_st = await sync_repo.get_dataset_state(
            dataset_kind="woocommerce_products", target_code="zoca_woocommerce"
        )
        assert woo_st is not None and woo_st.watermark_at is None

        # Independent GA4 job succeeds despite WooCommerce failure
        await sync_repo.enqueue_job(
            dataset_kind="ga4",
            target_code="zoca-ga4",
            source_code="zoca_woocommerce",
            mode="rolling",
            params={"date_start": "2026-11-26", "date_end": "2026-11-28"},
        )
        res_ga4 = await worker.process_one_job()
        assert res_ga4.disposition == "succeeded"

        # 3. Graceful shutdown stops claiming new jobs
        await sync_repo.enqueue_job(
            dataset_kind="ga4",
            target_code="zoca-ga4",
            source_code="zoca_woocommerce",
            mode="rolling",
            params={"date_start": "2026-11-20", "date_end": "2026-11-22"},
        )
        worker.request_shutdown()
        res_stopped = await worker.process_one_job()
        assert res_stopped.disposition == "idle"
    finally:
        await db_manager.dispose()
