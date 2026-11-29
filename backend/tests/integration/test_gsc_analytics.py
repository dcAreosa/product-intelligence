"""PostgreSQL integration tests for GSC sync, WPML aliases, attribution, and API endpoints."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import delete

from product_intelligence.application.gsc_sync import (
    GscAliasImportService,
    GscReportSyncService,
)
from product_intelligence.domain.gsc import (
    GscConflictError,
    GscDataState,
    GscPropertyConfig,
    GscReportRowInput,
    GscSearchAnalyticsClient,
    GscSearchAnalyticsPage,
    GscSearchType,
    GscValidationError,
    SourceProductUrlAliasInput,
)
from product_intelligence.infrastructure.config import get_settings
from product_intelligence.infrastructure.db.gsc_repository import SqlAlchemyGscIngestionRepository
from product_intelligence.infrastructure.db.models import (
    CanonicalProductModel,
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


class _FakeGscClient(GscSearchAnalyticsClient):
    def __init__(self, pages: dict[int, GscSearchAnalyticsPage]) -> None:
        self._pages = pages
        self.calls: list[int] = []

    async def query_search_analytics_page(
        self,
        *,
        site_url: str,
        date_start: date,
        date_end: date,
        dimensions: Sequence[str],
        search_type: GscSearchType,
        data_state: GscDataState,
        aggregation_type: str,
        row_limit: int,
        start_row: int,
    ) -> GscSearchAnalyticsPage:
        self.calls.append(start_row)
        return self._pages.get(
            start_row,
            GscSearchAnalyticsPage(rows=(), response_aggregation_type="byPage"),
        )


async def _seed_catalog_and_clean_gsc(db_manager: DatabaseManager) -> tuple[int, int]:
    async with db_manager.session_factory() as session, session.begin():
        for model in (
            GscPageDailyFactModel,
            GscImportRunModel,
            GscPropertyModel,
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
        other_src = SourceSystemModel(
            code="digalco_woocommerce",
            name="Digalco WooCommerce",
            source_type="woocommerce_rest",
        )
        session.add_all([zoca_src, other_src])
        await session.flush()

        c1 = CanonicalProductModel(canonical_slug="hp-elitedesk-800", title="HP EliteDesk 800 G4")
        c2 = CanonicalProductModel(canonical_slug="lenovo-m70q", title="Lenovo M70Q Gen 3")
        session.add_all([c1, c2])
        await session.flush()

        sp1 = SourceProductModel(
            source_system_id=zoca_src.id,
            canonical_product_id=c1.id,
            external_id="138050",
            sku="HP03051",
            language_code="es",
            title="HP EliteDesk 800 G4",
            status="publish",
            product_type="simple",
            currency="EUR",
            stock_status="instock",
            permalink="https://zoca-local.ddev.site/producto/hp-elitedesk-800-g4-es-13851/",
            is_active=True,
            content_hash="h1",
            raw_payload={},
        )
        sp2 = SourceProductModel(
            source_system_id=zoca_src.id,
            canonical_product_id=c2.id,
            external_id="139000",
            sku="LENO01156",
            language_code="es",
            title="Lenovo M70Q Gen 3",
            status="publish",
            product_type="simple",
            currency="EUR",
            stock_status="instock",
            permalink="https://zoca-local.ddev.site/producto/lenovo-m70q-es-13900/",
            is_active=True,
            content_hash="h2",
            raw_payload={},
        )
        # Other store product with same path to verify property/source isolation
        sp_other = SourceProductModel(
            source_system_id=other_src.id,
            canonical_product_id=c1.id,
            external_id="999",
            sku="DIG999",
            language_code="es",
            title="Digalco Item",
            status="publish",
            product_type="simple",
            currency="EUR",
            stock_status="instock",
            permalink="https://digalco.com/producto/hp-elitedesk-800-g4-es-13851/",
            is_active=True,
            content_hash="h3",
            raw_payload={},
        )
        session.add_all([sp1, sp2, sp_other])
        await session.flush()
        return c1.id, c2.id


@pytest.mark.asyncio
async def test_gsc_pagination_idempotency_restatement_and_api_contract(
    client: AsyncClient,
) -> None:
    db_manager = DatabaseManager(get_settings().database_url)
    try:
        c1_id, _ = await _seed_catalog_and_clean_gsc(db_manager)
        repo = SqlAlchemyGscIngestionRepository(db_manager.session_factory)

        # Register WPML translation alias for c1
        alias_svc = GscAliasImportService(repo)
        created_aliases, updated_aliases = await alias_svc.import_aliases(
            source_code="zoca_woocommerce",
            aliases=[
                SourceProductUrlAliasInput(
                    source_code="zoca_woocommerce",
                    source_product_external_id="138050",
                    normalized_path="/fr/produit/hp-elitedesk-800-g4-fr-13851/",
                    reference_url="https://zoca.es/fr/produit/hp-elitedesk-800-g4-fr-13851/",
                    language_code="fr",
                    alias_type="wpml_translation",
                    provenance="wpml_trid:46217:post:138064",
                )
            ],
        )
        assert (created_aliases, updated_aliases) == (1, 0)

        # Reject conflicting alias for same path -> different product
        with pytest.raises(GscConflictError):
            await alias_svc.import_aliases(
                source_code="zoca_woocommerce",
                aliases=[
                    SourceProductUrlAliasInput(
                        source_code="zoca_woocommerce",
                        source_product_external_id="139000",
                        normalized_path="/fr/produit/hp-elitedesk-800-g4-fr-13851/",
                        reference_url="https://zoca.es/fr/produit/hp-elitedesk-800-g4-fr-13851/",
                        language_code="fr",
                        alias_type="wpml_translation",
                        provenance="wpml_trid:999:post:999",
                    )
                ],
            )

        prop_cfg = GscPropertyConfig(
            property_code="zoca-gsc",
            display_name="Zoca Search Console",
            site_url="https://zoca.es/",
            canonical_hosts=("zoca.es", "www.zoca.es"),
            snapshot_hosts=("zoca-local.ddev.site",),
            eligible_source_codes=("zoca_woocommerce",),
        )

        # Multi-page sync with row_limit=2
        fake_client = _FakeGscClient(
            pages={
                0: GscSearchAnalyticsPage(
                    rows=(
                        GscReportRowInput(
                            report_date=date(2026, 11, 9),
                            raw_page_url="https://zoca.es/producto/hp-elitedesk-800-g4-es-13851/",
                            clicks=4,
                            impressions=100,
                            reported_position=Decimal("4.0000"),
                        ),
                        GscReportRowInput(
                            report_date=date(2026, 11, 9),
                            raw_page_url="https://zoca.es/fr/produit/hp-elitedesk-800-g4-fr-13851/",
                            clicks=6,
                            impressions=100,
                            reported_position=Decimal("8.0000"),
                        ),
                    ),
                    response_aggregation_type="byPage",
                ),
                2: GscSearchAnalyticsPage(
                    rows=(
                        GscReportRowInput(
                            report_date=date(2026, 11, 10),
                            raw_page_url="https://zoca.es/ordenadores/mini-pc/",
                            clicks=10,
                            impressions=200,
                            reported_position=Decimal("6.0000"),
                        ),
                    ),
                    response_aggregation_type="byPage",
                ),
            }
        )
        sync_svc = GscReportSyncService(client=fake_client, ingestion_repository=repo)
        res1 = await sync_svc.sync_report(
            prop_cfg,
            date_start=date(2026, 11, 9),
            date_end=date(2026, 11, 10),
            row_limit=2,
        )
        assert fake_client.calls == [0, 2]
        assert res1.import_summary.records_created == 3

        # Idempotent re-sync -> 3 unchanged
        res2 = await sync_svc.sync_report(
            prop_cfg,
            date_start=date(2026, 11, 9),
            date_end=date(2026, 11, 10),
            row_limit=2,
        )
        assert res2.import_summary.records_unchanged == 3
        assert res2.import_summary.records_created == 0

        # Incomplete pagination (max_pages=1 when page 1 is full) -> fails without wiping data
        with pytest.raises(GscValidationError, match="Incomplete GSC pagination"):
            await sync_svc.sync_report(
                prop_cfg,
                date_start=date(2026, 11, 9),
                date_end=date(2026, 11, 10),
                row_limit=2,
                max_pages=1,
            )

        # Restatement: row 1 metrics change, row 3 removed
        restated_client = _FakeGscClient(
            pages={
                0: GscSearchAnalyticsPage(
                    rows=(
                        GscReportRowInput(
                            report_date=date(2026, 11, 9),
                            raw_page_url="https://zoca.es/producto/hp-elitedesk-800-g4-es-13851/",
                            clicks=5,
                            impressions=100,
                            reported_position=Decimal("4.0000"),
                        ),
                        GscReportRowInput(
                            report_date=date(2026, 11, 9),
                            raw_page_url="https://zoca.es/fr/produit/hp-elitedesk-800-g4-fr-13851/",
                            clicks=6,
                            impressions=100,
                            reported_position=Decimal("8.0000"),
                        ),
                    ),
                    response_aggregation_type="byPage",
                ),
            }
        )
        res3 = await GscReportSyncService(
            client=restated_client, ingestion_repository=repo
        ).sync_report(
            prop_cfg,
            date_start=date(2026, 11, 9),
            date_end=date(2026, 11, 10),
            row_limit=5,
        )
        assert res3.import_summary.records_updated == 1
        assert res3.import_summary.records_unchanged == 1
        assert res3.import_summary.records_removed == 1

        # Verify API endpoints
        props_resp = await client.get("/api/v1/gsc/properties")
        assert props_resp.status_code == 200
        assert props_resp.json()[0]["property_code"] == "zoca-gsc"

        summary_resp = await client.get(
            "/api/v1/gsc/summary",
            params={
                "property_code": "zoca-gsc",
                "date_from": "2026-11-09",
                "date_to": "2026-11-10",
            },
        )
        assert summary_resp.status_code == 200
        summary_data = summary_resp.json()
        assert summary_data["total_clicks"] == 11
        assert summary_data["total_impressions"] == 200
        assert summary_data["ctr"] == pytest.approx(11 / 200)
        assert summary_data["avg_position"] == pytest.approx(6.0)
        assert summary_data["matched_clicks"] == 11

        # Product aggregation combines es + fr without double counting
        prods_resp = await client.get(
            "/api/v1/gsc/products",
            params={
                "property_code": "zoca-gsc",
                "date_from": "2026-11-09",
                "date_to": "2026-11-10",
            },
        )
        assert prods_resp.status_code == 200
        prods_data = prods_resp.json()
        assert prods_data["total"] == 1
        assert prods_data["items"][0]["canonical_product_id"] == c1_id
        assert prods_data["items"][0]["clicks"] == 11
        assert prods_data["items"][0]["impressions"] == 200
        assert prods_data["items"][0]["avg_position"] == pytest.approx(6.0)
        assert sorted(prods_data["items"][0]["matched_languages"]) == ["es", "fr"]

        pages_resp = await client.get(
            "/api/v1/gsc/pages",
            params={
                "property_code": "zoca-gsc",
                "date_from": "2026-11-09",
                "date_to": "2026-11-10",
                "classification": "matched_product",
            },
        )
        assert pages_resp.status_code == 200
        assert pages_resp.json()["total"] == 2

        imports_resp = await client.get("/api/v1/gsc/imports", params={"property_code": "zoca-gsc"})
        assert imports_resp.status_code == 200
        assert len(imports_resp.json()) == 4  # 3 succeeded + 1 failed

        # Property isolation & date validation
        not_found = await client.get(
            "/api/v1/gsc/summary",
            params={"property_code": "unknown", "date_from": "2026-11-09", "date_to": "2026-11-10"},
        )
        assert not_found.status_code == 404

        bad_dates = await client.get(
            "/api/v1/gsc/summary",
            params={
                "property_code": "zoca-gsc",
                "date_from": "2026-11-12",
                "date_to": "2026-11-10",
            },
        )
        assert bad_dates.status_code == 422
    finally:
        await db_manager.dispose()
