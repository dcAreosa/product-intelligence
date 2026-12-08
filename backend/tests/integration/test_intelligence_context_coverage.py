"""Integration tests for processed coverage metadata on /api/v1/intelligence/context."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import delete

from product_intelligence.domain.analytics import compute_ga4_fact_content_hash
from product_intelligence.domain.gsc import (
    ACTIVE_GSC_REPORT_DEFINITION,
    GSC_SEARCH_TYPE_WEB,
    compute_gsc_fact_content_hash,
)
from product_intelligence.domain.sync_planning import GSC_REPORTING_TIMEZONE
from product_intelligence.infrastructure.config import get_settings
from product_intelligence.infrastructure.db.models import (
    AdsAccountModel,
    AdsCampaignDailyFactModel,
    AdsImportRunModel,
    AdsProductDailyFactModel,
    AnalyticsImportRunModel,
    AnalyticsPropertyModel,
    CanonicalProductModel,
    Ga4ItemDailyFactModel,
    GscImportRunModel,
    GscPageDailyFactModel,
    GscPropertyModel,
    IngestionRunModel,
    SourceProductModel,
    SourceSystemModel,
)
from product_intelligence.infrastructure.db.session import DatabaseManager


@pytest.mark.asyncio
async def test_intelligence_context_reports_processed_coverage_and_fact_dates(
    client: AsyncClient,
) -> None:
    db = DatabaseManager(get_settings().database_url)
    try:
        t_earlier = datetime(2026, 12, 4, 4, 0, tzinfo=UTC)
        t_latest = datetime(2026, 12, 6, 4, 0, tzinfo=UTC)
        t_failed = datetime(2026, 12, 7, 4, 0, tzinfo=UTC)

        async with db.session_factory() as session, session.begin():
            await session.execute(delete(AdsProductDailyFactModel))
            await session.execute(delete(AdsCampaignDailyFactModel))
            await session.execute(delete(AdsImportRunModel))
            await session.execute(delete(AdsAccountModel))
            await session.execute(delete(Ga4ItemDailyFactModel))
            await session.execute(delete(AnalyticsImportRunModel))
            await session.execute(delete(AnalyticsPropertyModel))
            await session.execute(delete(GscPageDailyFactModel))
            await session.execute(delete(GscImportRunModel))
            await session.execute(delete(GscPropertyModel))
            await session.execute(delete(SourceProductModel))
            await session.execute(delete(CanonicalProductModel))
            await session.execute(delete(IngestionRunModel))
            await session.execute(delete(SourceSystemModel))

            store = SourceSystemModel(
                code="cov_store",
                name="Coverage Store",
                source_type="woocommerce",
            )
            other_store = SourceSystemModel(
                code="cov_catalog_only",
                name="Catalog Only Store",
                source_type="woocommerce",
            )
            session.add_all([store, other_store])
            await session.flush()

            # GSC: two non-adjacent succeeded runs (gap on Nov 11) + one later failed run
            gsc_prop = GscPropertyModel(
                property_code="cov-gsc",
                display_name="Coverage GSC",
                site_url="https://cov.example/",
                canonical_hosts=["cov.example"],
                snapshot_hosts=[],
                eligible_source_codes=["cov_store"],
                search_type=GSC_SEARCH_TYPE_WEB,
                source_kind="gsc_api",
            )
            gsc_empty = GscPropertyModel(
                property_code="cov-gsc-empty",
                display_name="Empty GSC",
                site_url="https://empty.example/",
                canonical_hosts=["empty.example"],
                snapshot_hosts=[],
                eligible_source_codes=["cov_store"],
                search_type=GSC_SEARCH_TYPE_WEB,
                source_kind="gsc_api",
            )
            session.add_all([gsc_prop, gsc_empty])
            await session.flush()

            gsc_run_1 = GscImportRunModel(
                gsc_property_id=gsc_prop.id,
                report_definition=ACTIVE_GSC_REPORT_DEFINITION,
                fixture_name="gsc:1",
                date_start=date(2026, 11, 1),
                date_end=date(2026, 11, 10),
                search_type=GSC_SEARCH_TYPE_WEB,
                data_state="final",
                status="succeeded",
                records_total=1,
                records_created=1,
                started_at=t_earlier,
                finished_at=t_earlier,
            )
            gsc_run_2 = GscImportRunModel(
                gsc_property_id=gsc_prop.id,
                report_definition=ACTIVE_GSC_REPORT_DEFINITION,
                fixture_name="gsc:2",
                date_start=date(2026, 11, 12),
                date_end=date(2026, 12, 3),
                search_type=GSC_SEARCH_TYPE_WEB,
                data_state="final",
                status="succeeded",
                records_total=1,
                records_created=1,
                started_at=t_latest,
                finished_at=t_latest,
            )
            gsc_run_failed = GscImportRunModel(
                gsc_property_id=gsc_prop.id,
                report_definition=ACTIVE_GSC_REPORT_DEFINITION,
                fixture_name="gsc:failed",
                date_start=date(2026, 12, 4),
                date_end=date(2026, 12, 6),
                search_type=GSC_SEARCH_TYPE_WEB,
                data_state="final",
                status="failed",
                records_total=0,
                records_created=0,
                started_at=t_failed,
                finished_at=t_failed,
            )
            session.add_all([gsc_run_1, gsc_run_2, gsc_run_failed])
            await session.flush()

            # Observed GSC fact stops on Dec 2 even though Dec 3 was covered by succeeded import
            session.add(
                GscPageDailyFactModel(
                    gsc_property_id=gsc_prop.id,
                    last_import_run_id=gsc_run_2.id,
                    report_definition=ACTIVE_GSC_REPORT_DEFINITION,
                    report_date=date(2026, 12, 2),
                    search_type=GSC_SEARCH_TYPE_WEB,
                    raw_page_url="https://cov.example/producto/a/",
                    normalized_path="/producto/a/",
                    clicks=10,
                    impressions=100,
                    reported_position=Decimal("4.5000"),
                    position_impressions_sum=Decimal("450.0000"),
                    content_hash=compute_gsc_fact_content_hash(
                        report_date=date(2026, 12, 2),
                        search_type=GSC_SEARCH_TYPE_WEB,
                        raw_page_url="https://cov.example/producto/a/",
                        clicks=10,
                        impressions=100,
                        reported_position=Decimal("4.5000"),
                    ),
                )
            )

            # --- GA4: adjacent succeeded runs merge cleanly; failed run ignored ---
            ga4_prop = AnalyticsPropertyModel(
                property_code="cov-ga4",
                display_name="Coverage GA4",
                time_zone="Europe/Madrid",
                currency_code="EUR",
                eligible_source_codes=["cov_store"],
                item_id_strategy="sku",
                source_kind="synthetic",
            )
            session.add(ga4_prop)
            await session.flush()

            ga4_run_1 = AnalyticsImportRunModel(
                property_id=ga4_prop.id,
                report_definition="daily_item_performance_v1",
                fixture_name="ga4:1",
                currency_code="EUR",
                date_start=date(2026, 11, 1),
                date_end=date(2026, 11, 20),
                status="succeeded",
                records_total=1,
                records_created=1,
                started_at=t_earlier,
                finished_at=t_earlier,
            )
            ga4_run_2 = AnalyticsImportRunModel(
                property_id=ga4_prop.id,
                report_definition="daily_item_performance_v1",
                fixture_name="ga4:2",
                currency_code="EUR",
                date_start=date(2026, 11, 21),
                date_end=date(2026, 12, 5),
                status="succeeded",
                records_total=1,
                records_created=1,
                started_at=t_latest,
                finished_at=t_latest,
            )
            ga4_run_failed = AnalyticsImportRunModel(
                property_id=ga4_prop.id,
                report_definition="daily_item_performance_v1",
                fixture_name="ga4:failed",
                currency_code="EUR",
                date_start=date(2026, 12, 6),
                date_end=date(2026, 12, 7),
                status="failed",
                records_total=0,
                records_created=0,
                started_at=t_failed,
                finished_at=t_failed,
            )
            session.add_all([ga4_run_1, ga4_run_2, ga4_run_failed])
            await session.flush()

            session.add(
                Ga4ItemDailyFactModel(
                    property_id=ga4_prop.id,
                    last_import_run_id=ga4_run_2.id,
                    report_definition="daily_item_performance_v1",
                    report_date=date(2026, 12, 4),
                    item_id="SKU-COV-1",
                    item_variant=None,
                    normalized_item_variant="",
                    currency_code="EUR",
                    items_viewed=25,
                    items_added_to_cart=3,
                    items_purchased=1,
                    item_revenue=Decimal("99.00"),
                    content_hash=compute_ga4_fact_content_hash(
                        report_date=date(2026, 12, 4),
                        item_id="SKU-COV-1",
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=25,
                        items_added_to_cart=3,
                        items_purchased=1,
                        item_revenue=Decimal("99.00"),
                    ),
                )
            )

            # Ads: campaign Nov 1..Dec 6, product Nov 1..Dec 4 -> intersection Nov 1..Dec 4
            ads_acc = AdsAccountModel(
                account_code="cov-ads",
                customer_id="1234567890",
                display_name="Coverage Ads",
                currency_code="EUR",
                time_zone="Europe/Madrid",
                eligible_source_codes=["cov_store"],
                source_kind="synthetic",
            )
            session.add(ads_acc)
            await session.flush()

            ads_run_c = AdsImportRunModel(
                account_id=ads_acc.id,
                report_type="campaign",
                report_definition="daily_campaign_performance_v1",
                date_start=date(2026, 11, 1),
                date_end=date(2026, 12, 6),
                currency_code="EUR",
                status="succeeded",
                records_total=1,
                started_at=t_latest,
                finished_at=t_latest,
            )
            ads_run_p = AdsImportRunModel(
                account_id=ads_acc.id,
                report_type="product",
                report_definition="daily_shopping_performance_v1",
                date_start=date(2026, 11, 1),
                date_end=date(2026, 12, 4),
                currency_code="EUR",
                status="succeeded",
                records_total=0,
                started_at=t_earlier,
                finished_at=t_earlier,
            )
            ads_run_p_failed = AdsImportRunModel(
                account_id=ads_acc.id,
                report_type="product",
                report_definition="daily_shopping_performance_v1",
                date_start=date(2026, 12, 5),
                date_end=date(2026, 12, 6),
                currency_code="EUR",
                status="failed",
                records_total=0,
                started_at=t_failed,
                finished_at=t_failed,
            )
            session.add_all([ads_run_c, ads_run_p, ads_run_p_failed])
            await session.flush()

            session.add(
                AdsCampaignDailyFactModel(
                    account_id=ads_acc.id,
                    last_import_run_id=ads_run_c.id,
                    report_definition="daily_campaign_performance_v1",
                    report_date=date(2026, 12, 5),
                    campaign_id="camp-1",
                    campaign_name="Shopping ES",
                    campaign_status="ENABLED",
                    advertising_channel_type="SHOPPING",
                    currency_code="EUR",
                    impressions=500,
                    clicks=20,
                    cost_micros=10_000_000,
                    conversions=Decimal("1.000000"),
                    conversions_value=Decimal("99.000000"),
                    content_hash="ads-cov-hash-1",
                )
            )

        resp = await client.get(
            "/api/v1/intelligence/context",
            params={"source_code": "cov_store"},
        )
        assert resp.status_code == 200
        payload = resp.json()

        gsc_by_code = {p["property_code"]: p for p in payload["gsc_properties"]}
        cov_gsc = gsc_by_code["cov-gsc"]
        assert cov_gsc["reporting_timezone"] == GSC_REPORTING_TIMEZONE
        assert cov_gsc["coverage_start_date"] == "2026-11-01"
        assert cov_gsc["coverage_end_date"] == "2026-12-03"
        assert cov_gsc["coverage_intervals"] == [
            {"start": "2026-11-01", "end": "2026-11-10"},
            {"start": "2026-11-12", "end": "2026-12-03"},
        ]
        assert cov_gsc["max_observed_fact_date"] == "2026-12-02"
        assert cov_gsc["last_succeeded_import_at"] is not None
        assert cov_gsc["last_succeeded_import_at"].startswith("2026-12-06T04:00:00")

        empty_gsc = gsc_by_code["cov-gsc-empty"]
        assert empty_gsc["reporting_timezone"] == GSC_REPORTING_TIMEZONE
        assert empty_gsc["coverage_start_date"] is None
        assert empty_gsc["coverage_end_date"] is None
        assert empty_gsc["coverage_intervals"] == []
        assert empty_gsc["max_observed_fact_date"] is None
        assert empty_gsc["last_succeeded_import_at"] is None

        ga4_by_code = {p["property_code"]: p for p in payload["ga4_properties"]}
        cov_ga4 = ga4_by_code["cov-ga4"]
        assert cov_ga4["reporting_timezone"] == "Europe/Madrid"
        assert cov_ga4["coverage_start_date"] == "2026-11-01"
        assert cov_ga4["coverage_end_date"] == "2026-12-05"
        assert cov_ga4["coverage_intervals"] == [
            {"start": "2026-11-01", "end": "2026-12-05"},
        ]
        assert cov_ga4["max_observed_fact_date"] == "2026-12-04"
        assert cov_ga4["last_succeeded_import_at"].startswith("2026-12-06T04:00:00")

        ads_by_code = {p["property_code"]: p for p in payload["ads_accounts"]}
        cov_ads = ads_by_code["cov-ads"]
        assert cov_ads["reporting_timezone"] == "Europe/Madrid"
        assert cov_ads["coverage_start_date"] == "2026-11-01"
        assert cov_ads["coverage_end_date"] == "2026-12-04"
        assert cov_ads["coverage_intervals"] == [
            {"start": "2026-11-01", "end": "2026-12-04"},
        ]
        assert cov_ads["max_observed_fact_date"] == "2026-12-05"
        assert cov_ads["last_succeeded_import_at"].startswith("2026-12-06T04:00:00")

        # Catalog-only store remains isolated with no telemetry properties
        cat_resp = await client.get(
            "/api/v1/intelligence/context",
            params={"source_code": "cov_catalog_only"},
        )
        assert cat_resp.status_code == 200
        cat_payload = cat_resp.json()
        assert cat_payload["gsc_properties"] == []
        assert cat_payload["ga4_properties"] == []
        assert cat_payload["ads_accounts"] == []
    finally:
        await db.dispose()
