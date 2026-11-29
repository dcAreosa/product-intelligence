"""HTTP & PostgreSQL integration tests for PrincipalContext scope enforcement."""

from __future__ import annotations

import json
import os
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from product_intelligence.domain.ads import (
    ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
    AdsAccountConfig,
    AdsProductReportRow,
    compute_ads_product_content_hash,
    normalize_ads_feed_label,
    normalize_ads_product_language,
    normalize_ads_sku,
)
from product_intelligence.domain.analytics import (
    ACTIVE_GA4_REPORT_DEFINITION,
    AnalyticsPropertyConfig,
    compute_ga4_fact_content_hash,
)
from product_intelligence.domain.gsc import (
    ACTIVE_GSC_REPORT_DEFINITION,
    GSC_SEARCH_TYPE_WEB,
    GscPropertyConfig,
    compute_gsc_fact_content_hash,
)
from product_intelligence.infrastructure.config import get_settings
from product_intelligence.infrastructure.db.ads_repository import SqlAlchemyAdsIngestionRepository
from product_intelligence.infrastructure.db.analytics_repository import (
    SqlAlchemyAnalyticsIngestionRepository,
)
from product_intelligence.infrastructure.db.gsc_repository import SqlAlchemyGscIngestionRepository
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
    LocalizationSyncRunModel,
    MatchCandidateModel,
    SourceCategoryModel,
    SourceProductCategoryModel,
    SourceProductModel,
    SourceProductUrlAliasModel,
    SourceSystemModel,
)
from product_intelligence.infrastructure.db.session import DatabaseManager
from product_intelligence.main import create_app


async def _seed_scoped_auth_fixture(db: DatabaseManager) -> dict[str, int]:
    now = datetime(2026, 11, 10, 12, 0, tzinfo=UTC)
    async with db.session_factory() as session, session.begin():
        for model in (
            AdsProductDailyFactModel,
            AdsCampaignDailyFactModel,
            AdsImportRunModel,
            AdsAccountModel,
            Ga4ItemDailyFactModel,
            AnalyticsImportRunModel,
            AnalyticsPropertyModel,
            GscPageDailyFactModel,
            GscImportRunModel,
            GscPropertyModel,
            MatchCandidateModel,
            LocalizationSyncRunModel,
            SourceProductUrlAliasModel,
            SourceProductCategoryModel,
            SourceCategoryModel,
            SourceProductModel,
            CanonicalProductModel,
            IngestionRunModel,
            SourceSystemModel,
        ):
            await session.execute(delete(model))

        zoca = SourceSystemModel(
            code="zoca_woocommerce", name="Zoca WooCommerce", source_type="woocommerce_rest"
        )
        demo = SourceSystemModel(
            code="woocommerce_demo_eu", name="Demo Store EU", source_type="woocommerce"
        )
        session.add_all([zoca, demo])
        await session.flush()

        c1 = CanonicalProductModel(canonical_slug="shared-camera", title="Shared Camera")
        c2 = CanonicalProductModel(canonical_slug="zoca-tripod", title="Zoca Tripod")
        session.add_all([c1, c2])
        await session.flush()

        sp_z1 = SourceProductModel(
            source_system_id=zoca.id,
            canonical_product_id=c1.id,
            external_id="1001",
            sku="CAM-001",
            title="Shared Camera",
            status="publish",
            product_type="simple",
            price_amount=Decimal("299.00"),
            currency="EUR",
            stock_status="instock",
            permalink="https://zoca.es/producto/cam-001/",
            language_code="es",
            is_active=True,
            content_hash="h-sp-z1",
            raw_payload={},
            last_seen_at=now,
        )
        sp_z2 = SourceProductModel(
            source_system_id=zoca.id,
            canonical_product_id=c2.id,
            external_id="1002",
            sku="TRI-002",
            title="Zoca Tripod",
            status="publish",
            product_type="simple",
            price_amount=Decimal("79.00"),
            currency="EUR",
            stock_status="instock",
            permalink="https://zoca.es/producto/tri-002/",
            language_code="es",
            is_active=True,
            content_hash="h-sp-z2",
            raw_payload={},
            last_seen_at=now,
        )
        sp_d1 = SourceProductModel(
            source_system_id=demo.id,
            canonical_product_id=c1.id,
            external_id="2001",
            sku="DEMO-CAM-001",
            title="Demo Camera",
            status="publish",
            product_type="simple",
            price_amount=Decimal("319.00"),
            currency="EUR",
            stock_status="instock",
            permalink="https://demo.eu/product/cam-001/",
            language_code="en",
            is_active=True,
            content_hash="h-sp-d1",
            raw_payload={},
            last_seen_at=now,
        )
        session.add_all([sp_z1, sp_z2, sp_d1])

    gsc_repo = SqlAlchemyGscIngestionRepository(db.session_factory)
    await gsc_repo.upsert_property(
        GscPropertyConfig(
            property_code="zoca-gsc",
            display_name="Zoca GSC",
            site_url="https://zoca.es/",
            canonical_hosts=("zoca.es",),
            snapshot_hosts=("zoca.es",),
            eligible_source_codes=("zoca_woocommerce",),
            search_type=GSC_SEARCH_TYPE_WEB,
            source_kind="gsc_api",
        )
    )

    ga4_repo = SqlAlchemyAnalyticsIngestionRepository(db.session_factory)
    await ga4_repo.upsert_property(
        AnalyticsPropertyConfig(
            property_code="zoca-ga4",
            display_name="Zoca GA4",
            time_zone="Europe/Madrid",
            currency_code="EUR",
            eligible_source_codes=("zoca_woocommerce",),
            item_id_strategy="sku_then_external_id",
            source_kind="ga4_data_api",
            ga4_property_id="100000010",
            lifecycle_status="active",
            is_preferred=True,
        )
    )
    await ga4_repo.upsert_property(
        AnalyticsPropertyConfig(
            property_code="zoca-es",
            display_name="Zoca Legacy GA4",
            time_zone="Europe/Madrid",
            currency_code="EUR",
            eligible_source_codes=("zoca_woocommerce",),
            item_id_strategy="sku_then_external_id",
            source_kind="ga4_data_api",
            ga4_property_id="100000020",
            lifecycle_status="legacy",
            is_preferred=False,
        )
    )

    ads_repo = SqlAlchemyAdsIngestionRepository(db.session_factory)
    await ads_repo.upsert_account(
        AdsAccountConfig(
            account_code="zoca-ads",
            customer_id="1234567890",
            display_name="Zoca Ads",
            currency_code="EUR",
            time_zone="Europe/Madrid",
            eligible_source_codes=("zoca_woocommerce",),
            merchant_ids=("100000001",),
            is_preferred=True,
        )
    )

    async with db.session_factory() as session, session.begin():
        p_gsc = await session.scalar(
            select(GscPropertyModel).where(GscPropertyModel.property_code == "zoca-gsc")
        )
        p_pref = await session.scalar(
            select(AnalyticsPropertyModel).where(AnalyticsPropertyModel.property_code == "zoca-ga4")
        )
        p_leg = await session.scalar(
            select(AnalyticsPropertyModel).where(AnalyticsPropertyModel.property_code == "zoca-es")
        )
        ads_acct = await session.scalar(
            select(AdsAccountModel).where(AdsAccountModel.account_code == "zoca-ads")
        )
        assert p_gsc is not None and p_pref is not None and p_leg is not None
        assert ads_acct is not None

        r_gsc = GscImportRunModel(
            gsc_property_id=p_gsc.id,
            report_definition=ACTIVE_GSC_REPORT_DEFINITION,
            fixture_name="auth-test-gsc",
            date_start=date(2026, 11, 9),
            date_end=date(2026, 11, 10),
            search_type=GSC_SEARCH_TYPE_WEB,
            data_state="final",
            status="succeeded",
            records_total=1,
            records_created=1,
            started_at=now,
            finished_at=now,
        )

        r_pref = AnalyticsImportRunModel(
            property_id=p_pref.id,
            report_definition=ACTIVE_GA4_REPORT_DEFINITION,
            fixture_name="auth-test-pref",
            currency_code="EUR",
            date_start=date(2026, 11, 9),
            date_end=date(2026, 11, 10),
            status="succeeded",
            records_total=1,
            started_at=now,
            finished_at=now,
        )
        r_leg = AnalyticsImportRunModel(
            property_id=p_leg.id,
            report_definition=ACTIVE_GA4_REPORT_DEFINITION,
            fixture_name="auth-test-legacy",
            currency_code="EUR",
            date_start=date(2026, 11, 9),
            date_end=date(2026, 11, 10),
            status="succeeded",
            records_total=1,
            started_at=now,
            finished_at=now,
        )
        r_ads = AdsImportRunModel(
            account_id=ads_acct.id,
            report_type="product",
            report_definition=ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
            date_start=date(2026, 11, 9),
            date_end=date(2026, 11, 10),
            currency_code="EUR",
            status="succeeded",
            records_total=1,
            started_at=now,
            finished_at=now,
        )
        session.add_all([r_gsc, r_pref, r_leg, r_ads])
        await session.flush()

        session.add(
            GscPageDailyFactModel(
                gsc_property_id=p_gsc.id,
                last_import_run_id=r_gsc.id,
                report_definition=ACTIVE_GSC_REPORT_DEFINITION,
                report_date=date(2026, 11, 9),
                search_type=GSC_SEARCH_TYPE_WEB,
                raw_page_url="https://zoca.es/producto/cam-001/",
                normalized_path="/producto/cam-001/",
                clicks=12,
                impressions=200,
                reported_position=Decimal("4.5000"),
                position_impressions_sum=Decimal("900.0000"),
                content_hash=compute_gsc_fact_content_hash(
                    report_date=date(2026, 11, 9),
                    search_type=GSC_SEARCH_TYPE_WEB,
                    raw_page_url="https://zoca.es/producto/cam-001/",
                    clicks=12,
                    impressions=200,
                    reported_position=Decimal("4.5000"),
                ),
            )
        )

        session.add_all(
            [
                Ga4ItemDailyFactModel(
                    property_id=p_pref.id,
                    last_import_run_id=r_pref.id,
                    report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                    report_date=date(2026, 11, 9),
                    item_id="CAM-001",
                    item_variant=None,
                    normalized_item_variant="",
                    currency_code="EUR",
                    items_viewed=40,
                    items_added_to_cart=3,
                    items_purchased=1,
                    item_revenue=Decimal("299.00"),
                    content_hash=compute_ga4_fact_content_hash(
                        report_date=date(2026, 11, 9),
                        item_id="CAM-001",
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=40,
                        items_added_to_cart=3,
                        items_purchased=1,
                        item_revenue=Decimal("299.00"),
                    ),
                ),
                Ga4ItemDailyFactModel(
                    property_id=p_leg.id,
                    last_import_run_id=r_leg.id,
                    report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                    report_date=date(2026, 11, 9),
                    item_id="CAM-001",
                    item_variant=None,
                    normalized_item_variant="",
                    currency_code="EUR",
                    items_viewed=10,
                    items_added_to_cart=0,
                    items_purchased=0,
                    item_revenue=Decimal("0.00"),
                    content_hash=compute_ga4_fact_content_hash(
                        report_date=date(2026, 11, 9),
                        item_id="CAM-001",
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=10,
                        items_added_to_cart=0,
                        items_purchased=0,
                        item_revenue=Decimal("0.00"),
                    ),
                ),
            ]
        )

        ads_row = AdsProductReportRow(
            report_date=date(2026, 11, 9),
            campaign_id="c1",
            campaign_name="Shopping",
            advertising_channel_type="PERFORMANCE_MAX",
            merchant_id="100000001",
            raw_product_item_id="CAM-001",
            raw_product_language="languageConstants/1003",
            raw_feed_label="ES",
            impressions=150,
            clicks=10,
            cost_micros=2_500_000,
            conversions=Decimal("1.000000"),
            conversions_value=Decimal("299.000000"),
        )
        _, norm_lang = normalize_ads_product_language(ads_row.raw_product_language)
        _, norm_lbl = normalize_ads_feed_label(ads_row.raw_feed_label)
        norm_item = (ads_row.raw_product_item_id or "").strip()
        session.add(
            AdsProductDailyFactModel(
                account_id=ads_acct.id,
                last_import_run_id=r_ads.id,
                report_definition=ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
                report_date=ads_row.report_date,
                campaign_id=ads_row.campaign_id,
                campaign_name=ads_row.campaign_name,
                advertising_channel_type=ads_row.advertising_channel_type,
                merchant_id=ads_row.merchant_id,
                product_item_id=norm_item,
                raw_product_item_id=ads_row.raw_product_item_id,
                normalized_sku=normalize_ads_sku(ads_row.raw_product_item_id),
                product_language=norm_lang,
                raw_product_language=ads_row.raw_product_language,
                product_feed_label=norm_lbl,
                raw_feed_label=ads_row.raw_feed_label,
                currency_code="EUR",
                impressions=ads_row.impressions,
                clicks=ads_row.clicks,
                cost_micros=ads_row.cost_micros,
                conversions=ads_row.conversions,
                conversions_value=ads_row.conversions_value,
                content_hash=compute_ads_product_content_hash(
                    report_date=ads_row.report_date,
                    campaign_id=ads_row.campaign_id,
                    campaign_name=ads_row.campaign_name,
                    advertising_channel_type=ads_row.advertising_channel_type,
                    merchant_id=ads_row.merchant_id,
                    product_item_id=norm_item,
                    product_language=norm_lang,
                    product_feed_label=norm_lbl,
                    currency_code="EUR",
                    impressions=ads_row.impressions,
                    clicks=ads_row.clicks,
                    cost_micros=ads_row.cost_micros,
                    conversions=ads_row.conversions,
                    conversions_value=ads_row.conversions_value,
                ),
            )
        )

    return {"c1": c1.id, "c2": c2.id}


@pytest.mark.asyncio
async def test_token_mode_enforces_store_property_account_scopes_and_rejects_spoofed_headers() -> (
    None
):
    db = DatabaseManager(get_settings().database_url)
    try:
        ids = await _seed_scoped_auth_fixture(db)
    finally:
        await db.dispose()

    token_specs = json.dumps(
        [
            {
                "token": "zoca-scoped-token",
                "principal_id": "analyst-zoca",
                "role": "scoped_analyst",
                "allowed_source_codes": ["zoca_woocommerce"],
                "allowed_gsc_properties": ["zoca-gsc"],
                "allowed_ga4_properties": ["zoca-ga4"],
                "allowed_ads_accounts": [],
                "allow_all_scopes": False,
            },
            {
                "token": "demo-scoped-token",
                "principal_id": "analyst-demo",
                "role": "scoped_analyst",
                "allowed_source_codes": ["woocommerce_demo_eu"],
                "allowed_gsc_properties": [],
                "allowed_ga4_properties": ["zoca-es"],
                "allowed_ads_accounts": [],
                "allow_all_scopes": False,
            },
        ]
    )

    prev_auth_mode = os.environ.get("AUTH_MODE")
    prev_tokens = os.environ.get("API_AUTH_TOKENS_JSON")
    os.environ["AUTH_MODE"] = "token"
    os.environ["API_AUTH_TOKENS_JSON"] = token_specs
    get_settings.cache_clear()
    try:
        app = create_app()
        async with app.router.lifespan_context(app):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
                spoof_headers = {
                    "X-Principal-Id": "admin",
                    "X-Allowed-Sources": "zoca_woocommerce,woocommerce_demo_eu",
                    "X-Allowed-Ga4-Properties": "zoca-ga4,zoca-es",
                    "X-Allow-All-Scopes": "true",
                }
                unauth = await ac.get("/api/v1/intelligence/context", headers=spoof_headers)
                assert unauth.status_code == 401
                assert unauth.headers.get("www-authenticate") == "Bearer"

                wrong = await ac.get(
                    "/api/v1/intelligence/context",
                    headers={"Authorization": "Bearer wrong-token", **spoof_headers},
                )
                assert wrong.status_code == 401

                zoca_headers = {
                    "Authorization": "Bearer zoca-scoped-token",
                    "X-Allowed-Sources": "woocommerce_demo_eu",
                    "X-Allowed-Ga4-Properties": "zoca-es",
                    "X-Allowed-Ads-Accounts": "zoca-ads",
                    "X-Allow-All-Scopes": "true",
                }

                ctx_resp = await ac.get("/api/v1/intelligence/context", headers=zoca_headers)
                assert ctx_resp.status_code == 200
                ctx_data = ctx_resp.json()
                assert [s["code"] for s in ctx_data["sources"]] == ["zoca_woocommerce"]
                assert [p["property_code"] for p in ctx_data["gsc_properties"]] == ["zoca-gsc"]
                assert [p["property_code"] for p in ctx_data["ga4_properties"]] == ["zoca-ga4"]
                assert ctx_data["ads_accounts"] == []

                cat_resp = await ac.get("/api/v1/products", headers=zoca_headers)
                assert cat_resp.status_code == 200
                cat_data = cat_resp.json()
                assert [s["code"] for s in cat_data["sources"]] == ["zoca_woocommerce"]
                assert all(item["source_code"] == "zoca_woocommerce" for item in cat_data["items"])

                cat_denied = await ac.get(
                    "/api/v1/products",
                    params={"source_code": "woocommerce_demo_eu"},
                    headers=zoca_headers,
                )
                assert cat_denied.status_code == 403

                # Omitting ads_account_code when zoca-ads exists without authorization -> 403
                auto_ads_denied = await ac.get(
                    "/api/v1/intelligence/products",
                    params={
                        "source_code": "zoca_woocommerce",
                        "gsc_property_code": "zoca-gsc",
                        "ga4_property_code": "zoca-ga4",
                        "date_from": "2026-11-09",
                        "date_to": "2026-11-10",
                    },
                    headers=zoca_headers,
                )
                assert auto_ads_denied.status_code == 403

                ok_gsc = await ac.get(
                    "/api/v1/gsc/summary",
                    params={
                        "property_code": "zoca-gsc",
                        "date_from": "2026-11-09",
                        "date_to": "2026-11-10",
                    },
                    headers=zoca_headers,
                )
                assert ok_gsc.status_code == 200

                ok_ga4 = await ac.get(
                    "/api/v1/analytics/summary",
                    params={
                        "property_code": "zoca-ga4",
                        "date_from": "2026-11-09",
                        "date_to": "2026-11-10",
                    },
                    headers=zoca_headers,
                )
                assert ok_ga4.status_code == 200

                denied_store = await ac.get(
                    "/api/v1/intelligence/products",
                    params={
                        "source_code": "woocommerce_demo_eu",
                        "date_from": "2026-11-09",
                        "date_to": "2026-11-10",
                    },
                    headers=zoca_headers,
                )
                assert denied_store.status_code == 403

                denied_detail = await ac.get(
                    f"/api/v1/intelligence/products/{ids['c1']}",
                    params={"source_code": "woocommerce_demo_eu"},
                    headers=zoca_headers,
                )
                assert denied_detail.status_code == 403

                denied_ga4 = await ac.get(
                    "/api/v1/analytics/summary",
                    params={
                        "property_code": "zoca-es",
                        "date_from": "2026-11-09",
                        "date_to": "2026-11-10",
                    },
                    headers=zoca_headers,
                )
                assert denied_ga4.status_code == 403

                denied_ads_cmp = await ac.post(
                    "/api/v1/intelligence/comparisons/products",
                    json={
                        "source_code": "zoca_woocommerce",
                        "ads_account_code": "zoca-ads",
                        "targets": [
                            {"canonical_product_id": ids["c1"]},
                            {"canonical_product_id": ids["c2"]},
                        ],
                        "date_from": "2026-11-09",
                        "date_to": "2026-11-10",
                    },
                    headers=zoca_headers,
                )
                assert denied_ads_cmp.status_code == 403

                detail_resp = await ac.get(
                    f"/api/v1/intelligence/products/{ids['c1']}",
                    params={"source_code": "zoca_woocommerce"},
                    headers=zoca_headers,
                )
                assert detail_resp.status_code == 200
                members = detail_resp.json()["confirmed_members"]
                assert [m["source_code"] for m in members] == ["zoca_woocommerce"]

                demo_headers = {"Authorization": "Bearer demo-scoped-token"}
                demo_ctx = (
                    await ac.get("/api/v1/intelligence/context", headers=demo_headers)
                ).json()
                assert [s["code"] for s in demo_ctx["sources"]] == ["woocommerce_demo_eu"]
                assert demo_ctx["ga4_properties"] == []
                demo_ga4_props = (
                    await ac.get("/api/v1/analytics/properties", headers=demo_headers)
                ).json()
                assert [p["property_code"] for p in demo_ga4_props] == ["zoca-es"]
                assert (
                    await ac.get(
                        "/api/v1/analytics/summary",
                        params={
                            "property_code": "zoca-es",
                            "date_from": "2026-11-09",
                            "date_to": "2026-11-10",
                        },
                        headers=demo_headers,
                    )
                ).status_code == 200
                assert (
                    await ac.get(
                        "/api/v1/analytics/summary",
                        params={
                            "property_code": "zoca-ga4",
                            "date_from": "2026-11-09",
                            "date_to": "2026-11-10",
                        },
                        headers=demo_headers,
                    )
                ).status_code == 403
                assert (
                    await ac.get(
                        "/api/v1/gsc/summary",
                        params={
                            "property_code": "zoca-gsc",
                            "date_from": "2026-11-09",
                            "date_to": "2026-11-10",
                        },
                        headers=demo_headers,
                    )
                ).status_code == 403
                assert (
                    await ac.get(
                        "/api/v1/ads/summary",
                        params={
                            "account_code": "zoca-ads",
                            "date_from": "2026-11-09",
                            "date_to": "2026-11-10",
                        },
                        headers=demo_headers,
                    )
                ).status_code == 403
    finally:
        if prev_auth_mode is None:
            os.environ.pop("AUTH_MODE", None)
        else:
            os.environ["AUTH_MODE"] = prev_auth_mode
        if prev_tokens is None:
            os.environ.pop("API_AUTH_TOKENS_JSON", None)
        else:
            os.environ["API_AUTH_TOKENS_JSON"] = prev_tokens
        get_settings.cache_clear()
