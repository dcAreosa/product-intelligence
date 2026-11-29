"""Verify representative HTTP API responses conform to exported OpenAPI schemas."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, cast

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from product_intelligence.domain.ads import (
    ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
    ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
    AdsAccountConfig,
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
from product_intelligence.domain.products import extract_categories_from_payload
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
    SourceProductIdentifierHistoryModel,
    SourceProductModel,
    SourceProductUrlAliasModel,
    SourceSystemModel,
)
from product_intelligence.infrastructure.db.product_repository import (
    sync_product_categories_for_records,
)
from product_intelligence.infrastructure.db.session import DatabaseManager
from product_intelligence.main import create_app
from product_intelligence.openapi_export import DEFAULT_OPENAPI_OUTPUT


def _assert_matches_openapi_schema(
    value: object,
    schema: dict[str, Any],
    schemas: dict[str, dict[str, Any]],
    *,
    path: str = "$",
) -> None:
    if "$ref" in schema:
        ref_name = str(schema["$ref"]).rsplit("/", 1)[-1]
        _assert_matches_openapi_schema(value, schemas[ref_name], schemas, path=path)
        return

    if "anyOf" in schema:
        for branch in cast(list[dict[str, Any]], schema["anyOf"]):
            try:
                _assert_matches_openapi_schema(value, branch, schemas, path=path)
                return
            except AssertionError:
                continue
        raise AssertionError(f"{path}: value {value!r} matched no branch of {schema['anyOf']}")

    schema_type = schema.get("type")
    if schema_type == "null":
        assert value is None, f"{path}: expected null, got {value!r}"
        return
    if schema_type == "boolean":
        assert isinstance(value, bool), f"{path}: expected bool, got {value!r}"
    elif schema_type == "integer":
        assert isinstance(value, int) and not isinstance(value, bool), f"{path}: {value!r}"
    elif schema_type == "number":
        assert isinstance(value, (int, float)) and not isinstance(value, bool), f"{path}: {value!r}"
    elif schema_type == "string":
        assert isinstance(value, str), f"{path}: expected str, got {value!r}"
    elif schema_type == "array":
        assert isinstance(value, list), f"{path}: expected list, got {value!r}"
        elem_list = cast(list[object], value)
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            typed_item_schema = cast(dict[str, Any], item_schema)
            for idx, elem in enumerate(elem_list[:5]):
                _assert_matches_openapi_schema(
                    elem, typed_item_schema, schemas, path=f"{path}[{idx}]"
                )
    elif schema_type == "object":
        assert isinstance(value, dict), f"{path}: expected dict, got {value!r}"
        obj = cast(dict[str, object], value)
        required = cast(list[str], schema.get("required", []))
        for req_key in required:
            assert req_key in obj, f"{path}: missing required key {req_key!r}"
        props = cast(dict[str, dict[str, Any]], schema.get("properties", {}))
        for k, prop_schema in props.items():
            if k in obj:
                _assert_matches_openapi_schema(obj[k], prop_schema, schemas, path=f"{path}.{k}")


async def _seed_openapi_fixture(db: DatabaseManager) -> tuple[int, int]:
    now = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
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
            SourceProductIdentifierHistoryModel,
            SourceProductCategoryModel,
            SourceCategoryModel,
            SourceProductModel,
            CanonicalProductModel,
            IngestionRunModel,
            SourceSystemModel,
        ):
            await session.execute(delete(model))

        zoca = SourceSystemModel(
            code="zoca_woocommerce",
            name="Zoca WooCommerce",
            source_type="woocommerce_rest",
            canonical_hosts=["zoca.es", "www.zoca.es"],
            local_hosts=["zoca-local.ddev.site"],
        )
        session.add(zoca)
        await session.flush()

        ing = IngestionRunModel(
            source_system_id=zoca.id,
            fixture_name="zoca.json",
            status="succeeded",
            records_total=2,
            started_at=now,
            finished_at=now,
        )
        session.add(ing)
        await session.flush()

        c1 = CanonicalProductModel(canonical_slug="fuji00302", title="Fujitsu Q739 Tablet")
        c2 = CanonicalProductModel(canonical_slug="peer-tab", title="Peer Tablet")
        session.add_all([c1, c2])
        await session.flush()

        raw1: dict[str, object] = {
            "categories": [{"id": 3110, "name": "Tablets", "slug": "tablets-es"}]
        }
        raw2: dict[str, object] = {
            "categories": [{"id": 3110, "name": "Tablets", "slug": "tablets-es"}]
        }
        sp1 = SourceProductModel(
            source_system_id=zoca.id,
            canonical_product_id=c1.id,
            last_imported_run_id=ing.id,
            external_id="4824",
            sku="FUJI00302",
            title="Fujitsu Q739 Tablet",
            category_name="Tablets",
            status="publish",
            product_type="simple",
            price_amount=Decimal("233.00"),
            currency="EUR",
            stock_status="instock",
            permalink="https://zoca.es/producto/fuji00302/",
            language_code="es",
            is_active=True,
            content_hash="h-1",
            raw_payload=raw1,
            last_seen_at=now,
        )
        sp2 = SourceProductModel(
            source_system_id=zoca.id,
            canonical_product_id=c2.id,
            last_imported_run_id=ing.id,
            external_id="4825",
            sku="PEER001",
            title="Peer Tablet",
            category_name="Tablets",
            status="publish",
            product_type="simple",
            price_amount=Decimal("199.00"),
            currency="EUR",
            stock_status="instock",
            permalink="https://zoca.es/producto/peer-tab/",
            language_code="es",
            is_active=True,
            content_hash="h-2",
            raw_payload=raw2,
            last_seen_at=now,
        )
        session.add_all([sp1, sp2])
        await session.flush()

        await sync_product_categories_for_records(
            session=session,
            source_system_id=zoca.id,
            records=[
                (
                    sp1.id,
                    extract_categories_from_payload(category_name="Tablets", raw_payload=raw1),
                ),
                (
                    sp2.id,
                    extract_categories_from_payload(category_name="Tablets", raw_payload=raw2),
                ),
            ],
        )

    await SqlAlchemyGscIngestionRepository(db.session_factory).upsert_property(
        GscPropertyConfig(
            property_code="zoca-gsc",
            display_name="Zoca Search Console",
            site_url="sc-domain:zoca.es",
            eligible_source_codes=("zoca_woocommerce",),
            canonical_hosts=("zoca.es", "www.zoca.es"),
            snapshot_hosts=("zoca-local.ddev.site",),
            search_type=GSC_SEARCH_TYPE_WEB,
            source_kind="gsc_api",
        )
    )
    await SqlAlchemyAnalyticsIngestionRepository(db.session_factory).upsert_property(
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
    await SqlAlchemyAdsIngestionRepository(db.session_factory).upsert_account(
        AdsAccountConfig(
            account_code="zoca-ads",
            customer_id="1234567890",
            display_name="Zoca Google Ads",
            currency_code="EUR",
            time_zone="Europe/Madrid",
            eligible_source_codes=("zoca_woocommerce",),
            merchant_ids=("100000001",),
            is_preferred=True,
        )
    )

    async with db.session_factory() as session, session.begin():
        from sqlalchemy import select

        gsc_prop = (await session.scalars(select(GscPropertyModel))).one()
        ga4_prop = (await session.scalars(select(AnalyticsPropertyModel))).one()
        ads_acc = (await session.scalars(select(AdsAccountModel))).one()

        gsc_run = GscImportRunModel(
            gsc_property_id=gsc_prop.id,
            report_definition=ACTIVE_GSC_REPORT_DEFINITION,
            fixture_name="openapi:gsc",
            search_type=GSC_SEARCH_TYPE_WEB,
            data_state="final",
            date_start=date(2026, 10, 19),
            date_end=date(2026, 11, 15),
            quality_metadata={"pagination_complete": True},
            status="succeeded",
            records_total=1,
            started_at=now,
            finished_at=now,
        )
        ga4_run = AnalyticsImportRunModel(
            property_id=ga4_prop.id,
            report_definition=ACTIVE_GA4_REPORT_DEFINITION,
            fixture_name="openapi:ga4",
            currency_code="EUR",
            date_start=date(2026, 10, 19),
            date_end=date(2026, 11, 22),
            status="succeeded",
            records_total=1,
            started_at=now,
            finished_at=now,
        )
        ads_camp_run = AdsImportRunModel(
            account_id=ads_acc.id,
            report_type="campaign",
            report_definition=ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
            currency_code="EUR",
            date_start=date(2026, 10, 19),
            date_end=date(2026, 11, 22),
            status="succeeded",
            records_total=1,
            started_at=now,
            finished_at=now,
        )
        ads_prod_run = AdsImportRunModel(
            account_id=ads_acc.id,
            report_type="product",
            report_definition=ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
            currency_code="EUR",
            date_start=date(2026, 10, 19),
            date_end=date(2026, 11, 22),
            status="succeeded",
            records_total=1,
            started_at=now,
            finished_at=now,
        )
        session.add_all([gsc_run, ga4_run, ads_camp_run, ads_prod_run])
        await session.flush()

        session.add(
            GscPageDailyFactModel(
                gsc_property_id=gsc_prop.id,
                last_import_run_id=gsc_run.id,
                report_definition=ACTIVE_GSC_REPORT_DEFINITION,
                search_type=GSC_SEARCH_TYPE_WEB,
                report_date=date(2026, 10, 19),
                raw_page_url="https://zoca.es/producto/fuji00302/",
                normalized_path="/producto/fuji00302/",
                clicks=10,
                impressions=100,
                reported_position=Decimal("5.0"),
                position_impressions_sum=Decimal("500.0"),
                content_hash=compute_gsc_fact_content_hash(
                    report_date=date(2026, 10, 19),
                    search_type=GSC_SEARCH_TYPE_WEB,
                    raw_page_url="https://zoca.es/producto/fuji00302/",
                    clicks=10,
                    impressions=100,
                    reported_position=Decimal("5.0"),
                ),
            )
        )
        session.add(
            Ga4ItemDailyFactModel(
                property_id=ga4_prop.id,
                last_import_run_id=ga4_run.id,
                report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                report_date=date(2026, 10, 19),
                item_id="FUJI00302",
                item_variant=None,
                normalized_item_variant="",
                currency_code="EUR",
                items_viewed=50,
                items_added_to_cart=5,
                items_purchased=1,
                item_revenue=Decimal("233.00"),
                content_hash=compute_ga4_fact_content_hash(
                    report_date=date(2026, 10, 19),
                    item_id="FUJI00302",
                    normalized_item_variant="",
                    currency_code="EUR",
                    items_viewed=50,
                    items_added_to_cart=5,
                    items_purchased=1,
                    item_revenue=Decimal("233.00"),
                ),
            )
        )
        session.add(
            AdsCampaignDailyFactModel(
                account_id=ads_acc.id,
                last_import_run_id=ads_camp_run.id,
                report_definition=ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
                report_date=date(2026, 10, 19),
                campaign_id="camp-1",
                campaign_name="RDG_PM_Shopping",
                campaign_status="ENABLED",
                advertising_channel_type="PERFORMANCE_MAX",
                currency_code="EUR",
                impressions=200,
                clicks=20,
                cost_micros=10_000_000,
                conversions=Decimal("1.000000"),
                conversions_value=Decimal("233.000000"),
                content_hash="openapi-camp-1",
            )
        )
        norm_sku = normalize_ads_sku("FUJI00302") or "FUJI00302"
        raw_lang, norm_lang = normalize_ads_product_language("es")
        raw_feed, norm_feed = normalize_ads_feed_label("es")
        session.add(
            AdsProductDailyFactModel(
                account_id=ads_acc.id,
                last_import_run_id=ads_prod_run.id,
                report_definition=ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
                report_date=date(2026, 10, 19),
                campaign_id="camp-1",
                campaign_name="RDG_PM_Shopping",
                advertising_channel_type="PERFORMANCE_MAX",
                merchant_id="100000001",
                product_item_id=norm_sku,
                normalized_sku=norm_sku,
                raw_product_item_id="fuji00302",
                product_language=norm_lang,
                raw_product_language=raw_lang,
                product_feed_label=norm_feed,
                raw_feed_label=raw_feed,
                currency_code="EUR",
                impressions=100,
                clicks=10,
                cost_micros=5_000_000,
                conversions=Decimal("1.000000"),
                conversions_value=Decimal("233.000000"),
                content_hash=compute_ads_product_content_hash(
                    report_date=date(2026, 10, 19),
                    campaign_id="camp-1",
                    campaign_name="RDG_PM_Shopping",
                    advertising_channel_type="PERFORMANCE_MAX",
                    merchant_id="100000001",
                    product_item_id=norm_sku,
                    product_language=norm_lang,
                    product_feed_label=norm_feed,
                    currency_code="EUR",
                    impressions=100,
                    clicks=10,
                    cost_micros=5_000_000,
                    conversions=Decimal("1.000000"),
                    conversions_value=Decimal("233.000000"),
                ),
            )
        )
    return c1.id, c2.id


@pytest.mark.asyncio
async def test_representative_api_responses_match_exported_openapi_schemas() -> None:
    spec = json.loads(DEFAULT_OPENAPI_OUTPUT.read_text(encoding="utf-8"))
    schemas = cast(dict[str, dict[str, Any]], spec["components"]["schemas"])

    db = DatabaseManager(get_settings().database_url)
    try:
        fuji_id, peer_id = await _seed_openapi_fixture(db)
        app = create_app()
        async with app.router.lifespan_context(app):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://testserver") as client:
                checks: list[tuple[str, str, object]] = [
                    (
                        "/api/v1/health/ready",
                        "ReadinessResponse",
                        (await client.get("/api/v1/health/ready")).json(),
                    ),
                    (
                        "/api/v1/products",
                        "ProductListResponse",
                        (await client.get("/api/v1/products")).json(),
                    ),
                    (
                        "/api/v1/reconciliation/summary",
                        "ReconciliationSummaryResponse",
                        (await client.get("/api/v1/reconciliation/summary")).json(),
                    ),
                    (
                        "/api/v1/ads/summary",
                        "AdsSummaryResponse",
                        (
                            await client.get(
                                "/api/v1/ads/summary",
                                params={
                                    "account_code": "zoca-ads",
                                    "date_from": "2026-10-19",
                                    "date_to": "2026-11-22",
                                },
                            )
                        ).json(),
                    ),
                    (
                        "/api/v1/intelligence/context",
                        "IntelligenceContextResponse",
                        (await client.get("/api/v1/intelligence/context")).json(),
                    ),
                    (
                        "/api/v1/intelligence/products",
                        "UnifiedProductListPageResponse",
                        (
                            await client.get(
                                "/api/v1/intelligence/products",
                                params={
                                    "source_code": "zoca_woocommerce",
                                    "date_from": "2026-10-19",
                                    "date_to": "2026-11-22",
                                },
                            )
                        ).json(),
                    ),
                    (
                        "/api/v1/intelligence/products/{id}/performance",
                        "UnifiedProductPerformanceResponse",
                        (
                            await client.get(
                                f"/api/v1/intelligence/products/{fuji_id}/performance",
                                params={
                                    "source_code": "zoca_woocommerce",
                                    "date_from": "2026-10-19",
                                    "date_to": "2026-11-22",
                                },
                            )
                        ).json(),
                    ),
                    (
                        "/api/v1/intelligence/comparisons/products",
                        "ProductComparisonResponse",
                        (
                            await client.post(
                                "/api/v1/intelligence/comparisons/products",
                                json={
                                    "source_code": "zoca_woocommerce",
                                    "targets": [
                                        {"canonical_product_id": fuji_id},
                                        {"canonical_product_id": peer_id},
                                    ],
                                    "date_from": "2026-10-19",
                                    "date_to": "2026-11-22",
                                },
                            )
                        ).json(),
                    ),
                    (
                        "/api/v1/intelligence/comparisons/cohort",
                        "CohortComparisonResponse",
                        (
                            await client.post(
                                "/api/v1/intelligence/comparisons/cohort",
                                json={
                                    "source_code": "zoca_woocommerce",
                                    "cohort_type": "same_category",
                                    "target": {"canonical_product_id": fuji_id},
                                    "filters": {"external_category_id": "3110"},
                                    "exclude_target": True,
                                    "date_from": "2026-10-19",
                                    "date_to": "2026-11-22",
                                },
                            )
                        ).json(),
                    ),
                    (
                        "error 422",
                        "ApiErrorResponse",
                        (await client.get("/api/v1/products", params={"page_size": 999})).json(),
                    ),
                ]
                for endpoint_label, schema_name, payload in checks:
                    _assert_matches_openapi_schema(
                        payload,
                        schemas[schema_name],
                        schemas,
                        path=endpoint_label,
                    )
    finally:
        await db.dispose()
