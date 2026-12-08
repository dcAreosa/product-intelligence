"""PostgreSQL integration tests for Unified Product Intelligence API and query service."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import delete
from sqlalchemy import select as sa_select

from product_intelligence.domain.analytics import compute_ga4_fact_content_hash
from product_intelligence.domain.gsc import compute_gsc_fact_content_hash
from product_intelligence.domain.products import (
    NormalizedProductCategory,
    extract_categories_from_payload,
)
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


async def _sync_fixture_categories(
    session: object,
    products: list[SourceProductModel],
) -> None:
    from collections import defaultdict
    from typing import cast

    from sqlalchemy.ext.asyncio import AsyncSession

    async_session = cast(AsyncSession, session)
    grouped: dict[int, list[tuple[int, tuple[NormalizedProductCategory, ...]]]] = defaultdict(list)
    for sp in products:
        cats = extract_categories_from_payload(
            category_name=sp.category_name,
            raw_payload=cast(dict[str, object] | None, sp.raw_payload),
        )
        grouped[sp.source_system_id].append((sp.id, cats))
    for source_system_id, recs in grouped.items():
        await sync_product_categories_for_records(
            async_session,
            source_system_id=source_system_id,
            records=recs,
        )


async def _seed_unified_fixture(db: DatabaseManager) -> dict[str, int]:
    now = datetime(2026, 10, 22, 12, 0, tzinfo=UTC)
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
        await session.execute(delete(MatchCandidateModel))
        await session.execute(delete(LocalizationSyncRunModel))
        await session.execute(delete(SourceProductUrlAliasModel))
        await session.execute(delete(SourceProductIdentifierHistoryModel))
        await session.execute(delete(SourceProductCategoryModel))
        await session.execute(delete(SourceCategoryModel))
        await session.execute(delete(SourceProductModel))
        await session.execute(delete(CanonicalProductModel))
        await session.execute(delete(IngestionRunModel))
        await session.execute(delete(SourceSystemModel))

        zoca = SourceSystemModel(
            code="zoca_woocommerce", name="Zoca WooCommerce", source_type="woocommerce_rest"
        )
        demo_eu = SourceSystemModel(
            code="woocommerce_demo_eu", name="Demo Store EU", source_type="woocommerce"
        )
        session.add_all([zoca, demo_eu])
        await session.flush()

        session.add(
            IngestionRunModel(
                source_system_id=zoca.id,
                fixture_name="zoca:complete:es",
                status="succeeded",
                records_total=2,
                started_at=now,
                finished_at=now,
            )
        )

        c1 = CanonicalProductModel(canonical_slug="zoca-1", title="Lenovo M70Q Mini PC")
        c2 = CanonicalProductModel(canonical_slug="zoca-2", title="HP Proliant ML30")
        c_demo = CanonicalProductModel(canonical_slug="demo-1", title="Demo Docking Station")
        session.add_all([c1, c2, c_demo])
        await session.flush()

        sp1 = SourceProductModel(
            source_system_id=zoca.id,
            canonical_product_id=c1.id,
            external_id="139000",
            sku="LENO01156",
            category_name="Mini PC",
            language_code="es",
            title="Lenovo M70Q Mini PC",
            status="publish",
            product_type="simple",
            price_amount=Decimal("399.00"),
            currency="EUR",
            stock_status="instock",
            stock_quantity=5,
            permalink="https://zoca-local.ddev.site/producto/lenovo-m70q-es-13900/",
            is_active=True,
            content_hash="h1",
            raw_payload={},
            last_seen_at=now,
        )
        sp2 = SourceProductModel(
            source_system_id=zoca.id,
            canonical_product_id=c2.id,
            external_id="138000",
            sku="HP02890",
            category_name="Servidores",
            language_code="es",
            title="HP Proliant ML30",
            status="publish",
            product_type="simple",
            price_amount=Decimal("599.00"),
            currency="EUR",
            stock_status="outofstock",
            stock_quantity=0,
            permalink="https://zoca-local.ddev.site/producto/hp-proliant-ml30-es-13800/",
            is_active=True,
            content_hash="h2",
            raw_payload={},
            last_seen_at=now,
        )
        sp_demo = SourceProductModel(
            source_system_id=demo_eu.id,
            canonical_product_id=c_demo.id,
            external_id="9001",
            sku="DEMO-1",
            category_name="Accessories",
            language_code="es",
            title="Demo Docking Station",
            status="publish",
            product_type="simple",
            price_amount=Decimal("49.00"),
            currency="EUR",
            stock_status="instock",
            stock_quantity=10,
            permalink="https://demo.example/product/demo-dock/",
            is_active=True,
            content_hash="h3",
            raw_payload={},
            last_seen_at=now,
        )
        session.add_all([sp1, sp2, sp_demo])
        await session.flush()
        await _sync_fixture_categories(session, [sp1, sp2, sp_demo])

        # Pending (unconfirmed) match candidate between sp1 and sp_demo must NOT merge them
        session.add(
            MatchCandidateModel(
                left_source_product_id=min(sp1.id, sp_demo.id),
                right_source_product_id=max(sp1.id, sp_demo.id),
                rule_name="title_similarity",
                confidence_score=Decimal("0.750"),
                evidence={"note": "pending candidate"},
                status="pending",
            )
        )

        # Aliases: genuine fr translation + en display fallback for sp1
        session.add_all(
            [
                SourceProductUrlAliasModel(
                    source_system_id=zoca.id,
                    source_product_id=sp1.id,
                    normalized_path="/fr/produit/lenovo-m70q-fr-13900/",
                    reference_url="https://zoca.es/fr/produit/lenovo-m70q-fr-13900/",
                    language_code="fr",
                    alias_type="wpml_translation",
                    provenance="wpml_trid:100:post:200",
                    verification_method="wpml_trid_db_snapshot",
                    is_active=True,
                ),
                SourceProductUrlAliasModel(
                    source_system_id=zoca.id,
                    source_product_id=sp1.id,
                    normalized_path="/en/producto/lenovo-m70q-es-13900/",
                    reference_url="https://zoca.es/en/producto/lenovo-m70q-es-13900/",
                    language_code="en",
                    alias_type="wpml_display_fallback",
                    provenance="wpml_trid:100:fallback_from:139000",
                    verification_method="wpml_display_as_translated_db",
                    is_active=True,
                ),
            ]
        )

        gsc_prop = GscPropertyModel(
            property_code="zoca-gsc",
            display_name="Zoca Search Console",
            site_url="https://zoca.es/",
            canonical_hosts=["zoca.es"],
            snapshot_hosts=["zoca-local.ddev.site"],
            eligible_source_codes=["zoca_woocommerce"],
            search_type="web",
            source_kind="gsc_api",
        )
        session.add(gsc_prop)
        await session.flush()

        gsc_run = GscImportRunModel(
            gsc_property_id=gsc_prop.id,
            report_definition="daily_page_web_final_v1",
            fixture_name="gsc_api:https://zoca.es/",
            date_start=date(2026, 11, 9),
            date_end=date(2026, 11, 10),
            search_type="web",
            data_state="final",
            status="succeeded",
            records_total=3,
            records_created=3,
            started_at=now,
            finished_at=now,
        )
        session.add(gsc_run)
        await session.flush()

        for r_date, url, norm_p, clicks, impr, pos in [
            (
                date(2026, 11, 9),
                "https://zoca.es/producto/lenovo-m70q-es-13900/",
                "/producto/lenovo-m70q-es-13900/",
                4,
                40,
                Decimal("4.0000"),
            ),
            (
                date(2026, 11, 9),
                "https://zoca.es/fr/produit/lenovo-m70q-fr-13900/",
                "/fr/produit/lenovo-m70q-fr-13900/",
                2,
                20,
                Decimal("6.0000"),
            ),
            (
                date(2026, 11, 10),
                "https://zoca.es/en/producto/lenovo-m70q-es-13900/",
                "/en/producto/lenovo-m70q-es-13900/",
                2,
                20,
                Decimal("10.0000"),
            ),
        ]:
            session.add(
                GscPageDailyFactModel(
                    gsc_property_id=gsc_prop.id,
                    last_import_run_id=gsc_run.id,
                    report_definition="daily_page_web_final_v1",
                    report_date=r_date,
                    search_type="web",
                    raw_page_url=url,
                    normalized_path=norm_p,
                    clicks=clicks,
                    impressions=impr,
                    reported_position=pos,
                    position_impressions_sum=pos * Decimal(impr),
                    content_hash=compute_gsc_fact_content_hash(
                        report_date=r_date,
                        search_type="web",
                        raw_page_url=url,
                        clicks=clicks,
                        impressions=impr,
                        reported_position=pos,
                    ),
                )
            )

        # Synthetic GA4 property scoped ONLY to woocommerce_demo_eu
        ga4_prop = AnalyticsPropertyModel(
            property_code="ga4_demo_eu",
            display_name="Demo EU GA4",
            time_zone="Europe/Madrid",
            currency_code="EUR",
            eligible_source_codes=["woocommerce_demo_eu"],
            item_id_strategy="sku",
            source_kind="synthetic",
        )
        session.add(ga4_prop)
        await session.flush()

        ga4_run = AnalyticsImportRunModel(
            property_id=ga4_prop.id,
            report_definition="daily_item_performance_v1",
            fixture_name="ga4_daily_eu.json",
            currency_code="EUR",
            date_start=date(2026, 11, 9),
            date_end=date(2026, 11, 9),
            status="succeeded",
            records_total=1,
            records_created=1,
            started_at=now,
            finished_at=now,
        )
        session.add(ga4_run)
        await session.flush()

        session.add(
            Ga4ItemDailyFactModel(
                property_id=ga4_prop.id,
                last_import_run_id=ga4_run.id,
                report_definition="daily_item_performance_v1",
                report_date=date(2026, 11, 9),
                item_id="DEMO-1",
                item_variant=None,
                normalized_item_variant="",
                currency_code="EUR",
                items_viewed=100,
                items_added_to_cart=12,
                items_purchased=3,
                item_revenue=Decimal("147.00"),
                content_hash=compute_ga4_fact_content_hash(
                    report_date=date(2026, 11, 9),
                    item_id="DEMO-1",
                    normalized_item_variant="",
                    currency_code="EUR",
                    items_viewed=100,
                    items_added_to_cart=12,
                    items_purchased=3,
                    item_revenue=Decimal("147.00"),
                ),
            )
        )

        return {"c1": c1.id, "c2": c2.id, "c_demo": c_demo.id}


@pytest.mark.asyncio
async def test_unified_intelligence_endpoints_and_boundaries(client: AsyncClient) -> None:
    db = DatabaseManager(get_settings().database_url)
    try:
        ids = await _seed_unified_fixture(db)

        ctx_resp = await client.get(
            "/api/v1/intelligence/context", params={"source_code": "zoca_woocommerce"}
        )
        assert ctx_resp.status_code == 200
        ctx = ctx_resp.json()
        assert ctx["gsc_properties"][0]["property_code"] == "zoca-gsc"
        assert ctx["ga4_properties"] == []  # Zoca has no GA4 property

        # Zoca product listing: pending match candidate did NOT merge c1 and c_demo
        list_resp = await client.get(
            "/api/v1/intelligence/products",
            params={
                "source_code": "zoca_woocommerce",
                "date_from": "2026-11-09",
                "date_to": "2026-11-10",
                "sort_by": "gsc_clicks",
                "sort_dir": "desc",
            },
        )
        assert list_resp.status_code == 200
        list_data = list_resp.json()
        assert list_data["total"] == 2
        assert list_data["gsc_availability"]["state"] == "matched_available"
        assert list_data["ga4_availability"]["state"] == "not_configured"

        first = list_data["items"][0]
        assert first["canonical_product_id"] == ids["c1"]
        assert first["confirmed_member_count"] == 1
        assert first["gsc_clicks"] == 8
        assert first["gsc_impressions"] == 80
        assert first["gsc_ctr"] == pytest.approx(0.1)
        # (4*40 + 6*20 + 10*20) / 80 = 480 / 80 = 6.0
        assert first["gsc_avg_position"] == pytest.approx(6.0)
        assert first["ga4_availability"] == "not_configured"

        # Second Zoca product has no GSC observations in window (not zero-imputed)
        second = list_data["items"][1]
        assert second["canonical_product_id"] == ids["c2"]
        assert second["gsc_clicks"] is None
        assert second["gsc_availability"] == "no_observations_in_window"

        # Filter by stock_status
        oos_resp = await client.get(
            "/api/v1/intelligence/products",
            params={
                "source_code": "zoca_woocommerce",
                "date_from": "2026-11-09",
                "date_to": "2026-11-10",
                "stock_status": "outofstock",
            },
        )
        assert oos_resp.status_code == 200
        assert oos_resp.json()["total"] == 1

        # Detail & performance for c1: genuine vs fallback languages preserved
        detail_resp = await client.get(
            f"/api/v1/intelligence/products/{ids['c1']}",
            params={"source_code": "zoca_woocommerce"},
        )
        assert detail_resp.status_code == 200
        assert len(detail_resp.json()["localized_urls"]) == 3

        perf_resp = await client.get(
            f"/api/v1/intelligence/products/{ids['c1']}/performance",
            params={
                "source_code": "zoca_woocommerce",
                "date_from": "2026-11-09",
                "date_to": "2026-11-10",
            },
        )
        assert perf_resp.status_code == 200
        perf = perf_resp.json()
        assert perf["gsc"]["clicks"] == 8
        assert perf["gsc"]["impressions"] == 80
        assert len(perf["gsc"]["daily_trend"]) == 2
        langs = {r["language_code"]: r for r in perf["gsc"]["language_breakdown"]}
        assert langs["es"]["is_fallback_only"] is False
        assert langs["fr"]["is_fallback_only"] is False
        assert langs["en"]["is_fallback_only"] is True
        assert perf["ga4"]["availability"]["state"] == "not_configured"
        assert perf["ga4"]["items_viewed"] is None
        assert perf["ga4"]["items_added_to_cart"] is None
        assert perf["ga4"]["items_purchased"] is None
        assert perf["ga4"]["item_revenue"] is None

        # Demo EU product shows synthetic GA4 data explicitly
        demo_perf_resp = await client.get(
            f"/api/v1/intelligence/products/{ids['c_demo']}/performance",
            params={
                "source_code": "woocommerce_demo_eu",
                "date_from": "2026-11-09",
                "date_to": "2026-11-10",
            },
        )
        assert demo_perf_resp.status_code == 200
        demo_perf = demo_perf_resp.json()
        assert demo_perf["ga4"]["availability"]["state"] == "matched_available"
        assert demo_perf["ga4"]["is_synthetic"] is True
        assert demo_perf["ga4"]["items_viewed"] == 100
        assert demo_perf["gsc"]["availability"]["state"] == "not_configured"
        assert demo_perf["gsc"]["clicks"] is None
        assert demo_perf["gsc"]["impressions"] is None

        # Cross-store boundary enforcement: Zoca cannot query Demo GA4 property
        cross_err = await client.get(
            "/api/v1/intelligence/products",
            params={
                "source_code": "zoca_woocommerce",
                "ga4_property_code": "ga4_demo_eu",
                "date_from": "2026-11-09",
                "date_to": "2026-11-10",
            },
        )
        assert cross_err.status_code == 422

        # Invalid date range -> 422
        bad_date = await client.get(
            "/api/v1/intelligence/products",
            params={
                "source_code": "zoca_woocommerce",
                "date_from": "2026-11-15",
                "date_to": "2026-11-09",
            },
        )
        assert bad_date.status_code == 422
    finally:
        await db.dispose()


@pytest.mark.asyncio
async def test_ga4_preferred_vs_legacy_property_separation_and_warnings(
    client: AsyncClient,
) -> None:
    """Verify distinct property registration, default selection, no aggregation, and notices."""
    from product_intelligence.domain.analytics import (
        AnalyticsPropertyConfig,
        AnalyticsValidationError,
    )
    from product_intelligence.infrastructure.db.analytics_repository import (
        SqlAlchemyAnalyticsIngestionRepository,
    )

    db = DatabaseManager(get_settings().database_url)
    try:
        ids = await _seed_unified_fixture(db)
        ingestion_repo = SqlAlchemyAnalyticsIngestionRepository(db.session_factory)

        # Register legacy property zoca-es (100000020) and preferred active zoca-ga4 (100000010)
        await ingestion_repo.upsert_property(
            AnalyticsPropertyConfig(
                property_code="zoca-es",
                display_name="Zoca GA4 (Legacy — ES)",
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
        await ingestion_repo.upsert_property(
            AnalyticsPropertyConfig(
                property_code="zoca-ga4",
                display_name="Zoca.es GA4",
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

        # Safeguard: cannot mark a legacy property as preferred
        with pytest.raises(AnalyticsValidationError, match="Legacy GA4 property"):
            await ingestion_repo.upsert_property(
                AnalyticsPropertyConfig(
                    property_code="zoca-es",
                    display_name="Zoca GA4 (Legacy — ES)",
                    time_zone="Europe/Madrid",
                    currency_code="EUR",
                    eligible_source_codes=("zoca_woocommerce",),
                    item_id_strategy="sku_then_external_id",
                    source_kind="ga4_data_api",
                    ga4_property_id="100000020",
                    lifecycle_status="legacy",
                    is_preferred=True,
                )
            )

        # Safeguard: cannot reassign existing property_code to another GA4 property ID
        with pytest.raises(AnalyticsValidationError, match="Cannot reassign property_code"):
            await ingestion_repo.upsert_property(
                AnalyticsPropertyConfig(
                    property_code="zoca-es",
                    display_name="Attempted Overwrite",
                    time_zone="Europe/Madrid",
                    currency_code="EUR",
                    eligible_source_codes=("zoca_woocommerce",),
                    item_id_strategy="sku_then_external_id",
                    source_kind="ga4_data_api",
                    ga4_property_id="999999999",
                    lifecycle_status="active",
                    is_preferred=False,
                )
            )

        # Safeguard: cannot register the same GA4 numeric ID under a second property_code
        with pytest.raises(AnalyticsValidationError, match="already registered"):
            await ingestion_repo.upsert_property(
                AnalyticsPropertyConfig(
                    property_code="zoca-duplicate",
                    display_name="Duplicate",
                    time_zone="Europe/Madrid",
                    currency_code="EUR",
                    eligible_source_codes=("zoca_woocommerce",),
                    item_id_strategy="sku_then_external_id",
                    source_kind="ga4_data_api",
                    ga4_property_id="100000010",
                    lifecycle_status="active",
                    is_preferred=False,
                )
            )

        # Seed separate observations on each Zoca property for LENO01156 (c1)
        now = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)
        async with db.session_factory() as session, session.begin():
            from sqlalchemy import select as sa_select

            prop_legacy = await session.scalar(
                sa_select(AnalyticsPropertyModel).where(
                    AnalyticsPropertyModel.property_code == "zoca-es"
                )
            )
            prop_active = await session.scalar(
                sa_select(AnalyticsPropertyModel).where(
                    AnalyticsPropertyModel.property_code == "zoca-ga4"
                )
            )
            assert prop_legacy is not None and prop_active is not None

            run_legacy = AnalyticsImportRunModel(
                property_id=prop_legacy.id,
                report_definition="daily_item_performance_v1",
                fixture_name="ga4_data_api:properties/100000020",
                currency_code="EUR",
                date_start=date(2026, 11, 9),
                date_end=date(2026, 11, 10),
                status="succeeded",
                records_total=1,
                records_created=1,
                started_at=now,
                finished_at=now,
            )
            run_active = AnalyticsImportRunModel(
                property_id=prop_active.id,
                report_definition="daily_item_performance_v1",
                fixture_name="ga4_data_api:properties/100000010",
                currency_code="EUR",
                date_start=date(2026, 11, 9),
                date_end=date(2026, 11, 10),
                status="succeeded",
                records_total=1,
                records_created=1,
                started_at=now,
                finished_at=now,
            )
            session.add_all([run_legacy, run_active])
            await session.flush()

            session.add_all(
                [
                    Ga4ItemDailyFactModel(
                        property_id=prop_legacy.id,
                        last_import_run_id=run_legacy.id,
                        report_definition="daily_item_performance_v1",
                        report_date=date(2026, 11, 9),
                        item_id="LENO01156",
                        item_variant=None,
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=50,
                        items_added_to_cart=4,
                        items_purchased=0,
                        item_revenue=Decimal("0.00"),
                        content_hash=compute_ga4_fact_content_hash(
                            report_date=date(2026, 11, 9),
                            item_id="LENO01156",
                            normalized_item_variant="",
                            currency_code="EUR",
                            items_viewed=50,
                            items_added_to_cart=4,
                            items_purchased=0,
                            item_revenue=Decimal("0.00"),
                        ),
                    ),
                    Ga4ItemDailyFactModel(
                        property_id=prop_active.id,
                        last_import_run_id=run_active.id,
                        report_definition="daily_item_performance_v1",
                        report_date=date(2026, 11, 9),
                        item_id="LENO01156",
                        item_variant=None,
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=48,
                        items_added_to_cart=3,
                        items_purchased=2,
                        item_revenue=Decimal("798.00"),
                        content_hash=compute_ga4_fact_content_hash(
                            report_date=date(2026, 11, 9),
                            item_id="LENO01156",
                            normalized_item_variant="",
                            currency_code="EUR",
                            items_viewed=48,
                            items_added_to_cart=3,
                            items_purchased=2,
                            item_revenue=Decimal("798.00"),
                        ),
                    ),
                ]
            )

        # Context lists preferred active property first, then legacy
        ctx_resp = await client.get(
            "/api/v1/intelligence/context", params={"source_code": "zoca_woocommerce"}
        )
        assert ctx_resp.status_code == 200
        ga4_opts = ctx_resp.json()["ga4_properties"]
        assert [p["property_code"] for p in ga4_opts] == ["zoca-ga4", "zoca-es"]
        assert ga4_opts[0]["ga4_property_id"] == "100000010"
        assert ga4_opts[0]["is_preferred"] is True
        assert ga4_opts[0]["lifecycle_status"] == "active"
        assert ga4_opts[1]["ga4_property_id"] == "100000020"
        assert ga4_opts[1]["is_preferred"] is False
        assert ga4_opts[1]["lifecycle_status"] == "legacy"

        # Default listing selects preferred zoca-ga4 ONLY (never 50+48=98!)
        default_list = (
            await client.get(
                "/api/v1/intelligence/products",
                params={
                    "source_code": "zoca_woocommerce",
                    "date_from": "2026-11-09",
                    "date_to": "2026-11-10",
                },
            )
        ).json()
        assert default_list["ga4_availability"]["property_code"] == "zoca-ga4"
        assert default_list["ga4_availability"]["external_property_id"] == "100000010"
        assert default_list["ga4_availability"]["lifecycle_status"] == "active"
        assert "Includes verified views" in default_list["ga4_availability"]["note"]
        c1_row = next(r for r in default_list["items"] if r["canonical_product_id"] == ids["c1"])
        assert c1_row["ga4_items_viewed"] == 48
        assert c1_row["ga4_items_purchased"] == 2
        assert Decimal(c1_row["ga4_item_revenue"]) == Decimal("798.00")

        # Explicit legacy selection selects ONLY zoca-es (50 views, 0 purchased)
        legacy_list = (
            await client.get(
                "/api/v1/intelligence/products",
                params={
                    "source_code": "zoca_woocommerce",
                    "ga4_property_code": "zoca-es",
                    "date_from": "2026-11-09",
                    "date_to": "2026-11-10",
                },
            )
        ).json()
        assert legacy_list["ga4_availability"]["property_code"] == "zoca-es"
        assert legacy_list["ga4_availability"]["external_property_id"] == "100000020"
        assert legacy_list["ga4_availability"]["lifecycle_status"] == "legacy"
        assert "0 item purchases/revenue" in legacy_list["ga4_availability"]["note"]
        c1_legacy_row = next(
            r for r in legacy_list["items"] if r["canonical_product_id"] == ids["c1"]
        )
        assert c1_legacy_row["ga4_items_viewed"] == 50
        assert c1_legacy_row["ga4_items_purchased"] is None
        assert c1_legacy_row["ga4_item_revenue"] is None

        # Analytics summary endpoint: evidence-based quality notices differ between properties
        sum_active = (
            await client.get(
                "/api/v1/analytics/summary",
                params={
                    "property_code": "zoca-ga4",
                    "date_from": "2026-11-09",
                    "date_to": "2026-11-10",
                },
            )
        ).json()
        assert sum_active["ga4_property_id"] == "100000010"
        assert sum_active["quality_warnings"]["zero_purchases_in_window"] is False
        assert any(
            "verified item purchases" in n
            for n in sum_active["quality_warnings"]["measurement_notices"]
        )

        sum_legacy = (
            await client.get(
                "/api/v1/analytics/summary",
                params={
                    "property_code": "zoca-es",
                    "date_from": "2026-11-09",
                    "date_to": "2026-11-10",
                },
            )
        ).json()
        assert sum_legacy["ga4_property_id"] == "100000020"
        assert sum_legacy["lifecycle_status"] == "legacy"
        assert sum_legacy["quality_warnings"]["zero_purchases_in_window"] is True
        assert any(
            "Legacy/historical" in n for n in sum_legacy["quality_warnings"]["measurement_notices"]
        )
    finally:
        await db.dispose()


@pytest.mark.asyncio
async def test_quality_metadata_freshness_ambiguity_and_coverage(
    client: AsyncClient,
) -> None:
    """Verify multi-dimensional quality metadata, GA4 ambiguous SKU withholding, and coverages."""
    from sqlalchemy import select as sa_select

    from product_intelligence.domain.analytics import AnalyticsPropertyConfig
    from product_intelligence.infrastructure.db.analytics_repository import (
        SqlAlchemyAnalyticsIngestionRepository,
    )

    db = DatabaseManager(get_settings().database_url)
    try:
        ids = await _seed_unified_fixture(db)
        ingestion_repo = SqlAlchemyAnalyticsIngestionRepository(db.session_factory)
        await ingestion_repo.upsert_property(
            AnalyticsPropertyConfig(
                property_code="zoca-ga4",
                display_name="Zoca.es GA4",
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

        # Add a duplicate-SKU Zoca product (SSD480SATA25) and an oct-22 source_modified_at
        now = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)
        oct22 = datetime(2026, 10, 22, 7, 53, tzinfo=UTC)
        async with db.session_factory() as session, session.begin():
            zoca = await session.scalar(
                sa_select(SourceSystemModel).where(SourceSystemModel.code == "zoca_woocommerce")
            )
            gsc_prop = await session.scalar(
                sa_select(GscPropertyModel).where(GscPropertyModel.property_code == "zoca-gsc")
            )
            ga4_prop = await session.scalar(
                sa_select(AnalyticsPropertyModel).where(
                    AnalyticsPropertyModel.property_code == "zoca-ga4"
                )
            )
            assert zoca is not None and gsc_prop is not None and ga4_prop is not None

            # Stamp source_modified_at on existing Zoca rows so historical context is triggered
            existing_sps = (
                await session.scalars(
                    sa_select(SourceProductModel).where(
                        SourceProductModel.source_system_id == zoca.id
                    )
                )
            ).all()
            for sp in existing_sps:
                sp.source_modified_at = oct22

            c_dup_a = CanonicalProductModel(canonical_slug="ssd-a", title="SSD 480GB Unit A")
            c_dup_b = CanonicalProductModel(canonical_slug="ssd-b", title="SSD 480GB Unit B")
            session.add_all([c_dup_a, c_dup_b])
            await session.flush()

            session.add_all(
                [
                    SourceProductModel(
                        source_system_id=zoca.id,
                        canonical_product_id=c_dup_a.id,
                        external_id="57852",
                        sku="SSD480SATA25",
                        title="SSD 480GB Unit A",
                        status="publish",
                        product_type="simple",
                        price_amount=Decimal("45.00"),
                        currency="EUR",
                        stock_status="instock",
                        permalink="https://zoca-local.ddev.site/producto/ssd-a/",
                        is_active=True,
                        content_hash="ssd-a",
                        raw_payload={},
                        source_modified_at=oct22,
                        last_seen_at=now,
                    ),
                    SourceProductModel(
                        source_system_id=zoca.id,
                        canonical_product_id=c_dup_b.id,
                        external_id="57856",
                        sku="SSD480SATA25",
                        title="SSD 480GB Unit B",
                        status="publish",
                        product_type="simple",
                        price_amount=Decimal("45.00"),
                        currency="EUR",
                        stock_status="instock",
                        permalink="https://zoca-local.ddev.site/producto/ssd-b/",
                        is_active=True,
                        content_hash="ssd-b",
                        raw_payload={},
                        source_modified_at=oct22,
                        last_seen_at=now,
                    ),
                ]
            )

            # Seed an unmatched product-looking GSC URL & GA4 facts
            # (matched + ambiguous + unmatched)
            gsc_run = await session.scalar(
                sa_select(GscImportRunModel).where(GscImportRunModel.gsc_property_id == gsc_prop.id)
            )
            assert gsc_run is not None
            session.add(
                GscPageDailyFactModel(
                    gsc_property_id=gsc_prop.id,
                    last_import_run_id=gsc_run.id,
                    report_definition="daily_page_web_final_v1",
                    search_type="web",
                    report_date=date(2026, 11, 9),
                    raw_page_url="https://zoca.es/producto/unmatched-new-nov-sku/",
                    normalized_path="/producto/unmatched-new-nov-sku/",
                    clicks=2,
                    impressions=20,
                    reported_position=Decimal("5.0000"),
                    position_impressions_sum=Decimal("100.0000"),
                    content_hash=compute_gsc_fact_content_hash(
                        report_date=date(2026, 11, 9),
                        search_type="web",
                        raw_page_url="https://zoca.es/producto/unmatched-new-nov-sku/",
                        clicks=2,
                        impressions=20,
                        reported_position=Decimal("5.0000"),
                    ),
                )
            )

            ga4_run = AnalyticsImportRunModel(
                property_id=ga4_prop.id,
                report_definition="daily_item_performance_v1",
                fixture_name="ga4_data_api:properties/100000010",
                currency_code="EUR",
                date_start=date(2026, 11, 9),
                date_end=date(2026, 11, 10),
                status="succeeded",
                records_total=3,
                records_created=3,
                started_at=now,
                finished_at=now,
            )
            session.add(ga4_run)
            await session.flush()

            session.add_all(
                [
                    Ga4ItemDailyFactModel(
                        property_id=ga4_prop.id,
                        last_import_run_id=ga4_run.id,
                        report_definition="daily_item_performance_v1",
                        report_date=date(2026, 11, 9),
                        item_id="LENO01156",
                        item_variant=None,
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=80,
                        items_added_to_cart=8,
                        items_purchased=2,
                        item_revenue=Decimal("800.00"),
                        content_hash=compute_ga4_fact_content_hash(
                            report_date=date(2026, 11, 9),
                            item_id="LENO01156",
                            normalized_item_variant="",
                            currency_code="EUR",
                            items_viewed=80,
                            items_added_to_cart=8,
                            items_purchased=2,
                            item_revenue=Decimal("800.00"),
                        ),
                    ),
                    Ga4ItemDailyFactModel(
                        property_id=ga4_prop.id,
                        last_import_run_id=ga4_run.id,
                        report_definition="daily_item_performance_v1",
                        report_date=date(2026, 11, 9),
                        item_id="SSD480SATA25",  # ambiguous across 57852 & 57856
                        item_variant=None,
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=10,
                        items_added_to_cart=2,
                        items_purchased=0,
                        item_revenue=Decimal("0.00"),
                        content_hash=compute_ga4_fact_content_hash(
                            report_date=date(2026, 11, 9),
                            item_id="SSD480SATA25",
                            normalized_item_variant="",
                            currency_code="EUR",
                            items_viewed=10,
                            items_added_to_cart=2,
                            items_purchased=0,
                            item_revenue=Decimal("0.00"),
                        ),
                    ),
                    Ga4ItemDailyFactModel(
                        property_id=ga4_prop.id,
                        last_import_run_id=ga4_run.id,
                        report_definition="daily_item_performance_v1",
                        report_date=date(2026, 11, 9),
                        item_id="AMP00041",  # unmatched add-on
                        item_variant=None,
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=10,
                        items_added_to_cart=0,
                        items_purchased=0,
                        item_revenue=Decimal("200.00"),
                        content_hash=compute_ga4_fact_content_hash(
                            report_date=date(2026, 11, 9),
                            item_id="AMP00041",
                            normalized_item_variant="",
                            currency_code="EUR",
                            items_viewed=10,
                            items_added_to_cart=0,
                            items_purchased=0,
                            item_revenue=Decimal("200.00"),
                        ),
                    ),
                ]
            )
            dup_a_id = c_dup_a.id

        # 1. Explorer quality metadata check
        lst = (
            await client.get(
                "/api/v1/intelligence/products",
                params={
                    "source_code": "zoca_woocommerce",
                    "date_from": "2026-11-09",
                    "date_to": "2026-11-10",
                },
            )
        ).json()
        q = lst["quality"]
        assert q["freshness"]["is_historical_commercial_context"] is True
        assert q["freshness"]["catalog_latest_source_modified_at"].startswith("2026-10-22")
        assert q["currency_compatible"] is True
        assert q["ambiguous_identities_present"] is True
        assert q["identity_coverage"]["ga4_ambiguous_item_count"] == 1
        assert q["identity_coverage"]["ga4_unmatched_item_count"] == 1
        assert q["identity_coverage"]["ga4_view_coverage"] == pytest.approx(0.8)
        assert q["identity_coverage"]["ga4_cart_coverage"] == pytest.approx(0.8)
        assert q["identity_coverage"]["ga4_purchase_coverage"] == pytest.approx(1.0)
        assert q["identity_coverage"]["ga4_revenue_coverage"] == pytest.approx(0.8)
        assert q["identity_coverage"]["gsc_unmatched_product_url_count"] == 1
        assert q["identity_coverage"]["gsc_matched_click_share"] == pytest.approx(0.8)

        # 2. Ambiguous SKU product detail withholds GA4 explicitly with
        # insufficient_evidence_reasons
        dup_perf = (
            await client.get(
                f"/api/v1/intelligence/products/{dup_a_id}/performance",
                params={
                    "source_code": "zoca_woocommerce",
                    "date_from": "2026-11-09",
                    "date_to": "2026-11-10",
                },
            )
        ).json()
        assert dup_perf["ga4"]["availability"]["state"] == "observations_unmatched"
        assert dup_perf["ga4"]["items_viewed"] is None
        assert dup_perf["ga4"]["items_added_to_cart"] is None
        assert dup_perf["ga4"]["items_purchased"] is None
        assert dup_perf["ga4"]["item_revenue"] is None
        assert dup_perf["gsc"]["availability"]["state"] == "no_observations_in_window"
        assert dup_perf["gsc"]["clicks"] is None
        assert dup_perf["gsc"]["impressions"] is None
        assert "SSD480SATA25" in dup_perf["ga4"]["availability"]["note"]
        assert dup_perf["quality"]["ambiguous_identities_present"] is True
        assert any(
            "SSD480SATA25" in r for r in dup_perf["quality"]["insufficient_evidence_reasons"]
        )

        # 3. C1 detail reports display-fallback-only language count and valid purchases
        c1_perf = (
            await client.get(
                f"/api/v1/intelligence/products/{ids['c1']}/performance",
                params={
                    "source_code": "zoca_woocommerce",
                    "date_from": "2026-11-09",
                    "date_to": "2026-11-10",
                },
            )
        ).json()
        assert c1_perf["quality"]["identity_coverage"]["gsc_fallback_only_language_count"] == 1
        assert c1_perf["quality"]["ga4_purchase_tracking_observed"] is True

        # 4. Analytics summary includes per-metric weighted coverages
        asum = (
            await client.get(
                "/api/v1/analytics/summary",
                params={
                    "property_code": "zoca-ga4",
                    "date_from": "2026-11-09",
                    "date_to": "2026-11-10",
                },
            )
        ).json()
        assert asum["exact_sku_matched_rows"] == 1
        assert asum["distinct_item_ids"] == 3
        assert asum["matched_distinct_item_ids"] == 1
        assert asum["unmatched_distinct_item_ids"] == 1
        assert asum["ambiguous_distinct_item_ids"] == 1
        assert asum["attributed_cart_coverage"] == pytest.approx(0.8)
        assert asum["attributed_purchase_coverage"] == pytest.approx(1.0)
        assert asum["attributed_revenue_coverage"] == pytest.approx(0.8)
    finally:
        await db.dispose()


@pytest.mark.asyncio
async def test_milestone_52a_comparisons_contract_and_isolation(
    client: AsyncClient,
) -> None:
    """Verify product & period comparisons, scoping, isolation, ratios, and quality rules."""
    from sqlalchemy import select as sa_select

    from product_intelligence.domain.analytics import AnalyticsPropertyConfig
    from product_intelligence.infrastructure.db.analytics_repository import (
        SqlAlchemyAnalyticsIngestionRepository,
    )

    db = DatabaseManager(get_settings().database_url)
    try:
        ids = await _seed_unified_fixture(db)
        ing_repo = SqlAlchemyAnalyticsIngestionRepository(db.session_factory)
        await ing_repo.upsert_property(
            AnalyticsPropertyConfig(
                property_code="zoca-ga4",
                display_name="Zoca Preferred GA4",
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
        await ing_repo.upsert_property(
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
        await ing_repo.upsert_property(
            AnalyticsPropertyConfig(
                property_code="zoca-usd",
                display_name="Zoca USD Test",
                time_zone="UTC",
                currency_code="USD",
                eligible_source_codes=("zoca_woocommerce",),
                item_id_strategy="sku_then_external_id",
                source_kind="ga4_data_api",
                ga4_property_id="999000111",
                lifecycle_status="active",
                is_preferred=False,
            )
        )

        now = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)
        oct22 = datetime(2026, 10, 22, 7, 53, tzinfo=UTC)
        async with db.session_factory() as session, session.begin():
            zoca = await session.scalar(
                sa_select(SourceSystemModel).where(SourceSystemModel.code == "zoca_woocommerce")
            )
            gsc_prop = await session.scalar(
                sa_select(GscPropertyModel).where(GscPropertyModel.property_code == "zoca-gsc")
            )
            ga4_pref = await session.scalar(
                sa_select(AnalyticsPropertyModel).where(
                    AnalyticsPropertyModel.property_code == "zoca-ga4"
                )
            )
            ga4_leg = await session.scalar(
                sa_select(AnalyticsPropertyModel).where(
                    AnalyticsPropertyModel.property_code == "zoca-es"
                )
            )
            ga4_usd = await session.scalar(
                sa_select(AnalyticsPropertyModel).where(
                    AnalyticsPropertyModel.property_code == "zoca-usd"
                )
            )
            assert (
                zoca is not None
                and gsc_prop is not None
                and ga4_pref is not None
                and ga4_leg is not None
                and ga4_usd is not None
            )

            # Multi-member canonical group + unconfirmed candidate + duplicate-SKU pair
            c_group = CanonicalProductModel(
                canonical_slug="canon-multi-group",
                title="Multi Member Group Product",
            )
            c_unconf = CanonicalProductModel(
                canonical_slug="canon-unconfirmed-cand",
                title="Unconfirmed Candidate Product",
            )
            c_amb_a = CanonicalProductModel(
                canonical_slug="canon-amb-a",
                title="Amb SSD A",
            )
            c_amb_b = CanonicalProductModel(
                canonical_slug="canon-amb-b",
                title="Amb SSD B",
            )
            session.add_all([c_group, c_unconf, c_amb_a, c_amb_b])
            await session.flush()

            sp_grp_1 = SourceProductModel(
                source_system_id=zoca.id,
                canonical_product_id=c_group.id,
                external_id="90001",
                sku="GRP-SKU-1",
                title="Group Member 1",
                status="publish",
                product_type="simple",
                price_amount=Decimal("100.00"),
                currency="EUR",
                stock_status="instock",
                permalink="https://zoca-local.ddev.site/producto/grp-1/",
                is_active=True,
                content_hash="grp1",
                raw_payload={},
                source_modified_at=oct22,
                last_seen_at=now,
            )
            sp_grp_2 = SourceProductModel(
                source_system_id=zoca.id,
                canonical_product_id=c_group.id,
                external_id="90002",
                sku="GRP-SKU-2",
                title="Group Member 2",
                status="publish",
                product_type="simple",
                price_amount=Decimal("120.00"),
                currency="EUR",
                stock_status="instock",
                permalink="https://zoca-local.ddev.site/producto/grp-2/",
                is_active=True,
                content_hash="grp2",
                raw_payload={},
                source_modified_at=oct22,
                last_seen_at=now,
            )
            sp_unconf = SourceProductModel(
                source_system_id=zoca.id,
                canonical_product_id=c_unconf.id,
                external_id="90003",
                sku="UNCONF-90003",
                title="Unconfirmed Pending Member",
                status="publish",
                product_type="simple",
                price_amount=Decimal("50.00"),
                currency="EUR",
                stock_status="instock",
                permalink="https://zoca-local.ddev.site/producto/unconf-3/",
                is_active=True,
                content_hash="u3",
                raw_payload={},
                source_modified_at=oct22,
                last_seen_at=now,
            )
            sp_amb_a = SourceProductModel(
                source_system_id=zoca.id,
                canonical_product_id=c_amb_a.id,
                external_id="57852",
                sku="SSD480SATA25",
                title="SSD 480 A",
                status="publish",
                product_type="simple",
                price_amount=Decimal("45.00"),
                currency="EUR",
                stock_status="instock",
                permalink="https://zoca-local.ddev.site/producto/ssd-amb-a/",
                is_active=True,
                content_hash="amba",
                raw_payload={},
                source_modified_at=oct22,
                last_seen_at=now,
            )
            sp_amb_b = SourceProductModel(
                source_system_id=zoca.id,
                canonical_product_id=c_amb_b.id,
                external_id="57856",
                sku="SSD480SATA25",
                title="SSD 480 B",
                status="publish",
                product_type="simple",
                price_amount=Decimal("45.00"),
                currency="EUR",
                stock_status="instock",
                permalink="https://zoca-local.ddev.site/producto/ssd-amb-b/",
                is_active=True,
                content_hash="ambb",
                raw_payload={},
                source_modified_at=oct22,
                last_seen_at=now,
            )
            session.add_all([sp_grp_1, sp_grp_2, sp_unconf, sp_amb_a, sp_amb_b])
            await session.flush()

            # Pending candidate between sp_grp_1 and sp_unconf must NOT be merged implicitly
            session.add(
                MatchCandidateModel(
                    left_source_product_id=sp_grp_1.id,
                    right_source_product_id=sp_unconf.id,
                    rule_name="title_similarity",
                    confidence_score=Decimal("0.750"),
                    status="pending",
                    evidence={},
                )
            )

            gsc_run = await session.scalar(
                sa_select(GscImportRunModel).where(GscImportRunModel.gsc_property_id == gsc_prop.id)
            )
            assert gsc_run is not None
            # Previous period GSC (2026-11-07..2026-11-08) for c1 (4 clicks / 100 impr -> CTR 0.04)
            # Current period c1 already has 8 clicks / 80 impr (CTR 0.10, +6.00 pp, +100% rel)
            session.add_all(
                [
                    GscPageDailyFactModel(
                        gsc_property_id=gsc_prop.id,
                        last_import_run_id=gsc_run.id,
                        report_definition="daily_page_web_final_v1",
                        search_type="web",
                        report_date=date(2026, 11, 7),
                        raw_page_url="https://zoca.es/producto/lenovo-m70q-es-13900/",
                        normalized_path="/producto/lenovo-m70q-es-13900/",
                        clicks=4,
                        impressions=100,
                        reported_position=Decimal("8.0000"),
                        position_impressions_sum=Decimal("800.0000"),
                        content_hash=compute_gsc_fact_content_hash(
                            report_date=date(2026, 11, 7),
                            search_type="web",
                            raw_page_url="https://zoca.es/producto/lenovo-m70q-es-13900/",
                            clicks=4,
                            impressions=100,
                            reported_position=Decimal("8.0000"),
                        ),
                    ),
                    GscPageDailyFactModel(
                        gsc_property_id=gsc_prop.id,
                        last_import_run_id=gsc_run.id,
                        report_definition="daily_page_web_final_v1",
                        search_type="web",
                        report_date=date(2026, 11, 9),
                        raw_page_url="https://zoca.es/producto/grp-1/",
                        normalized_path="/producto/grp-1/",
                        clicks=3,
                        impressions=30,
                        reported_position=Decimal("5.0000"),
                        position_impressions_sum=Decimal("150.0000"),
                        content_hash=compute_gsc_fact_content_hash(
                            report_date=date(2026, 11, 9),
                            search_type="web",
                            raw_page_url="https://zoca.es/producto/grp-1/",
                            clicks=3,
                            impressions=30,
                            reported_position=Decimal("5.0000"),
                        ),
                    ),
                    GscPageDailyFactModel(
                        gsc_property_id=gsc_prop.id,
                        last_import_run_id=gsc_run.id,
                        report_definition="daily_page_web_final_v1",
                        search_type="web",
                        report_date=date(2026, 11, 9),
                        raw_page_url="https://zoca.es/producto/grp-2/",
                        normalized_path="/producto/grp-2/",
                        clicks=7,
                        impressions=70,
                        reported_position=Decimal("7.0000"),
                        position_impressions_sum=Decimal("490.0000"),
                        content_hash=compute_gsc_fact_content_hash(
                            report_date=date(2026, 11, 9),
                            search_type="web",
                            raw_page_url="https://zoca.es/producto/grp-2/",
                            clicks=7,
                            impressions=70,
                            reported_position=Decimal("7.0000"),
                        ),
                    ),
                ]
            )

            # Seed GA4 preferred (has purchases), legacy (0 purchases), and USD (currency mismatch)
            r_pref = AnalyticsImportRunModel(
                property_id=ga4_pref.id,
                report_definition="daily_item_performance_v1",
                fixture_name="ga4:100000010",
                currency_code="EUR",
                date_start=date(2026, 11, 7),
                date_end=date(2026, 11, 12),
                status="succeeded",
                records_total=6,
                records_created=6,
                started_at=now,
                finished_at=now,
            )
            r_leg = AnalyticsImportRunModel(
                property_id=ga4_leg.id,
                report_definition="daily_item_performance_v1",
                fixture_name="ga4:100000020",
                currency_code="EUR",
                date_start=date(2026, 11, 9),
                date_end=date(2026, 11, 10),
                status="succeeded",
                records_total=1,
                records_created=1,
                started_at=now,
                finished_at=now,
            )
            r_usd = AnalyticsImportRunModel(
                property_id=ga4_usd.id,
                report_definition="daily_item_performance_v1",
                fixture_name="ga4:999000111",
                currency_code="USD",
                date_start=date(2026, 11, 9),
                date_end=date(2026, 11, 10),
                status="succeeded",
                records_total=1,
                records_created=1,
                started_at=now,
                finished_at=now,
            )
            session.add_all([r_pref, r_leg, r_usd])
            await session.flush()

            session.add_all(
                [
                    # c1 previous period (2026-11-08): 0 purchases observed ->
                    # relative % change must be None
                    Ga4ItemDailyFactModel(
                        property_id=ga4_pref.id,
                        last_import_run_id=r_pref.id,
                        report_definition="daily_item_performance_v1",
                        report_date=date(2026, 11, 8),
                        item_id="LENO01156",
                        item_variant=None,
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=10,
                        items_added_to_cart=1,
                        items_purchased=0,
                        item_revenue=Decimal("0.00"),
                        content_hash=compute_ga4_fact_content_hash(
                            report_date=date(2026, 11, 8),
                            item_id="LENO01156",
                            normalized_item_variant="",
                            currency_code="EUR",
                            items_viewed=10,
                            items_added_to_cart=1,
                            items_purchased=0,
                            item_revenue=Decimal("0.00"),
                        ),
                    ),
                    # c1 current period (2026-11-09): 30 views, 3 purchases, 900 EUR
                    Ga4ItemDailyFactModel(
                        property_id=ga4_pref.id,
                        last_import_run_id=r_pref.id,
                        report_definition="daily_item_performance_v1",
                        report_date=date(2026, 11, 9),
                        item_id="LENO01156",
                        item_variant=None,
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=30,
                        items_added_to_cart=4,
                        items_purchased=3,
                        item_revenue=Decimal("900.00"),
                        content_hash=compute_ga4_fact_content_hash(
                            report_date=date(2026, 11, 9),
                            item_id="LENO01156",
                            normalized_item_variant="",
                            currency_code="EUR",
                            items_viewed=30,
                            items_added_to_cart=4,
                            items_purchased=3,
                            item_revenue=Decimal("900.00"),
                        ),
                    ),
                    # GA4 extends to 2026-11-12 while GSC ends 2026-11-10
                    Ga4ItemDailyFactModel(
                        property_id=ga4_pref.id,
                        last_import_run_id=r_pref.id,
                        report_definition="daily_item_performance_v1",
                        report_date=date(2026, 11, 12),
                        item_id="LENO01156",
                        item_variant=None,
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=5,
                        items_added_to_cart=0,
                        items_purchased=0,
                        item_revenue=Decimal("0.00"),
                        content_hash=compute_ga4_fact_content_hash(
                            report_date=date(2026, 11, 12),
                            item_id="LENO01156",
                            normalized_item_variant="",
                            currency_code="EUR",
                            items_viewed=5,
                            items_added_to_cart=0,
                            items_purchased=0,
                            item_revenue=Decimal("0.00"),
                        ),
                    ),
                    # Group members in preferred GA4
                    Ga4ItemDailyFactModel(
                        property_id=ga4_pref.id,
                        last_import_run_id=r_pref.id,
                        report_definition="daily_item_performance_v1",
                        report_date=date(2026, 11, 9),
                        item_id="GRP-SKU-1",
                        item_variant=None,
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=20,
                        items_added_to_cart=2,
                        items_purchased=1,
                        item_revenue=Decimal("100.00"),
                        content_hash=compute_ga4_fact_content_hash(
                            report_date=date(2026, 11, 9),
                            item_id="GRP-SKU-1",
                            normalized_item_variant="",
                            currency_code="EUR",
                            items_viewed=20,
                            items_added_to_cart=2,
                            items_purchased=1,
                            item_revenue=Decimal("100.00"),
                        ),
                    ),
                    Ga4ItemDailyFactModel(
                        property_id=ga4_pref.id,
                        last_import_run_id=r_pref.id,
                        report_definition="daily_item_performance_v1",
                        report_date=date(2026, 11, 9),
                        item_id="GRP-SKU-2",
                        item_variant=None,
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=40,
                        items_added_to_cart=5,
                        items_purchased=2,
                        item_revenue=Decimal("240.00"),
                        content_hash=compute_ga4_fact_content_hash(
                            report_date=date(2026, 11, 9),
                            item_id="GRP-SKU-2",
                            normalized_item_variant="",
                            currency_code="EUR",
                            items_viewed=40,
                            items_added_to_cart=5,
                            items_purchased=2,
                            item_revenue=Decimal("240.00"),
                        ),
                    ),
                    # Unconfirmed candidate GA4 must stay isolated
                    Ga4ItemDailyFactModel(
                        property_id=ga4_pref.id,
                        last_import_run_id=r_pref.id,
                        report_definition="daily_item_performance_v1",
                        report_date=date(2026, 11, 9),
                        item_id="UNCONF-90003",
                        item_variant=None,
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=500,
                        items_added_to_cart=50,
                        items_purchased=20,
                        item_revenue=Decimal("1000.00"),
                        content_hash=compute_ga4_fact_content_hash(
                            report_date=date(2026, 11, 9),
                            item_id="UNCONF-90003",
                            normalized_item_variant="",
                            currency_code="EUR",
                            items_viewed=500,
                            items_added_to_cart=50,
                            items_purchased=20,
                            item_revenue=Decimal("1000.00"),
                        ),
                    ),
                    # Ambiguous duplicate SKU
                    Ga4ItemDailyFactModel(
                        property_id=ga4_pref.id,
                        last_import_run_id=r_pref.id,
                        report_definition="daily_item_performance_v1",
                        report_date=date(2026, 11, 9),
                        item_id="SSD480SATA25",
                        item_variant=None,
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=15,
                        items_added_to_cart=2,
                        items_purchased=1,
                        item_revenue=Decimal("45.00"),
                        content_hash=compute_ga4_fact_content_hash(
                            report_date=date(2026, 11, 9),
                            item_id="SSD480SATA25",
                            normalized_item_variant="",
                            currency_code="EUR",
                            items_viewed=15,
                            items_added_to_cart=2,
                            items_purchased=1,
                            item_revenue=Decimal("45.00"),
                        ),
                    ),
                    # Legacy GA4 (0 lifetime purchases on property -> views only)
                    Ga4ItemDailyFactModel(
                        property_id=ga4_leg.id,
                        last_import_run_id=r_leg.id,
                        report_definition="daily_item_performance_v1",
                        report_date=date(2026, 11, 9),
                        item_id="LENO01156",
                        item_variant=None,
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=99,
                        items_added_to_cart=7,
                        items_purchased=0,
                        item_revenue=Decimal("0.00"),
                        content_hash=compute_ga4_fact_content_hash(
                            report_date=date(2026, 11, 9),
                            item_id="LENO01156",
                            normalized_item_variant="",
                            currency_code="EUR",
                            items_viewed=99,
                            items_added_to_cart=7,
                            items_purchased=0,
                            item_revenue=Decimal("0.00"),
                        ),
                    ),
                    # USD property for currency incompatibility check
                    Ga4ItemDailyFactModel(
                        property_id=ga4_usd.id,
                        last_import_run_id=r_usd.id,
                        report_definition="daily_item_performance_v1",
                        report_date=date(2026, 11, 9),
                        item_id="LENO01156",
                        item_variant=None,
                        normalized_item_variant="",
                        currency_code="USD",
                        items_viewed=12,
                        items_added_to_cart=1,
                        items_purchased=1,
                        item_revenue=Decimal("420.00"),
                        content_hash=compute_ga4_fact_content_hash(
                            report_date=date(2026, 11, 9),
                            item_id="LENO01156",
                            normalized_item_variant="",
                            currency_code="USD",
                            items_viewed=12,
                            items_added_to_cart=1,
                            items_purchased=1,
                            item_revenue=Decimal("420.00"),
                        ),
                    ),
                ]
            )
            c_group_id = c_group.id
            sp_grp_1_id = sp_grp_1.id
            c_amb_a_id = c_amb_a.id

        # 1. Compare 3 products: [c1, c_group (group scope), c_amb_a] with previous period
        resp1 = await client.post(
            "/api/v1/intelligence/comparisons/products",
            json={
                "source_code": "zoca_woocommerce",
                "gsc_property_code": "zoca-gsc",
                "ga4_property_code": "zoca-ga4",
                "date_from": "2026-11-09",
                "date_to": "2026-11-10",
                "include_previous_period": True,
                "targets": [
                    {"canonical_product_id": ids["c1"]},
                    {"canonical_product_id": c_group_id},
                    {"canonical_product_id": c_amb_a_id},
                ],
            },
        )
        assert resp1.status_code == 200
        d1 = resp1.json()
        assert d1["previous_date_from"] == "2026-11-07"
        assert d1["previous_date_to"] == "2026-11-08"
        assert [p["canonical_product_id"] for p in d1["products"]] == [
            ids["c1"],
            c_group_id,
            c_amb_a_id,
        ]

        # Product 0 (c1): localized WPML translation + display fallback + ratio/pp/zero baseline
        p_c1 = d1["products"][0]
        assert p_c1["genuine_translation_languages"] == ["es", "fr"]
        assert p_c1["fallback_only_languages"] == ["en"]
        assert p_c1["current"]["metrics"]["gsc_clicks"] == 8
        assert p_c1["current"]["metrics"]["gsc_impressions"] == 80
        assert p_c1["current"]["metrics"]["gsc_ctr"] == pytest.approx(0.1)
        assert p_c1["current"]["metrics"]["gsc_avg_position"] == pytest.approx(6.0)
        assert p_c1["current"]["metrics"]["ga4_items_viewed"] == 30
        assert p_c1["current"]["metrics"]["ga4_items_purchased"] == 3

        p_c1_deltas = {d["metric_id"]: d for d in p_c1["period_deltas"]}
        assert p_c1_deltas["gsc_ctr"]["percentage_point_change"] == pytest.approx(6.0)
        assert p_c1_deltas["gsc_ctr"]["relative_change"] == pytest.approx(1.5)
        assert p_c1_deltas["ga4_items_purchased"]["baseline_value"] == 0
        assert p_c1_deltas["ga4_items_purchased"]["absolute_change"] == 3
        assert p_c1_deltas["ga4_items_purchased"]["relative_change"] is None
        assert p_c1_deltas["woo_price"]["comparable"] is False

        # Product 1 (c_group): confirmed canonical group (90001 + 90002), NOT unconf 90003
        p_grp = d1["products"][1]
        assert p_grp["scope_kind"] == "canonical_group"
        assert p_grp["current"]["metrics"]["gsc_clicks"] == 10
        assert p_grp["current"]["metrics"]["gsc_impressions"] == 100
        # Weighted avg pos: (5*30 + 7*70) / 100 = 6.4
        assert p_grp["current"]["metrics"]["gsc_avg_position"] == pytest.approx(6.4)
        assert p_grp["current"]["metrics"]["ga4_items_viewed"] == 60
        assert p_grp["current"]["metrics"]["ga4_items_purchased"] == 3

        # Product 2 (c_amb_a): ambiguous duplicate SKU SSD480SATA25 withheld
        p_amb = d1["products"][2]
        assert p_amb["current"]["ambiguous_sku_withheld"] is True
        assert p_amb["current"]["ga4_availability"]["state"] == "observations_unmatched"
        assert p_amb["current"]["metrics"]["ga4_items_viewed"] is None
        assert p_amb["current"]["metrics"]["ga4_items_purchased"] is None
        # GSC missing rows in window are None, never 0
        assert p_amb["current"]["metrics"]["gsc_clicks"] is None
        assert p_amb["current"]["gsc_availability"]["state"] == "no_observations_in_window"

        # 2. Explicit source_product_id scope narrows c_group to sp_grp_1 only
        resp_scoped = await client.post(
            "/api/v1/intelligence/comparisons/products",
            json={
                "source_code": "zoca_woocommerce",
                "gsc_property_code": "zoca-gsc",
                "ga4_property_code": "zoca-ga4",
                "date_from": "2026-11-09",
                "date_to": "2026-11-10",
                "metric_ids": ["gsc_clicks", "ga4_items_viewed"],
                "targets": [
                    {"canonical_product_id": c_group_id, "source_product_id": sp_grp_1_id},
                    {"canonical_product_id": ids["c1"]},
                ],
            },
        )
        assert resp_scoped.status_code == 200
        d_scoped = resp_scoped.json()
        assert d_scoped["selected_metric_ids"] == ["gsc_clicks", "ga4_items_viewed"]
        assert d_scoped["products"][0]["scope_kind"] == "source_product"
        assert set(d_scoped["products"][0]["current"]["metrics"].keys()) == {
            "gsc_clicks",
            "ga4_items_viewed",
        }
        assert d_scoped["products"][0]["current"]["metrics"]["gsc_clicks"] == 3
        assert d_scoped["products"][0]["current"]["metrics"]["ga4_items_viewed"] == 20

        # 3. Legacy GA4 property isolation & missing purchase instrumentation withholding
        resp_leg = await client.post(
            "/api/v1/intelligence/comparisons/periods",
            json={
                "source_code": "zoca_woocommerce",
                "gsc_property_code": "zoca-gsc",
                "ga4_property_code": "zoca-es",
                "date_from": "2026-11-09",
                "date_to": "2026-11-12",
                "targets": [{"canonical_product_id": ids["c1"]}],
            },
        )
        assert resp_leg.status_code == 200
        d_leg = resp_leg.json()
        # Equal-length 4-day previous period: 2026-11-05..2026-11-08
        assert d_leg["previous_date_from"] == "2026-11-05"
        assert d_leg["previous_date_to"] == "2026-11-08"
        assert d_leg["period_days"] == 4
        # GSC ended 2026-11-10 while zoca-es had imported facts on 2026-11-09 -> overlap 1 day
        cov = d_leg["current_window_coverage"]
        assert cov["gsc"]["uncovered_days"] == 2
        assert cov["overlap_from"] == "2026-11-09"
        assert cov["overlap_to"] == "2026-11-09"

        # Preferred zoca-ga4 extends through 2026-11-12 while GSC stops 2026-11-10 -> 2d overlap
        resp_overlap = await client.post(
            "/api/v1/intelligence/comparisons/periods",
            json={
                "source_code": "zoca_woocommerce",
                "gsc_property_code": "zoca-gsc",
                "ga4_property_code": "zoca-ga4",
                "date_from": "2026-11-09",
                "date_to": "2026-11-12",
                "targets": [{"canonical_product_id": ids["c1"]}],
            },
        )
        assert resp_overlap.status_code == 200
        d_ov = resp_overlap.json()
        assert d_ov["current_window_coverage"]["gsc"]["uncovered_days"] == 2
        assert d_ov["current_window_coverage"]["ga4"]["uncovered_days"] == 0
        assert d_ov["current_window_coverage"]["overlap_from"] == "2026-11-09"
        assert d_ov["current_window_coverage"]["overlap_to"] == "2026-11-10"
        # Legacy zoca-es views isolated (99 vs 30 on preferred), purchase/rev withheld
        leg_cur_metrics = d_leg["products"][0]["current"]["metrics"]
        assert leg_cur_metrics["ga4_items_viewed"] == 99
        assert leg_cur_metrics["ga4_items_purchased"] is None
        assert leg_cur_metrics["ga4_item_revenue"] is None

        # 4. Currency incompatibility (USD vs EUR catalog) withholds revenue and flags quality
        resp_usd = await client.post(
            "/api/v1/intelligence/comparisons/products",
            json={
                "source_code": "zoca_woocommerce",
                "gsc_property_code": "zoca-gsc",
                "ga4_property_code": "zoca-usd",
                "date_from": "2026-11-09",
                "date_to": "2026-11-10",
                "targets": [
                    {"canonical_product_id": ids["c1"]},
                    {"canonical_product_id": c_group_id},
                ],
            },
        )
        assert resp_usd.status_code == 200
        d_usd = resp_usd.json()
        assert d_usd["quality"]["currency_compatible"] is False
        assert d_usd["products"][0]["current"]["metrics"]["ga4_item_revenue"] is None

        # 5. API validation checks
        bad_too_few = await client.post(
            "/api/v1/intelligence/comparisons/products",
            json={
                "source_code": "zoca_woocommerce",
                "date_from": "2026-11-09",
                "date_to": "2026-11-10",
                "targets": [{"canonical_product_id": ids["c1"]}],
            },
        )
        assert bad_too_few.status_code == 422

        bad_dup = await client.post(
            "/api/v1/intelligence/comparisons/products",
            json={
                "source_code": "zoca_woocommerce",
                "date_from": "2026-11-09",
                "date_to": "2026-11-10",
                "targets": [
                    {"canonical_product_id": ids["c1"]},
                    {"canonical_product_id": ids["c1"]},
                ],
            },
        )
        assert bad_dup.status_code == 422

        bad_metric = await client.post(
            "/api/v1/intelligence/comparisons/periods",
            json={
                "source_code": "zoca_woocommerce",
                "date_from": "2026-11-09",
                "date_to": "2026-11-10",
                "metric_ids": ["invented_opportunity_score"],
                "targets": [{"canonical_product_id": ids["c1"]}],
            },
        )
        assert bad_metric.status_code == 422

        bad_dates = await client.post(
            "/api/v1/intelligence/comparisons/periods",
            json={
                "source_code": "zoca_woocommerce",
                "date_from": "2026-11-15",
                "date_to": "2026-11-10",
                "targets": [{"canonical_product_id": ids["c1"]}],
            },
        )
        assert bad_dates.status_code == 422
    finally:
        await db.dispose()


@pytest.mark.asyncio
async def test_milestone_52b_cohort_benchmarks_and_isolation(
    client: AsyncClient,
) -> None:
    """Verify cohort types, multi-category, deduplication, ambiguity, ratios, and isolation."""
    from sqlalchemy import select as sa_select

    from product_intelligence.domain.analytics import AnalyticsPropertyConfig
    from product_intelligence.infrastructure.db.analytics_repository import (
        SqlAlchemyAnalyticsIngestionRepository,
    )

    db = DatabaseManager(get_settings().database_url)
    try:
        ids = await _seed_unified_fixture(db)
        ing_repo = SqlAlchemyAnalyticsIngestionRepository(db.session_factory)
        await ing_repo.upsert_property(
            AnalyticsPropertyConfig(
                property_code="zoca-ga4",
                display_name="Zoca Preferred GA4",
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
        await ing_repo.upsert_property(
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
        await ing_repo.upsert_property(
            AnalyticsPropertyConfig(
                property_code="zoca-usd",
                display_name="Zoca USD",
                time_zone="UTC",
                currency_code="USD",
                eligible_source_codes=("zoca_woocommerce",),
                item_id_strategy="sku_then_external_id",
                source_kind="ga4_data_api",
                ga4_property_id="999111222",
                lifecycle_status="active",
                is_preferred=False,
            )
        )

        now = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)
        oct22 = datetime(2026, 10, 22, 7, 53, tzinfo=UTC)
        async with db.session_factory() as session, session.begin():
            zoca = await session.scalar(
                sa_select(SourceSystemModel).where(SourceSystemModel.code == "zoca_woocommerce")
            )
            gsc_prop = await session.scalar(
                sa_select(GscPropertyModel).where(GscPropertyModel.property_code == "zoca-gsc")
            )
            ga4_pref = await session.scalar(
                sa_select(AnalyticsPropertyModel).where(
                    AnalyticsPropertyModel.property_code == "zoca-ga4"
                )
            )
            ga4_leg = await session.scalar(
                sa_select(AnalyticsPropertyModel).where(
                    AnalyticsPropertyModel.property_code == "zoca-es"
                )
            )
            ga4_usd = await session.scalar(
                sa_select(AnalyticsPropertyModel).where(
                    AnalyticsPropertyModel.property_code == "zoca-usd"
                )
            )
            assert (
                zoca is not None
                and gsc_prop is not None
                and ga4_pref is not None
                and ga4_leg is not None
                and ga4_usd is not None
            )

            # Update c1 to have multi-category raw_payload ('Mini PC' + 'Ordenadores')
            sp_c1 = await session.scalar(
                sa_select(SourceProductModel).where(
                    SourceProductModel.canonical_product_id == ids["c1"],
                    SourceProductModel.source_system_id == zoca.id,
                )
            )
            assert sp_c1 is not None
            sp_c1.raw_payload = {
                "categories": [
                    {"id": 1, "name": "Mini PC", "slug": "mini-pc"},
                    {"id": 2, "name": "Ordenadores", "slug": "ordenadores"},
                ]
            }

            c_peer1 = CanonicalProductModel(canonical_slug="peer-1", title="Peer One")
            c_peer2_dup_canon = CanonicalProductModel(
                canonical_slug="peer-2-dup-canon",
                title="Peer Two Duplicate Canonical",
            )
            c_peer3_nogsc = CanonicalProductModel(
                canonical_slug="peer-3-nogsc",
                title="Peer Three No GSC",
            )
            c_peer4_amb = CanonicalProductModel(
                canonical_slug="peer-4-amb",
                title="Peer Four Ambiguous A",
            )
            c_peer5_amb = CanonicalProductModel(
                canonical_slug="peer-5-amb",
                title="Peer Five Ambiguous B",
            )
            c_unconf = CanonicalProductModel(
                canonical_slug="peer-unconf",
                title="Unconfirmed Pending Peer",
            )
            session.add_all(
                [
                    c_peer1,
                    c_peer2_dup_canon,
                    c_peer3_nogsc,
                    c_peer4_amb,
                    c_peer5_amb,
                    c_unconf,
                ]
            )
            await session.flush()

            ord_cats = {
                "categories": [
                    {"id": 10, "name": "All in one", "slug": "all-in-one"},
                    {"id": 2, "name": "Ordenadores", "slug": "ordenadores"},
                ]
            }

            sp_p1 = SourceProductModel(
                source_system_id=zoca.id,
                canonical_product_id=c_peer1.id,
                external_id="81001",
                sku="PEER-1",
                title="Peer One",
                status="publish",
                product_type="simple",
                price_amount=Decimal("200.00"),
                currency="EUR",
                stock_status="instock",
                stock_quantity=5,
                category_name="Ordenadores",
                permalink="https://zoca-local.ddev.site/producto/peer-1/",
                is_active=True,
                content_hash="p1",
                raw_payload={"categories": [{"id": 2, "name": "Ordenadores"}]},
                source_modified_at=oct22,
                last_seen_at=now,
            )
            # Duplicate canonical group (two source products share c_peer2_dup_canon)
            sp_p2a = SourceProductModel(
                source_system_id=zoca.id,
                canonical_product_id=c_peer2_dup_canon.id,
                external_id="81002",
                sku="PEER-2A",
                title="Peer Two A",
                status="publish",
                product_type="simple",
                price_amount=Decimal("400.00"),
                currency="EUR",
                stock_status="instock",
                stock_quantity=10,
                category_name="All in one",
                permalink="https://zoca-local.ddev.site/producto/peer-2a/",
                is_active=True,
                content_hash="p2a",
                raw_payload=ord_cats,
                source_modified_at=oct22,
                last_seen_at=now,
            )
            sp_p2b = SourceProductModel(
                source_system_id=zoca.id,
                canonical_product_id=c_peer2_dup_canon.id,
                external_id="81003",
                sku="PEER-2B",
                title="Peer Two B",
                status="publish",
                product_type="simple",
                price_amount=Decimal("420.00"),
                currency="EUR",
                stock_status="instock",
                stock_quantity=12,
                category_name="All in one",
                permalink="https://zoca-local.ddev.site/producto/peer-2b/",
                is_active=True,
                content_hash="p2b",
                raw_payload=ord_cats,
                source_modified_at=oct22,
                last_seen_at=now,
            )
            sp_p3 = SourceProductModel(
                source_system_id=zoca.id,
                canonical_product_id=c_peer3_nogsc.id,
                external_id="81004",
                sku="PEER-3",
                title="Peer Three No GSC",
                status="publish",
                product_type="simple",
                price_amount=Decimal("600.00"),
                currency="EUR",
                stock_status="outofstock",
                stock_quantity=None,
                category_name="Ordenadores",
                permalink="https://zoca-local.ddev.site/producto/peer-3/",
                is_active=True,
                content_hash="p3",
                raw_payload={"categories": [{"id": 2, "name": "Ordenadores"}]},
                source_modified_at=oct22,
                last_seen_at=now,
            )
            sp_p4 = SourceProductModel(
                source_system_id=zoca.id,
                canonical_product_id=c_peer4_amb.id,
                external_id="81005",
                sku="SSD480SATA25",
                title="Peer Four Ambig A",
                status="publish",
                product_type="simple",
                price_amount=Decimal("300.00"),
                currency="EUR",
                stock_status="instock",
                stock_quantity=3,
                category_name="Ordenadores",
                permalink="https://zoca-local.ddev.site/producto/peer-4/",
                is_active=True,
                content_hash="p4",
                raw_payload={"categories": [{"id": 2, "name": "Ordenadores"}]},
                source_modified_at=oct22,
                last_seen_at=now,
            )
            sp_p5 = SourceProductModel(
                source_system_id=zoca.id,
                canonical_product_id=c_peer5_amb.id,
                external_id="81006",
                sku="SSD480SATA25",
                title="Peer Five Ambig B",
                status="publish",
                product_type="simple",
                price_amount=Decimal("300.00"),
                currency="EUR",
                stock_status="instock",
                stock_quantity=4,
                category_name="Accesorios",
                permalink="https://zoca-local.ddev.site/producto/peer-5/",
                is_active=True,
                content_hash="p5",
                raw_payload={},
                source_modified_at=oct22,
                last_seen_at=now,
            )
            sp_unconf = SourceProductModel(
                source_system_id=zoca.id,
                canonical_product_id=c_unconf.id,
                external_id="81007",
                sku="UNCONF-PEER",
                title="Unconfirmed Peer",
                status="publish",
                product_type="simple",
                price_amount=Decimal("999.00"),
                currency="EUR",
                stock_status="instock",
                stock_quantity=1,
                category_name="Accesorios",
                permalink="https://zoca-local.ddev.site/producto/unconf-peer/",
                is_active=True,
                content_hash="up",
                raw_payload={},
                source_modified_at=oct22,
                last_seen_at=now,
            )
            session.add_all([sp_p1, sp_p2a, sp_p2b, sp_p3, sp_p4, sp_p5, sp_unconf])
            await session.flush()
            await _sync_fixture_categories(
                session, [sp_c1, sp_p1, sp_p2a, sp_p2b, sp_p3, sp_p4, sp_p5, sp_unconf]
            )

            # Unconfirmed match candidate must NOT be merged into c_peer2_dup_canon
            session.add(
                MatchCandidateModel(
                    left_source_product_id=sp_p2a.id,
                    right_source_product_id=sp_unconf.id,
                    rule_name="sku_norm",
                    confidence_score=Decimal("0.800"),
                    status="pending",
                    evidence={},
                )
            )
            # Translated WPML alias for sp_p1 (must roll up into sp_p1, NOT count as second product)
            session.add(
                SourceProductUrlAliasModel(
                    source_system_id=zoca.id,
                    source_product_id=sp_p1.id,
                    normalized_path="/fr/produit/peer-1-fr/",
                    reference_url="https://zoca.es/fr/produit/peer-1-fr/",
                    language_code="fr",
                    alias_type="wpml_translation",
                    provenance="wpml_trid:900:post:901",
                    verification_method="wpml_trid_db_snapshot",
                    is_active=True,
                )
            )

            gsc_run = await session.scalar(
                sa_select(GscImportRunModel).where(GscImportRunModel.gsc_property_id == gsc_prop.id)
            )
            assert gsc_run is not None
            # GSC rows:
            # - peer-1 ES: 1 click / 10 impr pos=2, peer-1 FR alias: 3 clicks / 90 impr pos=10
            #   -> peer-1 canonical totals: 4 clicks / 100 impr (CTR=0.04, pos=9.2)
            # - peer-2a: 6 clicks / 20 impr pos=4, peer-2b: 0 clicks / 80 impr pos=8
            #   -> peer-2 canonical totals: 6 clicks / 100 impr (CTR=0.06, pos=7.2)
            # - peer-4: 10 clicks / 50 impr pos=5 -> CTR=0.20, pos=5.0
            # Cohort GSC agg: 20 clicks / 250 impr = CTR 0.08
            # (median of product CTRs [0.04, 0.06, 0.20] is 0.06!)
            # Cohort weighted pos: (9.2*100 + 7.2*100 + 5.0*50)/250 = 1890/250 = 7.56
            for url, norm, cl, im, pos in [
                (
                    "https://zoca.es/producto/peer-1/",
                    "/producto/peer-1/",
                    1,
                    10,
                    Decimal("2.0000"),
                ),
                (
                    "https://zoca.es/fr/produit/peer-1-fr/",
                    "/fr/produit/peer-1-fr/",
                    3,
                    90,
                    Decimal("10.0000"),
                ),
                (
                    "https://zoca.es/producto/peer-2a/",
                    "/producto/peer-2a/",
                    6,
                    20,
                    Decimal("4.0000"),
                ),
                (
                    "https://zoca.es/producto/peer-2b/",
                    "/producto/peer-2b/",
                    0,
                    80,
                    Decimal("8.0000"),
                ),
                (
                    "https://zoca.es/producto/peer-4/",
                    "/producto/peer-4/",
                    10,
                    50,
                    Decimal("5.0000"),
                ),
            ]:
                session.add(
                    GscPageDailyFactModel(
                        gsc_property_id=gsc_prop.id,
                        last_import_run_id=gsc_run.id,
                        report_definition="daily_page_web_final_v1",
                        search_type="web",
                        report_date=date(2026, 11, 9),
                        raw_page_url=url,
                        normalized_path=norm,
                        clicks=cl,
                        impressions=im,
                        reported_position=pos,
                        position_impressions_sum=pos * Decimal(im),
                        content_hash=compute_gsc_fact_content_hash(
                            report_date=date(2026, 11, 9),
                            search_type="web",
                            raw_page_url=url,
                            clicks=cl,
                            impressions=im,
                            reported_position=pos,
                        ),
                    )
                )

            r_pref = AnalyticsImportRunModel(
                property_id=ga4_pref.id,
                report_definition="daily_item_performance_v1",
                fixture_name="ga4:100000010",
                currency_code="EUR",
                date_start=date(2026, 11, 9),
                date_end=date(2026, 11, 12),
                status="succeeded",
                records_total=5,
                records_created=5,
                started_at=now,
                finished_at=now,
            )
            r_leg = AnalyticsImportRunModel(
                property_id=ga4_leg.id,
                report_definition="daily_item_performance_v1",
                fixture_name="ga4:100000020",
                currency_code="EUR",
                date_start=date(2026, 11, 9),
                date_end=date(2026, 11, 10),
                status="succeeded",
                records_total=1,
                records_created=1,
                started_at=now,
                finished_at=now,
            )
            r_usd = AnalyticsImportRunModel(
                property_id=ga4_usd.id,
                report_definition="daily_item_performance_v1",
                fixture_name="ga4:999111222",
                currency_code="USD",
                date_start=date(2026, 11, 9),
                date_end=date(2026, 11, 10),
                status="succeeded",
                records_total=1,
                records_created=1,
                started_at=now,
                finished_at=now,
            )
            session.add_all([r_pref, r_leg, r_usd])
            await session.flush()

            for prop_m, run_m, r_dt, iid, cur, v, a, p, rev in [
                (ga4_pref, r_pref, date(2026, 11, 9), "LENO01156", "EUR", 50, 5, 2, "600.00"),
                (ga4_pref, r_pref, date(2026, 11, 9), "PEER-1", "EUR", 10, 1, 0, "0.00"),
                (ga4_pref, r_pref, date(2026, 11, 9), "PEER-2A", "EUR", 30, 3, 1, "400.00"),
                (ga4_pref, r_pref, date(2026, 11, 9), "PEER-2B", "EUR", 20, 2, 1, "420.00"),
                (ga4_pref, r_pref, date(2026, 11, 9), "SSD480SATA25", "EUR", 99, 9, 5, "1500.00"),
                (ga4_pref, r_pref, date(2026, 11, 12), "PEER-1", "EUR", 5, 0, 0, "0.00"),
                (ga4_leg, r_leg, date(2026, 11, 9), "PEER-1", "EUR", 77, 4, 0, "0.00"),
                (ga4_usd, r_usd, date(2026, 11, 9), "PEER-1", "USD", 15, 2, 1, "210.00"),
            ]:
                session.add(
                    Ga4ItemDailyFactModel(
                        property_id=prop_m.id,
                        last_import_run_id=run_m.id,
                        report_definition="daily_item_performance_v1",
                        report_date=r_dt,
                        item_id=iid,
                        item_variant=None,
                        normalized_item_variant="",
                        currency_code=cur,
                        items_viewed=v,
                        items_added_to_cart=a,
                        items_purchased=p,
                        item_revenue=Decimal(rev),
                        content_hash=compute_ga4_fact_content_hash(
                            report_date=r_dt,
                            item_id=iid,
                            normalized_item_variant="",
                            currency_code=cur,
                            items_viewed=v,
                            items_added_to_cart=a,
                            items_purchased=p,
                            item_revenue=Decimal(rev),
                        ),
                    )
                )

            c_p1_id = c_peer1.id
            c_p3_id = c_peer3_nogsc.id

        # 1. Verify product detail exposes all assigned categories for multi-category c1
        det_c1 = (
            await client.get(
                f"/api/v1/intelligence/products/{ids['c1']}",
                params={"source_code": "zoca_woocommerce"},
            )
        ).json()
        assert det_c1["categories"] == ["Mini PC", "Ordenadores"]

        # 2. Multi-category product requires explicit category_name in same_category mode
        r_missing_cat = await client.post(
            "/api/v1/intelligence/comparisons/cohort",
            json={
                "source_code": "zoca_woocommerce",
                "gsc_property_code": "zoca-gsc",
                "ga4_property_code": "zoca-ga4",
                "date_from": "2026-11-09",
                "date_to": "2026-11-10",
                "target": {"canonical_product_id": ids["c1"]},
                "cohort_type": "same_category",
            },
        )
        assert r_missing_cat.status_code == 422
        assert "multiple categories" in r_missing_cat.json()["detail"]

        # 3. Same-category cohort on "Ordenadores" (excludes c1 by default):
        #    Peers = {c_peer1, c_peer2_dup_canon (2 sp deduplicated!), c_peer3_nogsc, c_peer4_amb}
        r_ord = await client.post(
            "/api/v1/intelligence/comparisons/cohort",
            json={
                "source_code": "zoca_woocommerce",
                "gsc_property_code": "zoca-gsc",
                "ga4_property_code": "zoca-ga4",
                "date_from": "2026-11-09",
                "date_to": "2026-11-10",
                "target": {"canonical_product_id": ids["c1"]},
                "cohort_type": "same_category",
                "filters": {"category_name": "Ordenadores"},
                "exclude_target": True,
            },
        )
        assert r_ord.status_code == 200
        d_ord = r_ord.json()
        sel = d_ord["cohort_selection"]
        assert sel["selected_category"] == "Ordenadores"
        assert sel["target_available_categories"] == ["Mini PC", "Ordenadores"]
        assert sel["target_excluded"] is True
        assert sel["eligible_before_exclusion_count"] == 5
        assert sel["eligible_cohort_size"] == 4
        assert sel["canonical_deduplicated_members_removed"] == 1

        agg = d_ord["cohort_aggregates"]
        assert agg["stock_status_counts"] == {"instock": 3, "outofstock": 1}
        # GSC observed: c_peer1 (4c/100i), c_peer2 (6c/100i), c_peer4 (10c/50i); peer3 missing!
        assert agg["gsc_observed_products"] == 3
        assert agg["gsc_clicks"] == 20
        assert agg["gsc_impressions"] == 250
        assert agg["gsc_ctr"] == pytest.approx(0.08)
        assert agg["gsc_avg_position"] == pytest.approx(7.56)
        # GA4 observed: c_peer1 (10v), c_peer2 (50v, 820 EUR);
        # peer4 ambiguous SKU withheld; peer3 missing!
        assert agg["ga4_observed_products"] == 2
        assert agg["ga4_ambiguous_withheld_products"] == 1
        assert agg["ga4_items_viewed"] == 60
        assert agg["ga4_items_purchased"] == 2
        assert Decimal(agg["ga4_item_revenue"]) == Decimal("820.00")

        dists = {d["metric_id"]: d for d in d_ord["distributions"]}
        # Prices: [200, 300, 400, 600] -> never summed! Median=350.00
        assert dists["woo_price"]["cohort_aggregate_value"] is None
        assert Decimal(dists["woo_price"]["median_value"]) == Decimal("350.00")
        # GSC CTR aggregate (0.08) vs median of product CTRs [0.04, 0.06, 0.20] (0.06)
        assert dists["gsc_ctr"]["observed_count"] == 3
        assert dists["gsc_ctr"]["missing_or_unmatched_count"] == 1
        assert dists["gsc_ctr"]["cohort_aggregate_value"] == pytest.approx(0.08)
        assert dists["gsc_ctr"]["median_value"] == pytest.approx(0.06)
        # GA4 viewed: observed=2 (peer1=10, peer2=50), missing=2 (including 1 ambiguous withheld)
        assert dists["ga4_items_viewed"]["observed_count"] == 2
        assert dists["ga4_items_viewed"]["missing_or_unmatched_count"] == 2
        assert dists["ga4_items_viewed"]["ambiguous_withheld_count"] == 1
        assert dists["ga4_items_viewed"]["insufficient_evidence"] is True

        # 4. exclude_target=False includes c1 cleanly in eligible peers (5 peers)
        r_incl = await client.post(
            "/api/v1/intelligence/comparisons/cohort",
            json={
                "source_code": "zoca_woocommerce",
                "gsc_property_code": "zoca-gsc",
                "ga4_property_code": "zoca-ga4",
                "date_from": "2026-11-09",
                "date_to": "2026-11-10",
                "target": {"canonical_product_id": ids["c1"]},
                "cohort_type": "same_category",
                "filters": {"category_name": "Ordenadores"},
                "exclude_target": False,
            },
        )
        assert r_incl.status_code == 200
        assert r_incl.json()["cohort_selection"]["eligible_cohort_size"] == 5
        assert r_incl.json()["cohort_selection"]["target_excluded"] is False

        # 5. Filtered catalog & explicit_products cohort modes
        r_filt = await client.post(
            "/api/v1/intelligence/comparisons/cohort",
            json={
                "source_code": "zoca_woocommerce",
                "gsc_property_code": "zoca-gsc",
                "ga4_property_code": "zoca-ga4",
                "date_from": "2026-11-09",
                "date_to": "2026-11-10",
                "target": {"canonical_product_id": ids["c1"]},
                "cohort_type": "filtered_catalog",
                "filters": {"stock_status": "instock", "min_price": "250.00"},
            },
        )
        assert r_filt.status_code == 200
        # c2 (outofstock), p1 (200), p3 (outofstock) excluded; c1 excluded as target -> 4 peers
        assert r_filt.json()["cohort_selection"]["eligible_cohort_size"] == 4

        r_exp = await client.post(
            "/api/v1/intelligence/comparisons/cohort",
            json={
                "source_code": "zoca_woocommerce",
                "gsc_property_code": "zoca-gsc",
                "ga4_property_code": "zoca-ga4",
                "date_from": "2026-11-09",
                "date_to": "2026-11-10",
                "target": {"canonical_product_id": ids["c1"]},
                "cohort_type": "explicit_products",
                "cohort_targets": [
                    {"canonical_product_id": c_p1_id},
                    {"canonical_product_id": c_p3_id},
                ],
            },
        )
        assert r_exp.status_code == 200
        assert r_exp.json()["cohort_selection"]["eligible_cohort_size"] == 2

        # 6. Legacy GA4 isolation & USD currency withholding + partial GSC window
        r_leg = await client.post(
            "/api/v1/intelligence/comparisons/cohort",
            json={
                "source_code": "zoca_woocommerce",
                "gsc_property_code": "zoca-gsc",
                "ga4_property_code": "zoca-es",
                "date_from": "2026-11-09",
                "date_to": "2026-11-12",
                "target": {"canonical_product_id": ids["c1"]},
                "cohort_type": "explicit_products",
                "cohort_targets": [{"canonical_product_id": c_p1_id}],
            },
        )
        assert r_leg.status_code == 200
        d_leg = r_leg.json()
        assert d_leg["cohort_aggregates"]["ga4_items_viewed"] == 77
        assert d_leg["cohort_aggregates"]["ga4_items_purchased"] is None
        assert d_leg["cohort_aggregates"]["ga4_item_revenue"] is None
        assert d_leg["window_coverage"]["gsc"]["uncovered_days"] == 2

        r_usd = await client.post(
            "/api/v1/intelligence/comparisons/cohort",
            json={
                "source_code": "zoca_woocommerce",
                "gsc_property_code": "zoca-gsc",
                "ga4_property_code": "zoca-usd",
                "date_from": "2026-11-09",
                "date_to": "2026-11-10",
                "target": {"canonical_product_id": ids["c1"]},
                "cohort_type": "explicit_products",
                "cohort_targets": [{"canonical_product_id": c_p1_id}],
            },
        )
        assert r_usd.status_code == 200
        d_usd = r_usd.json()
        assert d_usd["quality"]["currency_compatible"] is False
        assert d_usd["cohort_aggregates"]["ga4_item_revenue"] is None

        # 7. API input validation checks
        bad_exp = await client.post(
            "/api/v1/intelligence/comparisons/cohort",
            json={
                "source_code": "zoca_woocommerce",
                "date_from": "2026-11-09",
                "date_to": "2026-11-10",
                "target": {"canonical_product_id": ids["c1"]},
                "cohort_type": "explicit_products",
                "cohort_targets": [],
            },
        )
        assert bad_exp.status_code == 422

        bad_price = await client.post(
            "/api/v1/intelligence/comparisons/cohort",
            json={
                "source_code": "zoca_woocommerce",
                "date_from": "2026-11-09",
                "date_to": "2026-11-10",
                "target": {"canonical_product_id": ids["c1"]},
                "cohort_type": "filtered_catalog",
                "filters": {"min_price": "500.00", "max_price": "100.00"},
            },
        )
        assert bad_price.status_code == 422

        bad_wrong_cat = await client.post(
            "/api/v1/intelligence/comparisons/cohort",
            json={
                "source_code": "zoca_woocommerce",
                "date_from": "2026-11-09",
                "date_to": "2026-11-10",
                "target": {"canonical_product_id": ids["c1"]},
                "cohort_type": "same_category",
                "filters": {"category_name": "Impresoras"},
            },
        )
        assert bad_wrong_cat.status_code == 422
    finally:
        await db.dispose()


@pytest.mark.asyncio
async def test_normalized_category_identity_isolation_and_small_observed_warnings(
    client: AsyncClient,
) -> None:
    """Distinct categories sharing a display name stay isolated and warn on small observed n."""
    db = DatabaseManager(get_settings().database_url)
    try:
        ids = await _seed_unified_fixture(db)
        now = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)
        async with db.session_factory() as session, session.begin():
            zoca = await session.scalar(
                sa_select(SourceSystemModel).where(SourceSystemModel.code == "zoca_woocommerce")
            )
            assert zoca is not None

            sp_c1 = await session.scalar(
                sa_select(SourceProductModel).where(
                    SourceProductModel.canonical_product_id == ids["c1"],
                    SourceProductModel.source_system_id == zoca.id,
                )
            )
            assert sp_c1 is not None
            sp_c1.category_name = "Ordenadores"
            sp_c1.raw_payload = {
                "categories": [{"id": 2217, "name": "Ordenadores", "slug": "ordenadores-es"}]
            }

            can_main_1 = CanonicalProductModel(canonical_slug="ord-main-1", title="Ord Main 1")
            can_main_2 = CanonicalProductModel(canonical_slug="ord-main-2", title="Ord Main 2")
            can_main_3 = CanonicalProductModel(canonical_slug="ord-main-3", title="Ord Main 3")
            can_tara = CanonicalProductModel(canonical_slug="ord-tara-1", title="Ord Con Taras 1")
            session.add_all([can_main_1, can_main_2, can_main_3, can_tara])
            await session.flush()

            extra_sps: list[SourceProductModel] = []
            for idx, (canon, ext_id, sku, cat_id, cat_slug, price) in enumerate(
                [
                    (can_main_1, "92001", "ORD-M1", 2217, "ordenadores-es", "250.00"),
                    (can_main_2, "92002", "ORD-M2", 2217, "ordenadores-es", "350.00"),
                    (can_main_3, "92003", "ORD-M3", 2217, "ordenadores-es", "450.00"),
                    (can_tara, "92004", "ORD-T1", 2482, "con-taras-ordenadores-es", "99.00"),
                ],
                start=1,
            ):
                sp = SourceProductModel(
                    source_system_id=zoca.id,
                    canonical_product_id=canon.id,
                    external_id=ext_id,
                    sku=sku,
                    title=f"Peer {idx}",
                    status="publish",
                    product_type="simple",
                    price_amount=Decimal(price),
                    currency="EUR",
                    stock_status="instock",
                    stock_quantity=idx,
                    category_name="Ordenadores",
                    permalink=f"https://zoca-local.ddev.site/producto/peer-cat-{idx}/",
                    is_active=True,
                    content_hash=f"ch-{ext_id}",
                    raw_payload={
                        "categories": [
                            {"id": cat_id, "name": "Ordenadores", "slug": cat_slug},
                        ]
                    },
                    last_seen_at=now,
                )
                extra_sps.append(sp)
            session.add_all(extra_sps)
            await session.flush()
            await _sync_fixture_categories(session, [sp_c1, *extra_sps])

        # 1. Context exposes both distinct IDs for 'Ordenadores' cleanly with slugs and counts
        ctx_resp = await client.get(
            "/api/v1/intelligence/context", params={"source_code": "zoca_woocommerce"}
        )
        assert ctx_resp.status_code == 200
        opts = {o["external_category_id"]: o for o in ctx_resp.json()["category_options"]}
        assert opts["2217"]["name"] == "Ordenadores"
        assert opts["2217"]["slug"] == "ordenadores-es"
        assert opts["2217"]["product_count"] == 4
        assert opts["2482"]["name"] == "Ordenadores"
        assert opts["2482"]["slug"] == "con-taras-ordenadores-es"
        assert opts["2482"]["product_count"] == 1

        # 2. Explorer rejects ambiguous display name alone, isolates by external_category_id
        amb_list = await client.get(
            "/api/v1/intelligence/products",
            params={
                "source_code": "zoca_woocommerce",
                "date_from": "2026-11-09",
                "date_to": "2026-11-10",
                "category": "Ordenadores",
            },
        )
        assert amb_list.status_code == 422
        assert "2217" in amb_list.json()["detail"]
        assert "2482" in amb_list.json()["detail"]

        iso_list = await client.get(
            "/api/v1/intelligence/products",
            params={
                "source_code": "zoca_woocommerce",
                "date_from": "2026-11-09",
                "date_to": "2026-11-10",
                "external_category_id": "2217",
            },
        )
        assert iso_list.status_code == 200
        assert iso_list.json()["total"] == 4

        # 3. Cohort rejects ambiguous category_name without external_category_id
        amb_cohort = await client.post(
            "/api/v1/intelligence/comparisons/cohort",
            json={
                "source_code": "zoca_woocommerce",
                "date_from": "2026-11-09",
                "date_to": "2026-11-10",
                "gsc_property_code": "zoca-gsc",
                "target": {"canonical_product_id": ids["c1"]},
                "cohort_type": "same_category",
                "filters": {"category_name": "Ordenadores"},
            },
        )
        assert amb_cohort.status_code == 422

        # 4. Cohort with external_category_id=2217 isolates 3 peers (excluding c1 and 2482)
        #    and surfaces small/zero observed GSC/GA4 sample warning even though eligible=3!
        ok_cohort = await client.post(
            "/api/v1/intelligence/comparisons/cohort",
            json={
                "source_code": "zoca_woocommerce",
                "date_from": "2026-11-09",
                "date_to": "2026-11-10",
                "gsc_property_code": "zoca-gsc",
                "target": {"canonical_product_id": ids["c1"]},
                "cohort_type": "same_category",
                "filters": {"external_category_id": "2217"},
            },
        )
        assert ok_cohort.status_code == 200
        body = ok_cohort.json()
        sel = body["cohort_selection"]
        assert sel["selected_category"] == "Ordenadores"
        assert sel["selected_external_category_id"] == "2217"
        assert sel["selected_category_slug"] == "ordenadores-es"
        assert sel["category_membership_rule"] == "exact_assigned"
        assert sel["eligible_cohort_size"] == 3
        dists = {d["metric_id"]: d for d in body["distributions"]}
        # Only 250, 350, 450 (not 99 Con Taras!) -> median == 350.00
        assert Decimal(str(dists["woo_price"]["median_value"])) == Decimal("350.00")
        assert dists["gsc_clicks"]["observed_count"] == 0
        assert dists["gsc_clicks"]["insufficient_evidence"] is True
        assert any(
            "Small or zero observed peer sample" in msg
            for msg in body["insufficient_evidence_reasons"]
        )
    finally:
        await db.dispose()


@pytest.mark.asyncio
async def test_phase_61b_google_ads_analytical_integration(client: AsyncClient) -> None:
    """Verify full Phase 6.1B Google Ads analytical contract across unified intelligence routes."""
    from product_intelligence.domain.ads import (
        AdsAccountConfig,
        AdsCampaignReportRow,
        AdsProductReportRow,
        compute_ads_campaign_content_hash,
        compute_ads_product_content_hash,
        normalize_ads_feed_label,
        normalize_ads_product_language,
        normalize_ads_sku,
    )
    from product_intelligence.infrastructure.db.ads_repository import (
        SqlAlchemyAdsIngestionRepository,
    )

    db = DatabaseManager(get_settings().database_url)
    try:
        ids = await _seed_unified_fixture(db)
        now = datetime(2026, 11, 12, 10, 0, tzinfo=UTC)

        # Add peers + ambiguous SKU pair + blank-SKU edge product under zoca_woocommerce
        async with db.session_factory() as session, session.begin():
            zoca = await session.scalar(
                sa_select(SourceSystemModel).where(SourceSystemModel.code == "zoca_woocommerce")
            )
            assert zoca is not None

            c_multi = CanonicalProductModel(
                canonical_slug="fuji-server", title="Fujitsu Primer Server"
            )
            c_no_ads = CanonicalProductModel(
                canonical_slug="hp-unadvertised", title="HP Unadvertised Server"
            )
            c_zero_conv = CanonicalProductModel(
                canonical_slug="dell-zero-conv", title="Dell Zero Conv Server"
            )
            c_amb_a = CanonicalProductModel(canonical_slug="amb-ssd-a", title="Kingston SSD A")
            c_amb_b = CanonicalProductModel(canonical_slug="amb-ssd-b", title="Kingston SSD B")
            session.add_all([c_multi, c_no_ads, c_zero_conv, c_amb_a, c_amb_b])
            await session.flush()

            srv_payload = {"categories": [{"id": 2217, "name": "Servers", "slug": "servers"}]}
            extra_sps = [
                SourceProductModel(
                    source_system_id=zoca.id,
                    canonical_product_id=c_multi.id,
                    external_id="5001",
                    sku="FUJI00302",
                    title="Fujitsu Primer Server",
                    status="publish",
                    product_type="simple",
                    price_amount=Decimal("499.00"),
                    currency="EUR",
                    stock_status="instock",
                    stock_quantity=10,
                    is_active=True,
                    content_hash="ads-fuji",
                    raw_payload=srv_payload,
                    last_seen_at=now,
                ),
                SourceProductModel(
                    source_system_id=zoca.id,
                    canonical_product_id=c_no_ads.id,
                    external_id="5002",
                    sku="NOADS999",
                    title="HP Unadvertised Server",
                    status="publish",
                    product_type="simple",
                    price_amount=Decimal("299.00"),
                    currency="EUR",
                    stock_status="instock",
                    stock_quantity=4,
                    is_active=True,
                    content_hash="ads-noads",
                    raw_payload=srv_payload,
                    last_seen_at=now,
                ),
                SourceProductModel(
                    source_system_id=zoca.id,
                    canonical_product_id=c_zero_conv.id,
                    external_id="5003",
                    sku="DELL001",
                    title="Dell Zero Conv Server",
                    status="publish",
                    product_type="simple",
                    price_amount=Decimal("399.00"),
                    currency="EUR",
                    stock_status="instock",
                    stock_quantity=2,
                    is_active=True,
                    content_hash="ads-dell",
                    raw_payload=srv_payload,
                    last_seen_at=now,
                ),
                SourceProductModel(
                    source_system_id=zoca.id,
                    canonical_product_id=c_amb_a.id,
                    external_id="5004",
                    sku="SSD480SATA25",
                    title="Kingston SSD A",
                    status="publish",
                    product_type="simple",
                    price_amount=Decimal("49.00"),
                    currency="EUR",
                    stock_status="instock",
                    is_active=True,
                    content_hash="ads-amba",
                    raw_payload=srv_payload,
                    last_seen_at=now,
                ),
                SourceProductModel(
                    source_system_id=zoca.id,
                    canonical_product_id=c_amb_b.id,
                    external_id="5005",
                    sku="SSD480SATA25",
                    title="Kingston SSD B",
                    status="publish",
                    product_type="simple",
                    price_amount=Decimal("55.00"),
                    currency="EUR",
                    stock_status="instock",
                    is_active=True,
                    content_hash="ads-ambb",
                    raw_payload=srv_payload,
                    last_seen_at=now,
                ),
            ]
            session.add_all(extra_sps)
            await session.flush()

            # Also mark c1 in category 2217 so same-category cohort works cleanly
            c1_sp = await session.scalar(
                sa_select(SourceProductModel).where(
                    SourceProductModel.canonical_product_id == ids["c1"],
                    SourceProductModel.source_system_id == zoca.id,
                )
            )
            assert c1_sp is not None
            c1_sp.raw_payload = srv_payload
            await _sync_fixture_categories(session, [c1_sp, *extra_sps])
            c_multi_id = c_multi.id
            c_no_ads_id = c_no_ads.id
            c_zero_conv_id = c_zero_conv.id
            c_amb_a_id = c_amb_a.id

        ads_repo = SqlAlchemyAdsIngestionRepository(db.session_factory)
        eur_cfg = AdsAccountConfig(
            account_code="zoca-ads",
            customer_id="1234567890",
            display_name="Zoca Google Ads",
            currency_code="EUR",
            time_zone="Europe/Madrid",
            eligible_source_codes=("zoca_woocommerce",),
            merchant_ids=("100000001",),
            is_preferred=True,
        )
        usd_cfg = AdsAccountConfig(
            account_code="zoca-ads-usd",
            customer_id="9241747099",
            display_name="Zoca Google Ads USD",
            currency_code="USD",
            time_zone="Europe/Madrid",
            eligible_source_codes=("zoca_woocommerce",),
            merchant_ids=("100000001",),
            is_preferred=False,
        )
        await ads_repo.upsert_account(eur_cfg)
        await ads_repo.upsert_account(usd_cfg)

        # Persist campaign (PMax + Search) & product facts across 2026-11-08..2026-11-12
        # (Note GSC ended 2026-11-10 in _seed_unified_fixture -> tests mixed coverage window!)
        camp_rows = [
            AdsCampaignReportRow(
                report_date=date(2026, 11, 10),
                campaign_id="1001",
                campaign_name="RDG_PM_Shopping",
                campaign_status="ENABLED",
                advertising_channel_type="PERFORMANCE_MAX",
                impressions=1000,
                clicks=40,
                cost_micros=20_000_000,  # 20.00 EUR
                conversions=Decimal("2.500000"),
                conversions_value=Decimal("60.000000"),
            ),
            AdsCampaignReportRow(
                report_date=date(2026, 11, 11),
                campaign_id="1002",
                campaign_name="RDG_Search",
                campaign_status="ENABLED",
                advertising_channel_type="SEARCH",
                impressions=500,
                clicks=15,
                cost_micros=8_000_000,  # 8.00 EUR residual Search spend
                conversions=Decimal("0.000000"),
                conversions_value=Decimal("0.000000"),
            ),
        ]
        prod_rows = [
            # Multi-feed ES + FR + PT for FUJI00302 across 2026-11-09..2026-11-11
            AdsProductReportRow(
                report_date=date(2026, 11, 9),
                campaign_id="1001",
                campaign_name="RDG_PM_Shopping",
                advertising_channel_type="PERFORMANCE_MAX",
                merchant_id="100000001",
                raw_product_item_id="fuji00302",
                raw_product_language="languageConstants/1003",
                raw_feed_label="ES",
                impressions=200,
                clicks=10,
                cost_micros=4_000_000,  # 4.00 EUR
                conversions=Decimal("1.250000"),
                conversions_value=Decimal("12.000000"),
            ),
            AdsProductReportRow(
                report_date=date(2026, 11, 10),
                campaign_id="1001",
                campaign_name="RDG_PM_Shopping",
                advertising_channel_type="PERFORMANCE_MAX",
                merchant_id="100000001",
                raw_product_item_id="FUJI00302",
                raw_product_language="languageConstants/1002",
                raw_feed_label="FR",
                impressions=100,
                clicks=5,
                cost_micros=2_500_000,  # 2.50 EUR
                conversions=Decimal("0.500000"),
                conversions_value=Decimal("4.500000"),
            ),
            AdsProductReportRow(
                report_date=date(2026, 11, 11),
                campaign_id="1001",
                campaign_name="RDG_PM_Shopping",
                advertising_channel_type="PERFORMANCE_MAX",
                merchant_id="100000001",
                raw_product_item_id="FUJI00302",
                raw_product_language="languageConstants/1014",
                raw_feed_label="PT",
                impressions=100,
                clicks=5,
                # Total FUJI00302: 400 impr, 20 clicks, 10.00 EUR, 1.75 conv, 16.50 val -> 1.65x
                cost_micros=3_500_000,
                conversions=Decimal("0.000000"),
                conversions_value=Decimal("0.000000"),
            ),
            # Prior period slice (2026-11-06..2026-11-08) for FUJI00302
            AdsProductReportRow(
                report_date=date(2026, 11, 7),
                campaign_id="1001",
                campaign_name="RDG_PM_Shopping",
                advertising_channel_type="PERFORMANCE_MAX",
                merchant_id="100000001",
                raw_product_item_id="FUJI00302",
                raw_product_language="languageConstants/1003",
                raw_feed_label="ES",
                impressions=200,
                clicks=10,
                cost_micros=5_000_000,  # 5.00 EUR -> ROAS 2.00
                conversions=Decimal("1.000000"),
                conversions_value=Decimal("10.000000"),
            ),
            # Second matched product (LENO01156 -> c1)
            AdsProductReportRow(
                report_date=date(2026, 11, 10),
                campaign_id="1001",
                campaign_name="RDG_PM_Shopping",
                advertising_channel_type="PERFORMANCE_MAX",
                merchant_id="100000001",
                raw_product_item_id="LENO01156",
                raw_product_language="languageConstants/1003",
                raw_feed_label="ES",
                impressions=300,
                clicks=6,
                cost_micros=3_000_000,  # 3.00 EUR
                conversions=Decimal("0.750000"),
                conversions_value=Decimal("9.000000"),
            ),
            # Third matched product with 0 spend (DELL001 -> tests 0-cost ROAS exclusion!)
            AdsProductReportRow(
                report_date=date(2026, 11, 10),
                campaign_id="1001",
                campaign_name="RDG_PM_Shopping",
                advertising_channel_type="PERFORMANCE_MAX",
                merchant_id="100000001",
                raw_product_item_id="DELL001",
                raw_product_language="languageConstants/1003",
                raw_feed_label="ES",
                impressions=50,
                clicks=0,
                cost_micros=0,
                conversions=Decimal("0.000000"),
                conversions_value=Decimal("0.000000"),
            ),
            # Ambiguous duplicate SKU SSD480SATA25 (must be withheld!)
            AdsProductReportRow(
                report_date=date(2026, 11, 10),
                campaign_id="1001",
                campaign_name="RDG_PM_Shopping",
                advertising_channel_type="PERFORMANCE_MAX",
                merchant_id="100000001",
                raw_product_item_id="SSD480SATA25",
                raw_product_language="languageConstants/1003",
                raw_feed_label="ES",
                impressions=120,
                clicks=4,
                cost_micros=2_000_000,
                conversions=Decimal("0.000000"),
                conversions_value=Decimal("0.000000"),
            ),
            # Unmatched Digalco SKU
            AdsProductReportRow(
                report_date=date(2026, 11, 10),
                campaign_id="1001",
                campaign_name="RDG_PM_Shopping",
                advertising_channel_type="PERFORMANCE_MAX",
                merchant_id="100000001",
                raw_product_item_id="DIGALCO-999",
                raw_product_language="languageConstants/1003",
                raw_feed_label="ES",
                impressions=80,
                clicks=2,
                cost_micros=1_000_000,
                conversions=Decimal("0.000000"),
                conversions_value=Decimal("0.000000"),
            ),
            # Blank product_item_id row
            AdsProductReportRow(
                report_date=date(2026, 11, 10),
                campaign_id="1001",
                campaign_name="RDG_PM_Shopping",
                advertising_channel_type="PERFORMANCE_MAX",
                merchant_id="100000001",
                raw_product_item_id="",
                raw_product_language="",
                raw_feed_label="",
                impressions=25,
                clicks=1,
                cost_micros=500_000,
                conversions=Decimal("0.000000"),
                conversions_value=Decimal("0.000000"),
            ),
        ]

        async with db.session_factory() as session, session.begin():
            eur_acc = await session.scalar(
                sa_select(AdsAccountModel).where(AdsAccountModel.account_code == "zoca-ads")
            )
            usd_acc = await session.scalar(
                sa_select(AdsAccountModel).where(AdsAccountModel.account_code == "zoca-ads-usd")
            )
            assert eur_acc is not None and usd_acc is not None
            run_c = AdsImportRunModel(
                account_id=eur_acc.id,
                report_type="campaign",
                report_definition="daily_campaign_performance_v1",
                date_start=date(2026, 11, 6),
                date_end=date(2026, 11, 11),
                currency_code="EUR",
                status="succeeded",
                records_total=len(camp_rows),
                started_at=now,
                finished_at=now,
            )
            run_p = AdsImportRunModel(
                account_id=eur_acc.id,
                report_type="product",
                report_definition="daily_shopping_performance_v1",
                date_start=date(2026, 11, 6),
                date_end=date(2026, 11, 11),
                currency_code="EUR",
                status="succeeded",
                records_total=len(prod_rows),
                started_at=now,
                finished_at=now,
            )
            run_usd = AdsImportRunModel(
                account_id=usd_acc.id,
                report_type="product",
                report_definition="daily_shopping_performance_v1",
                date_start=date(2026, 11, 9),
                date_end=date(2026, 11, 11),
                currency_code="USD",
                status="succeeded",
                records_total=1,
                started_at=now,
                finished_at=now,
            )
            session.add_all([run_c, run_p, run_usd])
            await session.flush()

            for cr in camp_rows:
                session.add(
                    AdsCampaignDailyFactModel(
                        account_id=eur_acc.id,
                        last_import_run_id=run_c.id,
                        report_definition="daily_campaign_performance_v1",
                        report_date=cr.report_date,
                        campaign_id=cr.campaign_id,
                        campaign_name=cr.campaign_name,
                        campaign_status=cr.campaign_status,
                        advertising_channel_type=cr.advertising_channel_type,
                        currency_code="EUR",
                        impressions=cr.impressions,
                        clicks=cr.clicks,
                        cost_micros=cr.cost_micros,
                        conversions=cr.conversions,
                        conversions_value=cr.conversions_value,
                        content_hash=compute_ads_campaign_content_hash(
                            report_date=cr.report_date,
                            campaign_id=cr.campaign_id,
                            campaign_name=cr.campaign_name,
                            campaign_status=cr.campaign_status,
                            advertising_channel_type=cr.advertising_channel_type,
                            currency_code="EUR",
                            impressions=cr.impressions,
                            clicks=cr.clicks,
                            cost_micros=cr.cost_micros,
                            conversions=cr.conversions,
                            conversions_value=cr.conversions_value,
                        ),
                    )
                )

            for pr in prod_rows:
                _, norm_lang = normalize_ads_product_language(pr.raw_product_language)
                _, norm_lbl = normalize_ads_feed_label(pr.raw_feed_label)
                norm_item = (pr.raw_product_item_id or "").strip()
                session.add(
                    AdsProductDailyFactModel(
                        account_id=eur_acc.id,
                        last_import_run_id=run_p.id,
                        report_definition="daily_shopping_performance_v1",
                        report_date=pr.report_date,
                        campaign_id=pr.campaign_id,
                        campaign_name=pr.campaign_name,
                        advertising_channel_type=pr.advertising_channel_type,
                        merchant_id=pr.merchant_id,
                        product_item_id=norm_item,
                        raw_product_item_id=pr.raw_product_item_id,
                        normalized_sku=normalize_ads_sku(pr.raw_product_item_id),
                        product_language=norm_lang,
                        raw_product_language=pr.raw_product_language,
                        product_feed_label=norm_lbl,
                        raw_feed_label=pr.raw_feed_label,
                        currency_code="EUR",
                        impressions=pr.impressions,
                        clicks=pr.clicks,
                        cost_micros=pr.cost_micros,
                        conversions=pr.conversions,
                        conversions_value=pr.conversions_value,
                        content_hash=compute_ads_product_content_hash(
                            report_date=pr.report_date,
                            campaign_id=pr.campaign_id,
                            campaign_name=pr.campaign_name,
                            advertising_channel_type=pr.advertising_channel_type,
                            merchant_id=pr.merchant_id,
                            product_item_id=norm_item,
                            product_language=norm_lang,
                            product_feed_label=norm_lbl,
                            currency_code="EUR",
                            impressions=pr.impressions,
                            clicks=pr.clicks,
                            cost_micros=pr.cost_micros,
                            conversions=pr.conversions,
                            conversions_value=pr.conversions_value,
                        ),
                    )
                )

            # Single USD product fact to test currency mismatch withholding
            session.add(
                AdsProductDailyFactModel(
                    account_id=usd_acc.id,
                    last_import_run_id=run_usd.id,
                    report_definition="daily_shopping_performance_v1",
                    report_date=date(2026, 11, 10),
                    campaign_id="2001",
                    campaign_name="USD_Camp",
                    advertising_channel_type="PERFORMANCE_MAX",
                    merchant_id="100000001",
                    product_item_id="FUJI00302",
                    raw_product_item_id="FUJI00302",
                    normalized_sku="FUJI00302",
                    product_language="es",
                    raw_product_language="languageConstants/1003",
                    product_feed_label="es",
                    raw_feed_label="ES",
                    currency_code="USD",
                    impressions=100,
                    clicks=5,
                    cost_micros=2_000_000,
                    conversions=Decimal("1.000000"),
                    conversions_value=Decimal("20.000000"),
                    content_hash="usd-hash-1",
                )
            )

        # 1. Context surfaces preferred zoca-ads for zoca_woocommerce, not for demo store
        ctx_zoca = (
            await client.get(
                "/api/v1/intelligence/context", params={"source_code": "zoca_woocommerce"}
            )
        ).json()
        assert [a["property_code"] for a in ctx_zoca["ads_accounts"]] == [
            "zoca-ads",
            "zoca-ads-usd",
        ]
        ctx_demo = (
            await client.get(
                "/api/v1/intelligence/context", params={"source_code": "woocommerce_demo_eu"}
            )
        ).json()
        assert ctx_demo["ads_accounts"] == []

        # 2. /api/v1/ads/summary residual spend & exact totals
        ads_sum = (
            await client.get(
                "/api/v1/ads/summary",
                params={
                    "account_code": "zoca-ads",
                    "date_from": "2026-11-09",
                    "date_to": "2026-11-11",
                },
            )
        ).json()
        assert Decimal(ads_sum["campaign_cost_eur"]) == Decimal("28.000000")
        assert Decimal(ads_sum["product_cost_eur"]) == Decimal("16.500000")
        assert Decimal(ads_sum["residual_campaign_cost_eur"]) == Decimal("11.500000")

        # 3. Unified Explorer sorted by ads_cost desc (2026-11-09..2026-11-11)
        exp = (
            await client.get(
                "/api/v1/intelligence/products",
                params={
                    "source_code": "zoca_woocommerce",
                    "date_from": "2026-11-09",
                    "date_to": "2026-11-11",
                    "sort_by": "ads_cost",
                    "sort_dir": "desc",
                },
            )
        ).json()
        assert exp["ads_availability"]["state"] == "matched_available"
        q_cov = exp["quality"]["identity_coverage"]
        assert q_cov["ads_matched_item_count"] == 3  # FUJI00302, LENO01156, DELL001
        assert q_cov["ads_ambiguous_item_count"] == 1  # SSD480SATA25
        assert q_cov["ads_unmatched_item_count"] == 1  # DIGALCO-999
        assert q_cov["ads_blank_row_count"] == 1
        top_fuji = exp["items"][0]
        assert top_fuji["sku"] == "FUJI00302"
        assert Decimal(top_fuji["ads_cost"]) == Decimal("10.000000")
        assert Decimal(top_fuji["ads_conversions"]) == Decimal("1.750000")
        assert top_fuji["ads_roas"] == pytest.approx(1.65)
        items_by_sku = {i["sku"]: i for i in exp["items"]}
        assert items_by_sku["NOADS999"]["ads_cost"] is None
        assert items_by_sku["NOADS999"]["ads_availability"] == "no_observations_in_window"
        amb_rows = [i for i in exp["items"] if i["sku"] == "SSD480SATA25"]
        assert len(amb_rows) == 2
        assert all(
            r["ads_cost"] is None and r["ads_availability"] == "observations_unmatched"
            for r in amb_rows
        )

        # 4. Product Detail for multi-feed FUJI00302 & ambiguous SSD480SATA25
        perf_fuji = (
            await client.get(
                f"/api/v1/intelligence/products/{c_multi_id}/performance",
                params={
                    "source_code": "zoca_woocommerce",
                    "date_from": "2026-11-09",
                    "date_to": "2026-11-11",
                },
            )
        ).json()
        assert Decimal(perf_fuji["ads"]["cost"]) == Decimal("10.000000")
        assert len(perf_fuji["ads"]["feed_breakdown"]) == 3  # es, fr, pt
        assert len(perf_fuji["ads"]["daily_trend"]) == 3

        perf_ssd = (
            await client.get(
                f"/api/v1/intelligence/products/{c_amb_a_id}/performance",
                params={
                    "source_code": "zoca_woocommerce",
                    "date_from": "2026-11-09",
                    "date_to": "2026-11-11",
                },
            )
        ).json()
        assert perf_ssd["ads"]["availability"]["state"] == "observations_unmatched"
        assert perf_ssd["ads"]["ambiguous_skus"] == ["SSD480SATA25"]
        assert perf_ssd["ads"]["impressions"] is None
        assert perf_ssd["ads"]["clicks"] is None
        assert perf_ssd["ads"]["cost"] is None
        assert perf_ssd["ads"]["conversions"] is None
        assert perf_ssd["ads"]["conversion_value"] is None

        # Unadvertised product (NOADS999) also keeps Ads metrics None (missing != zero)
        perf_no_ads = (
            await client.get(
                f"/api/v1/intelligence/products/{c_no_ads_id}/performance",
                params={
                    "source_code": "zoca_woocommerce",
                    "date_from": "2026-11-09",
                    "date_to": "2026-11-11",
                },
            )
        ).json()
        assert perf_no_ads["ads"]["availability"]["state"] == "no_observations_in_window"
        assert perf_no_ads["ads"]["impressions"] is None
        assert perf_no_ads["ads"]["cost"] is None

        # Genuinely observed 0-spend product (DELL001) preserves numeric 0 / 0.000000
        perf_zero_spend = (
            await client.get(
                f"/api/v1/intelligence/products/{c_zero_conv_id}/performance",
                params={
                    "source_code": "zoca_woocommerce",
                    "date_from": "2026-11-09",
                    "date_to": "2026-11-11",
                },
            )
        ).json()
        assert perf_zero_spend["ads"]["availability"]["state"] == "matched_available"
        assert perf_zero_spend["ads"]["impressions"] == 50
        assert perf_zero_spend["ads"]["clicks"] == 0
        assert Decimal(perf_zero_spend["ads"]["cost"]) == Decimal("0.000000")
        assert perf_zero_spend["ads"]["roas"] is None

        # 5. Cross-store & currency mismatch isolation
        assert (
            await client.get(
                "/api/v1/intelligence/products",
                params={
                    "source_code": "woocommerce_demo_eu",
                    "ads_account_code": "zoca-ads",
                    "date_from": "2026-11-09",
                    "date_to": "2026-11-11",
                },
            )
        ).status_code == 422
        usd_perf = (
            await client.get(
                f"/api/v1/intelligence/products/{c_multi_id}/performance",
                params={
                    "source_code": "zoca_woocommerce",
                    "ads_account_code": "zoca-ads-usd",
                    "date_from": "2026-11-09",
                    "date_to": "2026-11-11",
                },
            )
        ).json()
        assert usd_perf["quality"]["ads_currency_compatible"] is False
        assert usd_perf["ads"]["impressions"] == 100
        assert usd_perf["ads"]["cost"] is None
        assert usd_perf["ads"]["conversion_value"] is None
        assert usd_perf["ads"]["cpc"] is None
        assert usd_perf["ads"]["roas"] is None

        # 6. Product comparison + previous period + ambiguous withholding
        cmp_body = (
            await client.post(
                "/api/v1/intelligence/comparisons/products",
                json={
                    "source_code": "zoca_woocommerce",
                    "ads_account_code": "zoca-ads",
                    "date_from": "2026-11-09",
                    "date_to": "2026-11-11",
                    "include_previous_period": True,
                    "targets": [
                        {"canonical_product_id": c_multi_id},
                        {"canonical_product_id": c_amb_a_id},
                        {"canonical_product_id": c_no_ads_id},
                    ],
                },
            )
        ).json()
        p_fuji = cmp_body["products"][0]
        assert Decimal(p_fuji["current"]["metrics"]["ads_cost"]) == Decimal("10.000000")
        assert Decimal(p_fuji["previous"]["metrics"]["ads_cost"]) == Decimal("5.000000")
        d_by_id = {d["metric_id"]: d for d in p_fuji["period_deltas"]}
        assert Decimal(d_by_id["ads_cost"]["absolute_change"]) == Decimal("5.000000")
        assert d_by_id["ads_ctr"]["percentage_point_change"] is not None
        assert d_by_id["ads_cpc"]["percentage_point_change"] is None
        assert d_by_id["ads_roas"]["percentage_point_change"] is None
        assert cmp_body["products"][1]["current"]["ads_ambiguous_sku_withheld"] is True
        assert cmp_body["products"][1]["current"]["metrics"]["ads_cost"] is None
        assert cmp_body["products"][2]["current"]["metrics"]["ads_cost"] is None

        # 7. Cohort comparison: observed-only denominators, 0-cost ROAS exclusion, ambig withheld
        coh_body = (
            await client.post(
                "/api/v1/intelligence/comparisons/cohort",
                json={
                    "source_code": "zoca_woocommerce",
                    "ads_account_code": "zoca-ads",
                    "date_from": "2026-11-09",
                    "date_to": "2026-11-11",
                    "target": {"canonical_product_id": c_multi_id},
                    "cohort_type": "same_category",
                    "filters": {"external_category_id": "2217"},
                    "exclude_target": True,
                },
            )
        ).json()
        agg = coh_body["cohort_aggregates"]
        assert agg["ads_observed_products"] == 2  # LENO01156 + DELL001 (0-cost)
        assert agg["ads_ambiguous_withheld_products"] == 2  # SSD480SATA25 x 2
        assert Decimal(agg["ads_cost"]) == Decimal("3.000000")
        assert agg["ads_roas"] == pytest.approx(3.0)  # 9.00 / 3.00
        dists = {d["metric_id"]: d for d in coh_body["distributions"]}
        assert dists["ads_impressions"]["observed_count"] == 2
        assert dists["ads_cost"]["observed_count"] == 2
        assert dists["ads_cost"]["ambiguous_withheld_count"] == 2
        # DELL001 has cost_micros=0 so ads_roas observed_count is ONLY 1 (LENO01156)!
        assert dists["ads_roas"]["observed_count"] == 1
        assert c_zero_conv_id is not None
    finally:
        await db.dispose()


@pytest.mark.asyncio
async def test_phase_62a_null_zero_ambiguity_and_currency_consistency(
    client: AsyncClient,
) -> None:
    """Verify null vs zero vs ambiguity semantics across Explorer, Detail, and Compare."""
    from product_intelligence.domain.ads import (
        AdsAccountConfig,
        AdsProductReportRow,
        compute_ads_product_content_hash,
        normalize_ads_feed_label,
        normalize_ads_product_language,
        normalize_ads_sku,
    )
    from product_intelligence.domain.analytics import (
        AnalyticsPropertyConfig,
        compute_ga4_fact_content_hash,
    )
    from product_intelligence.infrastructure.db.ads_repository import (
        SqlAlchemyAdsIngestionRepository,
    )
    from product_intelligence.infrastructure.db.analytics_repository import (
        SqlAlchemyAnalyticsIngestionRepository,
    )

    db = DatabaseManager(get_settings().database_url)
    try:
        ids = await _seed_unified_fixture(db)
        now = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)

        async with db.session_factory() as session, session.begin():
            zoca = await session.scalar(
                sa_select(SourceSystemModel).where(SourceSystemModel.code == "zoca_woocommerce")
            )
            assert zoca is not None

            c_amb_a = CanonicalProductModel(canonical_slug="p62a-ssd-a", title="SSD 480 A")
            c_amb_b = CanonicalProductModel(canonical_slug="p62a-ssd-b", title="SSD 480 B")
            c_zero_p = CanonicalProductModel(canonical_slug="p62a-zero-p", title="Quiet Product")
            session.add_all([c_amb_a, c_amb_b, c_zero_p])
            await session.flush()

            session.add_all(
                [
                    SourceProductModel(
                        source_system_id=zoca.id,
                        canonical_product_id=c_amb_a.id,
                        external_id="6201",
                        sku="SSD480SATA25",
                        title="SSD 480 A",
                        status="publish",
                        product_type="simple",
                        price_amount=Decimal("55.00"),
                        currency="EUR",
                        stock_status="outofstock",
                        is_active=True,
                        content_hash="p62a-ssda",
                        raw_payload={},
                        last_seen_at=now,
                    ),
                    SourceProductModel(
                        source_system_id=zoca.id,
                        canonical_product_id=c_amb_b.id,
                        external_id="6202",
                        sku="SSD480SATA25",
                        title="SSD 480 B",
                        status="publish",
                        product_type="simple",
                        price_amount=Decimal("64.00"),
                        currency="EUR",
                        stock_status="instock",
                        is_active=True,
                        content_hash="p62a-ssdb",
                        raw_payload={},
                        last_seen_at=now,
                    ),
                    SourceProductModel(
                        source_system_id=zoca.id,
                        canonical_product_id=c_zero_p.id,
                        external_id="6203",
                        sku="QUIET001",
                        title="Quiet Product",
                        status="publish",
                        product_type="simple",
                        price_amount=Decimal("120.00"),
                        currency="EUR",
                        stock_status="instock",
                        is_active=True,
                        content_hash="p62a-quiet",
                        raw_payload={},
                        last_seen_at=now,
                    ),
                ]
            )
            await session.flush()
            amb_a_id, amb_b_id, quiet_id = c_amb_a.id, c_amb_b.id, c_zero_p.id

        # Register preferred active zoca-ga4, legacy uninstrumented zoca-es, and USD GA4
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
                display_name="Zoca Legacy",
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
        await ga4_repo.upsert_property(
            AnalyticsPropertyConfig(
                property_code="zoca-usd",
                display_name="Zoca USD",
                time_zone="America/New_York",
                currency_code="USD",
                eligible_source_codes=("zoca_woocommerce",),
                item_id_strategy="sku_then_external_id",
                source_kind="ga4_data_api",
                ga4_property_id="999111222",
                lifecycle_status="active",
                is_preferred=False,
            )
        )

        ads_repo = SqlAlchemyAdsIngestionRepository(db.session_factory)
        await ads_repo.upsert_account(
            AdsAccountConfig(
                account_code="zoca-ads-usd",
                customer_id="9241747099",
                display_name="Zoca Ads USD",
                currency_code="USD",
                time_zone="Europe/Madrid",
                eligible_source_codes=("zoca_woocommerce",),
                merchant_ids=("100000001",),
                is_preferred=True,
            )
        )

        async with db.session_factory() as session, session.begin():
            p_act = await session.scalar(
                sa_select(AnalyticsPropertyModel).where(
                    AnalyticsPropertyModel.property_code == "zoca-ga4"
                )
            )
            p_leg = await session.scalar(
                sa_select(AnalyticsPropertyModel).where(
                    AnalyticsPropertyModel.property_code == "zoca-es"
                )
            )
            p_usd = await session.scalar(
                sa_select(AnalyticsPropertyModel).where(
                    AnalyticsPropertyModel.property_code == "zoca-usd"
                )
            )
            ads_usd = await session.scalar(
                sa_select(AdsAccountModel).where(AdsAccountModel.account_code == "zoca-ads-usd")
            )
            assert p_act is not None and p_leg is not None and p_usd is not None
            assert ads_usd is not None

            r_act = AnalyticsImportRunModel(
                property_id=p_act.id,
                report_definition="daily_item_performance_v1",
                fixture_name="ga4:100000010",
                currency_code="EUR",
                date_start=date(2026, 11, 9),
                date_end=date(2026, 11, 12),
                status="succeeded",
                records_total=4,
                started_at=now,
                finished_at=now,
            )
            r_leg = AnalyticsImportRunModel(
                property_id=p_leg.id,
                report_definition="daily_item_performance_v1",
                fixture_name="ga4:100000020",
                currency_code="EUR",
                date_start=date(2026, 11, 9),
                date_end=date(2026, 11, 10),
                status="succeeded",
                records_total=2,
                started_at=now,
                finished_at=now,
            )
            r_usd = AnalyticsImportRunModel(
                property_id=p_usd.id,
                report_definition="daily_item_performance_v1",
                fixture_name="ga4:999111222",
                currency_code="USD",
                date_start=date(2026, 11, 9),
                date_end=date(2026, 11, 10),
                status="succeeded",
                records_total=1,
                started_at=now,
                finished_at=now,
            )
            r_ads = AdsImportRunModel(
                account_id=ads_usd.id,
                report_type="product",
                report_definition="daily_shopping_performance_v1",
                date_start=date(2026, 11, 9),
                date_end=date(2026, 11, 10),
                currency_code="USD",
                status="succeeded",
                records_total=2,
                started_at=now,
                finished_at=now,
            )
            session.add_all([r_act, r_leg, r_usd, r_ads])
            await session.flush()

            # zoca-ga4 has purchases on 2026-11-09 (LENO01156), proving instrumentation,
            # while 2026-11-12 has ONLY QUIET001 with 0 purchases (must be observed_zero!).
            for prop_m, run_m, r_dt, iid, cur, v, a, p, rev in [
                (p_act, r_act, date(2026, 11, 9), "LENO01156", "EUR", 30, 3, 2, "600.00"),
                (p_act, r_act, date(2026, 11, 9), "SSD480SATA25", "EUR", 45, 5, 1, "64.00"),
                (p_act, r_act, date(2026, 11, 12), "QUIET001", "EUR", 12, 1, 0, "0.00"),
                (p_leg, r_leg, date(2026, 11, 9), "LENO01156", "EUR", 50, 4, 0, "0.00"),
                (p_leg, r_leg, date(2026, 11, 9), "SSD480SATA25", "EUR", 20, 2, 0, "0.00"),
                (p_usd, r_usd, date(2026, 11, 9), "LENO01156", "USD", 18, 2, 1, "210.00"),
            ]:
                session.add(
                    Ga4ItemDailyFactModel(
                        property_id=prop_m.id,
                        last_import_run_id=run_m.id,
                        report_definition="daily_item_performance_v1",
                        report_date=r_dt,
                        item_id=iid,
                        item_variant=None,
                        normalized_item_variant="",
                        currency_code=cur,
                        items_viewed=v,
                        items_added_to_cart=a,
                        items_purchased=p,
                        item_revenue=Decimal(rev),
                        content_hash=compute_ga4_fact_content_hash(
                            report_date=r_dt,
                            item_id=iid,
                            normalized_item_variant="",
                            currency_code=cur,
                            items_viewed=v,
                            items_added_to_cart=a,
                            items_purchased=p,
                            item_revenue=Decimal(rev),
                        ),
                    )
                )

            for pr in [
                AdsProductReportRow(
                    report_date=date(2026, 11, 9),
                    campaign_id="2001",
                    campaign_name="USD_Camp",
                    advertising_channel_type="PERFORMANCE_MAX",
                    merchant_id="100000001",
                    raw_product_item_id="LENO01156",
                    raw_product_language="languageConstants/1003",
                    raw_feed_label="ES",
                    impressions=100,
                    clicks=5,
                    cost_micros=2_000_000,
                    conversions=Decimal("1.000000"),
                    conversions_value=Decimal("20.000000"),
                ),
                AdsProductReportRow(
                    report_date=date(2026, 11, 9),
                    campaign_id="2001",
                    campaign_name="USD_Camp",
                    advertising_channel_type="PERFORMANCE_MAX",
                    merchant_id="100000001",
                    raw_product_item_id="SSD480SATA25",
                    raw_product_language="languageConstants/1003",
                    raw_feed_label="ES",
                    impressions=80,
                    clicks=3,
                    cost_micros=1_500_000,
                    conversions=Decimal("0.000000"),
                    conversions_value=Decimal("0.000000"),
                ),
            ]:
                _, norm_lang = normalize_ads_product_language(pr.raw_product_language)
                _, norm_lbl = normalize_ads_feed_label(pr.raw_feed_label)
                norm_item = (pr.raw_product_item_id or "").strip()
                session.add(
                    AdsProductDailyFactModel(
                        account_id=ads_usd.id,
                        last_import_run_id=r_ads.id,
                        report_definition="daily_shopping_performance_v1",
                        report_date=pr.report_date,
                        campaign_id=pr.campaign_id,
                        campaign_name=pr.campaign_name,
                        advertising_channel_type=pr.advertising_channel_type,
                        merchant_id=pr.merchant_id,
                        product_item_id=norm_item,
                        raw_product_item_id=pr.raw_product_item_id,
                        normalized_sku=normalize_ads_sku(pr.raw_product_item_id),
                        product_language=norm_lang,
                        raw_product_language=pr.raw_product_language,
                        product_feed_label=norm_lbl,
                        raw_feed_label=pr.raw_feed_label,
                        currency_code="USD",
                        impressions=pr.impressions,
                        clicks=pr.clicks,
                        cost_micros=pr.cost_micros,
                        conversions=pr.conversions,
                        conversions_value=pr.conversions_value,
                        content_hash=compute_ads_product_content_hash(
                            report_date=pr.report_date,
                            campaign_id=pr.campaign_id,
                            campaign_name=pr.campaign_name,
                            advertising_channel_type=pr.advertising_channel_type,
                            merchant_id=pr.merchant_id,
                            product_item_id=norm_item,
                            product_language=norm_lang,
                            product_feed_label=norm_lbl,
                            currency_code="USD",
                            impressions=pr.impressions,
                            clicks=pr.clicks,
                            cost_micros=pr.cost_micros,
                            conversions=pr.conversions,
                            conversions_value=pr.conversions_value,
                        ),
                    )
                )

        # A1. Explorer: SSD480SATA25 must report observations_unmatched
        #     (NOT no_observations_in_window) for BOTH GA4 and Ads;
        #     QUIET001 has no_observations_in_window on 2026-11-09..10.
        exp_amb = (
            await client.get(
                "/api/v1/intelligence/products",
                params={
                    "source_code": "zoca_woocommerce",
                    "ga4_property_code": "zoca-ga4",
                    "ads_account_code": "zoca-ads-usd",
                    "date_from": "2026-11-09",
                    "date_to": "2026-11-10",
                },
            )
        ).json()
        by_cid = {r["canonical_product_id"]: r for r in exp_amb["items"]}
        for cid in (amb_a_id, amb_b_id):
            assert by_cid[cid]["ga4_availability"] == "observations_unmatched"
            assert by_cid[cid]["ga4_items_viewed"] is None
            assert by_cid[cid]["ga4_items_purchased"] is None
            assert by_cid[cid]["ga4_item_revenue"] is None
            assert by_cid[cid]["ads_availability"] == "observations_unmatched"
            assert by_cid[cid]["ads_cost"] is None
        assert by_cid[quiet_id]["ga4_availability"] == "no_observations_in_window"
        assert by_cid[quiet_id]["ga4_items_viewed"] is None
        assert by_cid[quiet_id]["ads_availability"] == "no_observations_in_window"
        # Explorer withholds USD monetary metrics while preserving nonmonetary counts
        assert by_cid[ids["c1"]]["ads_impressions"] == 100
        assert by_cid[ids["c1"]]["ads_clicks"] == 5
        assert by_cid[ids["c1"]]["ads_cost"] is None
        assert by_cid[ids["c1"]]["ads_conversion_value"] is None
        assert by_cid[ids["c1"]]["ads_roas"] is None

        # A1 + A2. USD GA4 in Explorer & Detail withholds item_revenue
        #          while preserving views/purchases.
        exp_usd = (
            await client.get(
                "/api/v1/intelligence/products",
                params={
                    "source_code": "zoca_woocommerce",
                    "ga4_property_code": "zoca-usd",
                    "date_from": "2026-11-09",
                    "date_to": "2026-11-10",
                },
            )
        ).json()
        c1_usd = next(r for r in exp_usd["items"] if r["canonical_product_id"] == ids["c1"])
        assert c1_usd["ga4_items_viewed"] == 18
        assert c1_usd["ga4_items_purchased"] == 1
        assert c1_usd["ga4_item_revenue"] is None

        # A2. Valid instrumented zero purchases on quiet day (2026-11-12..2026-11-12)
        #     zoca-ga4 has lifetime purchases > 0, so 0 purchases on 2026-11-12 is observed_zero!
        quiet_exp = (
            await client.get(
                "/api/v1/intelligence/products",
                params={
                    "source_code": "zoca_woocommerce",
                    "ga4_property_code": "zoca-ga4",
                    "date_from": "2026-11-12",
                    "date_to": "2026-11-12",
                },
            )
        ).json()
        assert quiet_exp["quality"]["ga4_purchase_tracking_observed"] is True
        q_row = next(r for r in quiet_exp["items"] if r["canonical_product_id"] == quiet_id)
        assert q_row["ga4_items_viewed"] == 12
        assert q_row["ga4_items_purchased"] == 0
        assert Decimal(q_row["ga4_item_revenue"]) == Decimal("0.00")

        quiet_perf = (
            await client.get(
                f"/api/v1/intelligence/products/{quiet_id}/performance",
                params={
                    "source_code": "zoca_woocommerce",
                    "ga4_property_code": "zoca-ga4",
                    "date_from": "2026-11-12",
                    "date_to": "2026-11-12",
                },
            )
        ).json()
        assert quiet_perf["quality"]["ga4_purchase_tracking_observed"] is True
        assert quiet_perf["ga4"]["items_viewed"] == 12
        assert quiet_perf["ga4"]["items_purchased"] == 0
        assert Decimal(quiet_perf["ga4"]["item_revenue"]) == Decimal("0.00")
        assert quiet_perf["ga4"]["daily_trend"][0]["items_purchased"] == 0
        assert Decimal(quiet_perf["ga4"]["daily_trend"][0]["item_revenue"]) == Decimal("0.00")

        # A2. Legacy uninstrumented zoca-es detail withholds purchases & revenue
        #     (including daily_trend).
        leg_perf = (
            await client.get(
                f"/api/v1/intelligence/products/{ids['c1']}/performance",
                params={
                    "source_code": "zoca_woocommerce",
                    "ga4_property_code": "zoca-es",
                    "date_from": "2026-11-09",
                    "date_to": "2026-11-10",
                },
            )
        ).json()
        assert leg_perf["quality"]["ga4_purchase_tracking_observed"] is False
        assert leg_perf["ga4"]["items_viewed"] == 50
        assert leg_perf["ga4"]["items_purchased"] is None
        assert leg_perf["ga4"]["item_revenue"] is None
        assert leg_perf["ga4"]["daily_trend"][0]["items_purchased"] is None
        assert leg_perf["ga4"]["daily_trend"][0]["item_revenue"] is None

        # A3. Comparison Ads daily_trend withholds cost & conversion_value
        #     when currency incompatible.
        cmp_usd = (
            await client.post(
                "/api/v1/intelligence/comparisons/products",
                json={
                    "source_code": "zoca_woocommerce",
                    "ads_account_code": "zoca-ads-usd",
                    "ga4_property_code": "zoca-usd",
                    "date_from": "2026-11-09",
                    "date_to": "2026-11-10",
                    "targets": [
                        {"canonical_product_id": ids["c1"]},
                        {"canonical_product_id": amb_a_id},
                    ],
                },
            )
        ).json()
        assert cmp_usd["quality"]["ads_currency_compatible"] is False
        c1_slice = cmp_usd["products"][0]["current"]
        assert c1_slice["metrics"]["ads_impressions"] == 100
        assert c1_slice["metrics"]["ads_clicks"] == 5
        assert Decimal(str(c1_slice["metrics"]["ads_conversions"])) == Decimal("1.000000")
        assert c1_slice["metrics"]["ads_cost"] is None
        assert c1_slice["metrics"]["ads_conversion_value"] is None
        assert len(c1_slice["ads_daily_trend"]) == 1
        assert c1_slice["ads_daily_trend"][0]["impressions"] == 100
        assert c1_slice["ads_daily_trend"][0]["clicks"] == 5
        assert c1_slice["ads_daily_trend"][0]["cost"] is None
        assert c1_slice["ads_daily_trend"][0]["conversion_value"] is None
        # Ambiguous product in comparison stays withheld
        amb_slice = cmp_usd["products"][1]["current"]
        assert amb_slice["ads_ambiguous_sku_withheld"] is True
        assert amb_slice["ads_daily_trend"] == []

        # 2H.1: Product Explorer assortment scopes, composable metric filters, GA4 sorting & 422s
        # Currency-mismatched Ads account (zoca-ads-usd): ads_clicks is observed, ads_cost withheld.
        exp_ads_clicks = await client.get(
            "/api/v1/intelligence/products",
            params=[
                ("source_code", "zoca_woocommerce"),
                ("ga4_property_code", "zoca-ga4"),
                ("ads_account_code", "zoca-ads-usd"),
                ("date_from", "2026-11-09"),
                ("date_to", "2026-11-10"),
                ("assortment_scope", "observed_in_period"),
                ("metric_filter", "ads_clicks:gte:5"),
                ("sort_by", "ga4_items_added_to_cart"),
                ("sort_dir", "desc"),
            ],
        )
        assert exp_ads_clicks.status_code == 200
        exp_payload = exp_ads_clicks.json()
        assert exp_payload["total"] >= 1
        assert "ga4_items_added_to_cart" in exp_payload["items"][0]

        # Currency-withheld Ads cost must NOT match numeric lower bound
        exp_withheld_cost = await client.get(
            "/api/v1/intelligence/products",
            params=[
                ("source_code", "zoca_woocommerce"),
                ("ga4_property_code", "zoca-ga4"),
                ("ads_account_code", "zoca-ads-usd"),
                ("date_from", "2026-11-09"),
                ("date_to", "2026-11-10"),
                ("metric_filter", "ads_cost:gte:0"),
            ],
        )
        assert exp_withheld_cost.status_code == 200
        assert exp_withheld_cost.json()["total"] == 0

        # Invalid metric name and contradictory range return HTTP 422
        bad_metric = await client.get(
            "/api/v1/intelligence/products",
            params={
                "source_code": "zoca_woocommerce",
                "date_from": "2026-11-09",
                "date_to": "2026-11-10",
                "metric_filter": "ads_cpa:lte:10",
            },
        )
        assert bad_metric.status_code == 422

        bad_range = await client.get(
            "/api/v1/intelligence/products",
            params=[
                ("source_code", "zoca_woocommerce"),
                ("date_from", "2026-11-09"),
                ("date_to", "2026-11-10"),
                ("metric_filter", "woo_price:gte:300"),
                ("metric_filter", "woo_price:lte:100"),
            ],
        )
        assert bad_range.status_code == 422
    finally:
        await db.dispose()
