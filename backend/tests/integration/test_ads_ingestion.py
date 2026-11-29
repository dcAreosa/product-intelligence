"""PostgreSQL integration tests & scale benchmark for Google Ads ingestion and API."""

from __future__ import annotations

import time
import tracemalloc
from datetime import date
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from product_intelligence.application.ads_queries import AdsQueryService
from product_intelligence.application.ads_sync import AdsSyncService
from product_intelligence.domain.ads import (
    ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
    ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
    AdsAccountConfig,
    AdsAccountDailyRow,
    AdsAccountReportResult,
    AdsCampaignReportResult,
    AdsCampaignReportRow,
    AdsConversionActionMetadata,
    AdsCustomerMetadata,
    AdsProductReportResult,
    AdsProductReportRow,
    AdsTransportError,
    AdsValidationError,
    GoogleAdsApiClient,
)
from product_intelligence.infrastructure.config import get_settings
from product_intelligence.infrastructure.db.ads_repository import (
    SqlAlchemyAdsIngestionRepository,
    SqlAlchemyAdsQueryRepository,
)
from product_intelligence.infrastructure.db.models import (
    AdsAccountModel,
    AdsCampaignDailyFactModel,
    AdsImportRunModel,
    AdsProductDailyFactModel,
    CanonicalProductModel,
    IngestionRunModel,
    LocalizationSyncRunModel,
    MatchCandidateModel,
    ReconciliationDecisionModel,
    SourceCategoryModel,
    SourceProductCategoryModel,
    SourceProductIdentifierHistoryModel,
    SourceProductModel,
    SourceProductUrlAliasModel,
    SourceSystemModel,
)
from product_intelligence.infrastructure.db.session import DatabaseManager


class _FakeAdsApiClient(GoogleAdsApiClient):
    def __init__(
        self,
        *,
        customer: AdsCustomerMetadata,
        conversion_actions: tuple[AdsConversionActionMetadata, ...] = (),
        account_rows: tuple[AdsAccountDailyRow, ...] = (),
        campaign_rows: tuple[AdsCampaignReportRow, ...] = (),
        product_rows: tuple[AdsProductReportRow, ...] = (),
        fail_on_product: bool = False,
        incomplete_product_pagination: bool = False,
    ) -> None:
        self._customer = customer
        self._actions = conversion_actions
        self._account_rows = account_rows
        self._campaign_rows = campaign_rows
        self._product_rows = product_rows
        self._fail_on_product = fail_on_product
        self._incomplete_product_pagination = incomplete_product_pagination

    async def fetch_customer_metadata(
        self, *, customer_id: str, login_customer_id: str | None = None
    ) -> AdsCustomerMetadata:
        return self._customer

    async def fetch_conversion_actions(
        self, *, customer_id: str, login_customer_id: str | None = None
    ) -> tuple[AdsConversionActionMetadata, ...]:
        return self._actions

    async def fetch_account_daily_totals(
        self,
        *,
        customer_id: str,
        date_start: date,
        date_end: date,
        login_customer_id: str | None = None,
        max_pages: int = 20,
    ) -> AdsAccountReportResult:
        return AdsAccountReportResult(
            rows=self._account_rows,
            pages_fetched=1,
            pagination_complete=True,
        )

    async def fetch_campaign_daily_report(
        self,
        *,
        customer_id: str,
        date_start: date,
        date_end: date,
        login_customer_id: str | None = None,
        max_pages: int = 50,
    ) -> AdsCampaignReportResult:
        return AdsCampaignReportResult(
            rows=self._campaign_rows,
            pages_fetched=1,
            pagination_complete=True,
        )

    async def fetch_shopping_product_daily_report(
        self,
        *,
        customer_id: str,
        date_start: date,
        date_end: date,
        login_customer_id: str | None = None,
        max_pages: int = 100,
    ) -> AdsProductReportResult:
        if self._fail_on_product:
            raise AdsTransportError("Simulated upstream Ads transport failure mid-sync.")
        return AdsProductReportResult(
            rows=self._product_rows,
            pages_fetched=1,
            pagination_complete=not self._incomplete_product_pagination,
        )


async def _reset_catalog_and_ads(db_manager: DatabaseManager) -> dict[str, int]:
    async with db_manager.session_factory() as session, session.begin():
        for model in (
            AdsProductDailyFactModel,
            AdsCampaignDailyFactModel,
            AdsImportRunModel,
            AdsAccountModel,
            MatchCandidateModel,
            ReconciliationDecisionModel,
            LocalizationSyncRunModel,
            SourceProductUrlAliasModel,
            SourceProductIdentifierHistoryModel,
            SourceProductCategoryModel,
            SourceCategoryModel,
            SourceProductModel,
            CanonicalProductModel,
            IngestionRunModel,
            SourceSystemModel,
        ):
            await session.execute(delete(model))

        zoca_src = SourceSystemModel(
            code="zoca_woocommerce",
            name="Zoca WooCommerce",
            source_type="woocommerce_rest",
        )
        digalco_src = SourceSystemModel(
            code="digalco_woocommerce",
            name="Digalco WooCommerce",
            source_type="woocommerce_rest",
        )
        session.add_all([zoca_src, digalco_src])
        await session.flush()

        c_fuji = CanonicalProductModel(canonical_slug="fuji-esprimo", title="Fujitsu ESPRIMO Q958")
        c_ssd_a = CanonicalProductModel(canonical_slug="ssd-480-a", title="SSD 480GB Batch A")
        c_ssd_b = CanonicalProductModel(canonical_slug="ssd-480-b", title="SSD 480GB Batch B")
        c_digalco = CanonicalProductModel(canonical_slug="digalco-item", title="Digalco Exclusive")
        c_blank = CanonicalProductModel(canonical_slug="blank-sku-item", title="Blank SKU Item")
        session.add_all([c_fuji, c_ssd_a, c_ssd_b, c_digalco, c_blank])
        await session.flush()

        session.add_all(
            [
                SourceProductModel(
                    source_system_id=zoca_src.id,
                    canonical_product_id=c_fuji.id,
                    external_id="247421",
                    sku="FUJI00302",
                    language_code="es",
                    title="Fujitsu ESPRIMO Q958",
                    status="publish",
                    product_type="simple",
                    currency="EUR",
                    stock_status="instock",
                    is_active=True,
                    content_hash="h-fuji",
                    raw_payload={},
                ),
                SourceProductModel(
                    source_system_id=zoca_src.id,
                    canonical_product_id=c_ssd_a.id,
                    external_id="57852",
                    sku="SSD480SATA25",
                    language_code="es",
                    title="SSD 480GB Batch A",
                    status="publish",
                    product_type="simple",
                    currency="EUR",
                    stock_status="instock",
                    is_active=True,
                    content_hash="h-ssd-a",
                    raw_payload={},
                ),
                SourceProductModel(
                    source_system_id=zoca_src.id,
                    canonical_product_id=c_ssd_b.id,
                    external_id="57856",
                    sku="SSD480SATA25",
                    language_code="es",
                    title="SSD 480GB Batch B",
                    status="publish",
                    product_type="simple",
                    currency="EUR",
                    stock_status="instock",
                    is_active=True,
                    content_hash="h-ssd-b",
                    raw_payload={},
                ),
                SourceProductModel(
                    source_system_id=digalco_src.id,
                    canonical_product_id=c_digalco.id,
                    external_id="274663",
                    sku="SHA00001",
                    language_code="es",
                    title="Digalco Exclusive",
                    status="publish",
                    product_type="simple",
                    currency="EUR",
                    stock_status="instock",
                    is_active=True,
                    content_hash="h-digalco",
                    raw_payload={},
                ),
                # Blank SKU product in Zoca catalog must NEVER absorb blank Ads product_item_id
                SourceProductModel(
                    source_system_id=zoca_src.id,
                    canonical_product_id=c_blank.id,
                    external_id="999001",
                    sku="",
                    language_code="es",
                    title="Blank SKU Item",
                    status="publish",
                    product_type="simple",
                    currency="EUR",
                    stock_status="instock",
                    is_active=True,
                    content_hash="h-blank",
                    raw_payload={},
                ),
            ]
        )
        await session.flush()
        return {"c_fuji": c_fuji.id}


def _zoca_cfg() -> AdsAccountConfig:
    return AdsAccountConfig(
        account_code="zoca-ads",
        customer_id="1234567890",
        display_name="Zoca Google Ads",
        currency_code="EUR",
        time_zone="Europe/Madrid",
        eligible_source_codes=("zoca_woocommerce",),
        merchant_ids=("100000001",),
    )


def _zoca_meta(currency: str = "EUR") -> AdsCustomerMetadata:
    return AdsCustomerMetadata(
        customer_id="1234567890",
        descriptive_name="Zoca",
        currency_code=currency,
        time_zone="Europe/Madrid",
        is_manager=False,
        status="ENABLED",
    )


def _zoca_actions() -> tuple[AdsConversionActionMetadata, ...]:
    return (
        AdsConversionActionMetadata(
            conversion_action_id="7012719765",
            name="RDG - Purchase",
            category="PURCHASE",
            action_type="WEBPAGE",
            status="ENABLED",
            primary_for_goal=True,
            include_in_conversions_metric=True,
            counting_type="MANY_PER_CLICK",
            attribution_model="GOOGLE_SEARCH_ATTRIBUTION_DATA_DRIVEN",
            default_currency_code="EUR",
            default_value=Decimal("1"),
            always_use_default_value=False,
        ),
        AdsConversionActionMetadata(
            conversion_action_id="7012719783",
            name="RDG - View Item",
            category="DEFAULT",
            action_type="WEBPAGE",
            status="ENABLED",
            primary_for_goal=False,
            include_in_conversions_metric=False,
            counting_type="MANY_PER_CLICK",
            attribution_model="GOOGLE_SEARCH_ATTRIBUTION_DATA_DRIVEN",
            default_currency_code="EUR",
            default_value=Decimal("1"),
            always_use_default_value=False,
        ),
    )


async def test_ads_ingestion_lifecycle_attribution_rollback_and_api(
    client: AsyncClient,
) -> None:
    db_manager = DatabaseManager(get_settings().database_url)
    try:
        ids = await _reset_catalog_and_ads(db_manager)
        repo = SqlAlchemyAdsIngestionRepository(db_manager.session_factory)
        cfg = _zoca_cfg()

        v1_campaign = (
            AdsCampaignReportRow(
                report_date=date(2026, 11, 16),
                campaign_id="22210679442",
                campaign_name="RDG_PM_Shopping - ES - Oferta",
                campaign_status="ENABLED",
                advertising_channel_type="PERFORMANCE_MAX",
                impressions=1000,
                clicks=50,
                cost_micros=25000000,
                conversions=Decimal("3.456789"),
                conversions_value=Decimal("410.500000"),
            ),
            AdsCampaignReportRow(
                report_date=date(2026, 11, 16),
                campaign_id="22154606115",
                campaign_name="RB - ES - Branding",
                campaign_status="ENABLED",
                advertising_channel_type="SEARCH",
                impressions=80,
                clicks=12,
                cost_micros=5000000,
                conversions=Decimal("1.000000"),
                conversions_value=Decimal("120.000000"),
            ),
        )
        v1_products = (
            # Multi-feed ES + FR for FUJI00302
            AdsProductReportRow(
                report_date=date(2026, 11, 16),
                campaign_id="22210679442",
                campaign_name="RDG_PM_Shopping - ES - Oferta",
                advertising_channel_type="PERFORMANCE_MAX",
                merchant_id="100000001",
                raw_product_item_id="fuji00302",
                raw_product_language="languageConstants/1003",
                raw_feed_label="ES",
                impressions=1500,
                clicks=30,
                cost_micros=18000000,
                conversions=Decimal("2.456789"),
                conversions_value=Decimal("310.500000"),
            ),
            AdsProductReportRow(
                report_date=date(2026, 11, 16),
                campaign_id="24235249335",
                campaign_name="RDG_PM_Shopping - FR",
                advertising_channel_type="PERFORMANCE_MAX",
                merchant_id="100000001",
                raw_product_item_id="fuji00302",
                raw_product_language="languageConstants/1002",
                raw_feed_label="FR",
                impressions=200,
                clicks=5,
                cost_micros=2000000,
                conversions=Decimal("0.000000"),
                conversions_value=Decimal("0.000000"),
            ),
            # Ambiguous duplicate SKU in zoca_woocommerce
            AdsProductReportRow(
                report_date=date(2026, 11, 16),
                campaign_id="22210679442",
                campaign_name="RDG_PM_Shopping - ES - Oferta",
                advertising_channel_type="PERFORMANCE_MAX",
                merchant_id="100000001",
                raw_product_item_id="ssd480sata25",
                raw_product_language="languageConstants/1003",
                raw_feed_label="ES",
                impressions=90,
                clicks=3,
                cost_micros=465199,
                conversions=Decimal("0.000000"),
                conversions_value=Decimal("0.000000"),
            ),
            # SKU present ONLY in digalco_woocommerce -> must remain unmatched for zoca-ads
            AdsProductReportRow(
                report_date=date(2026, 11, 16),
                campaign_id="22210679442",
                campaign_name="RDG_PM_Shopping - ES - Oferta",
                advertising_channel_type="PERFORMANCE_MAX",
                merchant_id="100000001",
                raw_product_item_id="sha00001",
                raw_product_language="languageConstants/1014",
                raw_feed_label="PT",
                impressions=40,
                clicks=2,
                cost_micros=1000000,
                conversions=Decimal("0.000000"),
                conversions_value=Decimal("0.000000"),
            ),
            # Blank product_item_id + unknown future language constant -> preserved, never matched
            AdsProductReportRow(
                report_date=date(2026, 11, 16),
                campaign_id="24235249335",
                campaign_name="RDG_PM_Shopping - FR",
                advertising_channel_type="PERFORMANCE_MAX",
                merchant_id="100000001",
                raw_product_item_id="",
                raw_product_language="languageConstants/9999",
                raw_feed_label="",
                impressions=12,
                clicks=1,
                cost_micros=326984,
                conversions=Decimal("0.000000"),
                conversions_value=Decimal("0.000000"),
            ),
        )
        acct_rows = (
            AdsAccountDailyRow(
                report_date=date(2026, 11, 16),
                impressions=1080,
                clicks=62,
                cost_micros=30000000,
                conversions=Decimal("4.456789"),
                conversions_value=Decimal("530.500000"),
            ),
        )

        # 1. Dry-run before account registration: ZERO rows written anywhere
        c_v1 = _FakeAdsApiClient(
            customer=_zoca_meta(),
            conversion_actions=_zoca_actions(),
            account_rows=acct_rows,
            campaign_rows=v1_campaign,
            product_rows=v1_products,
        )
        dry_res = await AdsSyncService(client=c_v1, ingestion_repository=repo).sync_reports(
            cfg,
            date_start=date(2026, 11, 16),
            date_end=date(2026, 11, 16),
            dry_run=True,
        )
        assert dry_res.dry_run is True
        assert dry_res.campaign_summary is not None
        assert dry_res.campaign_summary.records_created == 2
        assert dry_res.product_summary is not None
        assert dry_res.product_summary.records_created == 5
        async with db_manager.session_factory() as session:
            assert (await session.scalar(select(func.count(AdsAccountModel.id)))) == 0
            assert (await session.scalar(select(func.count(AdsImportRunModel.id)))) == 0

        # 2. Real import -> persisted atomically
        real_res = await AdsSyncService(client=c_v1, ingestion_repository=repo).sync_reports(
            cfg,
            date_start=date(2026, 11, 16),
            date_end=date(2026, 11, 16),
        )
        assert real_res.campaign_summary is not None
        assert real_res.campaign_summary.records_created == 2
        assert real_res.product_summary is not None
        assert real_res.product_summary.records_created == 5

        # 3. Idempotent re-import -> 0 created, 0 updated, exact unchanged
        idem_res = await AdsSyncService(client=c_v1, ingestion_repository=repo).sync_reports(
            cfg,
            date_start=date(2026, 11, 16),
            date_end=date(2026, 11, 16),
        )
        assert idem_res.campaign_summary is not None
        assert idem_res.campaign_summary.records_unchanged == 2
        assert idem_res.campaign_summary.records_updated == 0
        assert idem_res.product_summary is not None
        assert idem_res.product_summary.records_unchanged == 5
        assert idem_res.product_summary.records_updated == 0

        # 4. Failed import rollback (upstream failure mid-run) preserves prior committed facts
        failing_client = _FakeAdsApiClient(
            customer=_zoca_meta(),
            conversion_actions=_zoca_actions(),
            account_rows=acct_rows,
            campaign_rows=v1_campaign,
            product_rows=v1_products,
            fail_on_product=True,
        )
        with pytest.raises(AdsTransportError, match="Simulated upstream"):
            await AdsSyncService(client=failing_client, ingestion_repository=repo).sync_reports(
                cfg,
                date_start=date(2026, 11, 16),
                date_end=date(2026, 11, 16),
            )
        async with db_manager.session_factory() as session:
            assert (await session.scalar(select(func.count(AdsProductDailyFactModel.id)))) == 5
            failed_cnt = await session.scalar(
                select(func.count(AdsImportRunModel.id)).where(AdsImportRunModel.status == "failed")
            )
            assert failed_cnt == 1

        # 5. Incomplete pagination raises validation error and leaves prior facts untouched
        partial_client = _FakeAdsApiClient(
            customer=_zoca_meta(),
            conversion_actions=_zoca_actions(),
            account_rows=acct_rows,
            campaign_rows=v1_campaign,
            product_rows=v1_products,
            incomplete_product_pagination=True,
        )
        with pytest.raises(AdsValidationError, match="incomplete"):
            await AdsSyncService(client=partial_client, ingestion_repository=repo).sync_reports(
                cfg,
                date_start=date(2026, 11, 16),
                date_end=date(2026, 11, 16),
            )

        # 6. Attribution restatement (conversions revised) + disappearance of sha00001 row
        v2_products = (
            AdsProductReportRow(
                report_date=date(2026, 11, 16),
                campaign_id="22210679442",
                campaign_name="RDG_PM_Shopping - ES - Oferta",
                advertising_channel_type="PERFORMANCE_MAX",
                merchant_id="100000001",
                raw_product_item_id="fuji00302",
                raw_product_language="languageConstants/1003",
                raw_feed_label="ES",
                impressions=1500,
                clicks=30,
                cost_micros=18000000,
                conversions=Decimal("3.000000"),  # Restated conversions
                conversions_value=Decimal("395.000000"),
            ),
            v1_products[1],
            v1_products[2],
            # sha00001 removed
            v1_products[4],
        )
        v2_client = _FakeAdsApiClient(
            customer=_zoca_meta(),
            conversion_actions=_zoca_actions(),
            account_rows=acct_rows,
            campaign_rows=v1_campaign,
            product_rows=v2_products,
        )
        restated = await AdsSyncService(client=v2_client, ingestion_repository=repo).sync_reports(
            cfg,
            date_start=date(2026, 11, 16),
            date_end=date(2026, 11, 16),
            report_type="product",
        )
        assert restated.product_summary is not None
        assert restated.product_summary.records_updated == 1
        assert restated.product_summary.records_unchanged == 3
        assert restated.product_summary.records_removed == 1

        # 7. DB-level unique grain check rejects duplicate row insert directly
        async with db_manager.session_factory() as session:
            acct_row = await session.scalar(
                select(AdsAccountModel).where(AdsAccountModel.account_code == "zoca-ads")
            )
            assert acct_row is not None
            session.add(
                AdsCampaignDailyFactModel(
                    account_id=acct_row.id,
                    last_import_run_id=None,
                    report_definition=ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
                    report_date=date(2026, 11, 16),
                    campaign_id="22210679442",
                    campaign_name="Dup",
                    campaign_status="ENABLED",
                    advertising_channel_type="PERFORMANCE_MAX",
                    currency_code="EUR",
                    impressions=1,
                    clicks=1,
                    cost_micros=1,
                    conversions=Decimal("0"),
                    conversions_value=Decimal("0"),
                    content_hash="x",
                )
            )
            with pytest.raises(IntegrityError):
                await session.commit()
            await session.rollback()

        # 8. Separate account isolation (USD account does not mix with EUR zoca-ads)
        other_cfg = AdsAccountConfig(
            account_code="other-usd-ads",
            customer_id="1112223334",
            display_name="Other USD Ads",
            currency_code="USD",
            time_zone="America/New_York",
            eligible_source_codes=("digalco_woocommerce",),
            merchant_ids=("999999999",),
            lifecycle_status="legacy",
            is_preferred=False,
        )
        other_client = _FakeAdsApiClient(
            customer=AdsCustomerMetadata(
                customer_id="1112223334",
                descriptive_name="Other",
                currency_code="USD",
                time_zone="America/New_York",
                is_manager=False,
                status="ENABLED",
            ),
            conversion_actions=_zoca_actions(),
            account_rows=(
                AdsAccountDailyRow(
                    report_date=date(2026, 11, 16),
                    impressions=10,
                    clicks=1,
                    cost_micros=500000,
                    conversions=Decimal("0"),
                    conversions_value=Decimal("0"),
                ),
            ),
            campaign_rows=(
                AdsCampaignReportRow(
                    report_date=date(2026, 11, 16),
                    campaign_id="90001",
                    campaign_name="USD Camp",
                    campaign_status="ENABLED",
                    advertising_channel_type="SEARCH",
                    impressions=10,
                    clicks=1,
                    cost_micros=500000,
                    conversions=Decimal("0"),
                    conversions_value=Decimal("0"),
                ),
            ),
        )
        await AdsSyncService(client=other_client, ingestion_repository=repo).sync_reports(
            other_cfg,
            date_start=date(2026, 11, 16),
            date_end=date(2026, 11, 16),
            report_type="campaign",
        )

        # 9. Verify read-only HTTP API endpoints & failure responses
        accts_resp = await client.get("/api/v1/ads/accounts")
        assert accts_resp.status_code == 200
        acct_codes = [a["account_code"] for a in accts_resp.json()]
        assert acct_codes == ["zoca-ads", "other-usd-ads"]

        sum_resp = await client.get(
            "/api/v1/ads/summary",
            params={
                "account_code": "zoca-ads",
                "date_from": "2026-11-16",
                "date_to": "2026-11-16",
            },
        )
        assert sum_resp.status_code == 200
        s = sum_resp.json()
        assert s["currency_code"] == "EUR"
        assert s["campaign_cost_micros"] == 30000000
        assert Decimal(s["campaign_cost_eur"]) == Decimal("30.000000")
        assert Decimal(s["campaign_conversions"]) == Decimal("4.456789")
        # Product spend = 18M + 2M + 465199 + 326984 = 20,792,183 micros
        assert s["product_cost_micros"] == 20792183
        cov = s["identity_coverage"]
        assert cov["distinct_product_item_ids"] == 2  # FUJI00302 & SSD480SATA25
        assert cov["exact_matched_ids"] == 1
        assert cov["ambiguous_ids"] == 1
        assert cov["ambiguous_skus"] == ["SSD480SATA25"]
        assert cov["blank_identifier_rows"] == 1
        assert cov["matched_clicks"] == 35  # 30 ES + 5 FR

        prods_resp = await client.get(
            "/api/v1/ads/products",
            params={
                "account_code": "zoca-ads",
                "date_from": "2026-11-16",
                "date_to": "2026-11-16",
                "match_status": "matched",
            },
        )
        assert prods_resp.status_code == 200
        p_data = prods_resp.json()
        assert p_data["total"] == 2  # ES + FR feeds for FUJI00302 kept separate
        assert p_data["items"][0]["canonical_product_id"] == ids["c_fuji"]
        assert p_data["items"][0]["product_language"] == "es"
        assert p_data["items"][1]["product_language"] == "fr"

        blank_resp = await client.get(
            "/api/v1/ads/products",
            params={
                "account_code": "zoca-ads",
                "date_from": "2026-11-16",
                "date_to": "2026-11-16",
                "match_status": "blank",
            },
        )
        assert blank_resp.status_code == 200
        blank_item = blank_resp.json()["items"][0]
        assert blank_item["canonical_product_id"] is None
        assert blank_item["product_language"] == "languageConstants/9999"

        camps_resp = await client.get(
            "/api/v1/ads/campaigns",
            params={
                "account_code": "zoca-ads",
                "date_from": "2026-11-16",
                "date_to": "2026-11-16",
            },
        )
        assert camps_resp.status_code == 200
        assert len(camps_resp.json()) == 2

        imports_resp = await client.get("/api/v1/ads/imports", params={"account_code": "zoca-ads"})
        assert imports_resp.status_code == 200
        assert len(imports_resp.json()) >= 5

        assert (
            await client.get(
                "/api/v1/ads/summary",
                params={
                    "account_code": "missing-account",
                    "date_from": "2026-11-16",
                    "date_to": "2026-11-16",
                },
            )
        ).status_code == 404

        assert (
            await client.get(
                "/api/v1/ads/summary",
                params={
                    "account_code": "zoca-ads",
                    "date_from": "2026-11-20",
                    "date_to": "2026-11-16",
                },
            )
        ).status_code == 422
    finally:
        await db_manager.dispose()


@pytest.mark.performance
async def test_ads_55k_product_import_and_read_benchmark() -> None:
    """Benchmark importing, reimporting, and querying 55,000 product rows in PostgreSQL."""
    db_manager = DatabaseManager(get_settings().database_url)
    try:
        await _reset_catalog_and_ads(db_manager)
        repo = SqlAlchemyAdsIngestionRepository(db_manager.session_factory)
        from product_intelligence.domain.auth import PrincipalContext

        query_svc = AdsQueryService(
            SqlAlchemyAdsQueryRepository(db_manager.session_factory),
            default_principal=PrincipalContext.full_readonly_for_tests(),
        )
        cfg = _zoca_cfg()

        # Generate 55,000 distinct grain rows (2,500 items x 22 days)
        rows = tuple(
            AdsProductReportRow(
                report_date=date(2026, 10, 1 + (i % 22)),
                campaign_id="22210679442",
                campaign_name="RDG_PM_Shopping - ES",
                advertising_channel_type="PERFORMANCE_MAX",
                merchant_id="100000001",
                raw_product_item_id="fuji00302" if (i // 22) == 0 else f"sku{i // 22:05d}",
                raw_product_language="languageConstants/1003",
                raw_feed_label="ES",
                impressions=10 + (i % 50),
                clicks=1 if i % 5 == 0 else 0,
                cost_micros=250000,
                conversions=Decimal("0"),
                conversions_value=Decimal("0"),
            )
            for i in range(55000)
        )
        fake_client = _FakeAdsApiClient(
            customer=_zoca_meta(),
            conversion_actions=_zoca_actions(),
            account_rows=(),
            campaign_rows=(),
            product_rows=rows,
        )
        sync_svc = AdsSyncService(client=fake_client, ingestion_repository=repo)

        tracemalloc.start()
        t0 = time.perf_counter()
        res_initial = await sync_svc.sync_reports(
            cfg,
            date_start=date(2026, 10, 1),
            date_end=date(2026, 10, 22),
            report_type="product",
        )
        t_insert = time.perf_counter() - t0

        t1 = time.perf_counter()
        res_reimport = await sync_svc.sync_reports(
            cfg,
            date_start=date(2026, 10, 1),
            date_end=date(2026, 10, 22),
            report_type="product",
        )
        t_reimport = time.perf_counter() - t1

        t2 = time.perf_counter()
        summary = await query_svc.get_summary(
            account_code="zoca-ads",
            date_from=date(2026, 10, 1),
            date_to=date(2026, 10, 22),
        )
        t_read_cold = time.perf_counter() - t2

        t3 = time.perf_counter()
        summary_warm = await query_svc.get_summary(
            account_code="zoca-ads",
            date_from=date(2026, 10, 1),
            date_to=date(2026, 10, 22),
        )
        t_read_warm = time.perf_counter() - t3

        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        assert res_initial.product_summary is not None
        assert res_initial.product_summary.records_created == 55000
        assert res_reimport.product_summary is not None
        assert res_reimport.product_summary.records_unchanged == 55000
        assert summary.product_rows == 55000
        assert summary.product_cost_micros == 55000 * 250000
        assert summary.identity_coverage.exact_matched_ids == 1
        assert summary.identity_coverage.matched_cost_micros == 22 * 250000
        assert summary_warm.product_cost_micros == summary.product_cost_micros
        assert ACTIVE_ADS_PRODUCT_REPORT_DEFINITION == "daily_shopping_performance_v1"
        assert t_insert < 30.0
        assert t_reimport < 20.0
        assert t_read_cold < 0.75
        assert t_read_warm < 0.75
        assert peak_bytes < 512 * 1024 * 1024
        print(
            f"\n[ADS 55K BENCHMARK] insert={t_insert:.2f}s, reimport={t_reimport:.2f}s, "
            f"read_cold={t_read_cold * 1000:.1f}ms, read_warm={t_read_warm * 1000:.1f}ms, "
            f"peak_mem_mb={peak_bytes / (1024 * 1024):.1f}"
        )

        # Also benchmark unified intelligence explorer & cohort queries over 55,000 Ads rows
        from product_intelligence.application.intelligence_service import UnifiedIntelligenceService
        from product_intelligence.infrastructure.db.intelligence import (
            SqlAlchemyAdsIntelligenceReader,
            SqlAlchemyAnalyticalReadScope,
            SqlAlchemyCatalogIntelligenceReader,
            SqlAlchemyGa4IntelligenceReader,
            SqlAlchemyGscIntelligenceReader,
        )

        intel = UnifiedIntelligenceService.from_readers(
            read_scope=SqlAlchemyAnalyticalReadScope(db_manager.session_factory),
            catalog_reader=SqlAlchemyCatalogIntelligenceReader(),
            gsc_reader=SqlAlchemyGscIntelligenceReader(),
            ga4_reader=SqlAlchemyGa4IntelligenceReader(),
            ads_reader=SqlAlchemyAdsIntelligenceReader(),
            default_principal=PrincipalContext.full_readonly_for_tests(),
        )
        t_exp0 = time.perf_counter()
        exp_page = await intel.list_products(
            source_code="zoca_woocommerce",
            ads_account_code="zoca-ads",
            date_from=date(2026, 10, 1),
            date_to=date(2026, 10, 22),
            sort_by="ads_cost",
            sort_dir="desc",
            page=1,
            page_size=20,
        )
        t_exp = time.perf_counter() - t_exp0
        assert exp_page.ads_availability is not None
        assert exp_page.ads_availability.state == "matched_available"
        assert exp_page.items[0].ads_cost == Decimal("5.500000")
        assert t_exp < 1.5
        print(f"[UNIFIED EXPLORER 55K ADS BENCHMARK] list_products={t_exp * 1000:.1f}ms")
    finally:
        await db_manager.dispose()
