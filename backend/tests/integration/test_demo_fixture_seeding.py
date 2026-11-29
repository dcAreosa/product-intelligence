"""Integration tests verifying the offline synthetic demo seeder and analytical contracts."""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select

from product_intelligence.infrastructure.config import get_settings
from product_intelligence.infrastructure.db.demo_seeder import (
    DEMO_STORE_EU_CODE,
    DEMO_STORE_US_CODE,
    seed_offline_demo_dataset,
)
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
    ReconciliationDecisionModel,
    SourceCategoryModel,
    SourceProductCategoryModel,
    SourceProductIdentifierHistoryModel,
    SourceProductModel,
    SourceProductUrlAliasModel,
    SourceSystemModel,
)
from product_intelligence.infrastructure.db.session import DatabaseManager
from product_intelligence.main import create_app


async def _reset_all_tables(db: DatabaseManager) -> None:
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
            ReconciliationDecisionModel,
            MatchCandidateModel,
            SourceProductCategoryModel,
            SourceProductUrlAliasModel,
            SourceProductIdentifierHistoryModel,
            SourceProductModel,
            SourceCategoryModel,
            LocalizationSyncRunModel,
            IngestionRunModel,
            CanonicalProductModel,
            SourceSystemModel,
        ):
            await session.execute(delete(model))


@pytest.mark.asyncio
async def test_offline_demo_seeder_is_idempotent_and_preserves_other_sources() -> None:
    db = DatabaseManager(get_settings().database_url)
    try:
        await _reset_all_tables(db)
        async with db.session_factory() as session, session.begin():
            other_source = SourceSystemModel(
                code="external_preserved_store",
                name="Preserved Non-Demo Store",
                source_type="woocommerce",
            )
            session.add(other_source)

        first = await seed_offline_demo_dataset(db.session_factory)
        second = await seed_offline_demo_dataset(db.session_factory)
        assert first == second
        assert first.sources == 2
        assert first.products == 9
        assert first.categories == 5
        assert first.url_aliases == 6
        assert first.identifier_history_rows == 11
        assert first.match_candidates == 1

        async with db.session_factory() as session:
            preserved = await session.scalar(
                select(SourceSystemModel.code).where(
                    SourceSystemModel.code == "external_preserved_store"
                )
            )
            assert preserved == "external_preserved_store"
            total_products = await session.scalar(select(func.count(SourceProductModel.id)))
            assert total_products == 9
    finally:
        await db.dispose()


@pytest.mark.asyncio
async def test_offline_demo_dataset_exercises_intelligence_edge_cases() -> None:
    db = DatabaseManager(get_settings().database_url)
    try:
        await _reset_all_tables(db)
        await seed_offline_demo_dataset(db.session_factory)

        async with db.session_factory() as session:
            products = {
                row.external_id: row
                for row in (await session.scalars(select(SourceProductModel))).all()
            }
            conflict_rows = list(
                await session.scalars(
                    select(SourceProductIdentifierHistoryModel).where(
                        SourceProductIdentifierHistoryModel.source_product_id == products["9007"].id
                    )
                )
            )
            assert any(row.conflict_status == "multi_product_collision" for row in conflict_rows)

        pro1_eu_cid = products["9001"].canonical_product_id
        pro2_eu_cid = products["9002"].canonical_product_id
        zero_cid = products["9003"].canonical_product_id
        nosku_cid = products["9004"].canonical_product_id
        ssd_a_cid = products["9005"].canonical_product_id
        curr_legacy_cid = products["9008"].canonical_product_id
        us_pro1_cid = products["9501"].canonical_product_id

        app = create_app()
        async with app.router.lifespan_context(app):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://testserver") as client:
                # 1. Context check: multi-store and category ID disambiguation ("Storage" x2)
                ctx_resp = await client.get(
                    "/api/v1/intelligence/context",
                    params={"source_code": DEMO_STORE_EU_CODE},
                )
                assert ctx_resp.status_code == 200
                ctx = ctx_resp.json()
                assert {s["code"] for s in ctx["sources"]} >= {
                    DEMO_STORE_EU_CODE,
                    DEMO_STORE_US_CODE,
                }
                storage_entries = [c for c in ctx["category_options"] if c["name"] == "Storage"]
                assert len(storage_entries) == 2
                assert {c["external_category_id"] for c in storage_entries} == {
                    "cat-eu-storage-sas",
                    "cat-eu-storage-nvme",
                }

                # 2. Explorer check for EU store
                list_resp = await client.get(
                    "/api/v1/intelligence/products",
                    params={
                        "source_code": DEMO_STORE_EU_CODE,
                        "date_from": "2026-10-19",
                        "date_to": "2026-11-22",
                        "page_size": 25,
                    },
                )
                assert list_resp.status_code == 200
                list_payload = list_resp.json()
                assert list_payload["total"] == 8
                items_by_cid = {
                    item["canonical_product_id"]: item for item in list_payload["items"]
                }
                assert items_by_cid[pro1_eu_cid]["gsc_clicks"] == 90
                assert items_by_cid[pro1_eu_cid]["ga4_items_purchased"] == 6
                assert items_by_cid[pro1_eu_cid]["ads_cost"] == "45.000000"
                assert items_by_cid[zero_cid]["gsc_clicks"] is None
                assert items_by_cid[zero_cid]["ga4_items_purchased"] is None
                assert items_by_cid[nosku_cid]["sku"] is None
                # Ambiguous SKU "SSD" must never receive double-counted metrics
                assert items_by_cid[ssd_a_cid]["ga4_items_purchased"] is None
                assert items_by_cid[ssd_a_cid]["ads_cost"] is None
                # Incompatible legacy USD property must not leak into EU EUR totals
                assert items_by_cid[curr_legacy_cid]["ga4_items_purchased"] is None

                # 3. Product detail: localized URLs + wpml_display_fallback
                detail_pro1 = (
                    await client.get(
                        f"/api/v1/intelligence/products/{pro1_eu_cid}",
                        params={"source_code": DEMO_STORE_EU_CODE},
                    )
                ).json()
                langs = {u["language_code"]: u for u in detail_pro1["localized_urls"]}
                assert {"es", "en", "fr", "pt-pt", "de"}.issubset(langs.keys())
                assert langs["de"]["match_kind"] == "wpml_display_fallback"

                # 4. Product detail performance ambiguity marker
                perf_ssd = (
                    await client.get(
                        f"/api/v1/intelligence/products/{ssd_a_cid}/performance",
                        params={
                            "source_code": DEMO_STORE_EU_CODE,
                            "date_from": "2026-10-19",
                            "date_to": "2026-11-22",
                        },
                    )
                ).json()
                assert perf_ssd["ga4"]["items_purchased"] is None
                assert perf_ssd["ga4"]["availability"]["state"] == "observations_unmatched"
                assert perf_ssd["ads"]["cost"] is None
                assert perf_ssd["ads"]["ambiguous_skus"] == ["SSD"]

                # 5. Comparison: valid EU peers succeed; cross-store EU vs US fails cleanly
                cmp_ok = await client.post(
                    "/api/v1/intelligence/comparisons/products",
                    json={
                        "source_code": DEMO_STORE_EU_CODE,
                        "targets": [
                            {"canonical_product_id": pro1_eu_cid},
                            {"canonical_product_id": pro2_eu_cid},
                        ],
                        "date_from": "2026-10-19",
                        "date_to": "2026-11-22",
                    },
                )
                assert cmp_ok.status_code == 200
                cmp_cross = await client.post(
                    "/api/v1/intelligence/comparisons/products",
                    json={
                        "source_code": DEMO_STORE_EU_CODE,
                        "targets": [
                            {"canonical_product_id": pro1_eu_cid},
                            {"canonical_product_id": us_pro1_cid},
                        ],
                        "date_from": "2026-10-19",
                        "date_to": "2026-11-22",
                    },
                )
                assert cmp_cross.status_code in (400, 404, 422)

                # 6. Cohort check on same_category + disambiguated Storage category ID
                cohort_resp = await client.post(
                    "/api/v1/intelligence/comparisons/cohort",
                    json={
                        "source_code": DEMO_STORE_EU_CODE,
                        "target": {"canonical_product_id": pro1_eu_cid},
                        "cohort_type": "same_category",
                        "filters": {"external_category_id": "cat-eu-laptops"},
                        "exclude_target": False,
                        "date_from": "2026-10-19",
                        "date_to": "2026-11-22",
                    },
                )
                assert cohort_resp.status_code == 200
                assert cohort_resp.json()["cohort_selection"]["eligible_cohort_size"] == 2

                storage_cohort = await client.post(
                    "/api/v1/intelligence/comparisons/cohort",
                    json={
                        "source_code": DEMO_STORE_EU_CODE,
                        "target": {"canonical_product_id": pro1_eu_cid},
                        "cohort_type": "same_category",
                        "filters": {"external_category_id": "cat-eu-storage-sas"},
                        "exclude_target": False,
                        "date_from": "2026-10-19",
                        "date_to": "2026-11-22",
                    },
                )
                assert storage_cohort.status_code == 200
                assert (
                    storage_cohort.json()["cohort_selection"]["selected_external_category_id"]
                    == "cat-eu-storage-sas"
                )
                assert storage_cohort.json()["cohort_selection"]["eligible_cohort_size"] == 2

                # 7. Ads residual check: campaign 70.00 - product 70.00?
                # Wait: campaign=70.00 (DEMO-PRO-001=45.00 + SSD=12.00 + UNMATCHED=13.00),
                # while attributed-to-unique-product is 45.00 EUR, unattributed residual >= 0.00!
                ads_summary = (
                    await client.get(
                        "/api/v1/ads/summary",
                        params={
                            "account_code": "demo-ads-eu",
                            "date_from": "2026-10-19",
                            "date_to": "2026-11-22",
                        },
                    )
                ).json()
                assert ads_summary["currency_code"] == "EUR"
                assert ads_summary["campaign_cost_eur"] == "90.000000"
                assert ads_summary["product_cost_eur"] == "70.000000"
                assert ads_summary["residual_campaign_cost_eur"] == "20.000000"
                assert ads_summary["identity_coverage"]["exact_matched_ids"] == 1
                assert ads_summary["identity_coverage"]["ambiguous_ids"] == 1
                assert ads_summary["identity_coverage"]["unmatched_ids"] == 1
                assert ads_summary["identity_coverage"]["matched_cost_eur"] == "45.000000"

                # 8. Reconciliation summary & pending candidate
                recon_summary = (await client.get("/api/v1/reconciliation/summary")).json()
                assert recon_summary["pending_candidates"] == 1
    finally:
        await db.dispose()
