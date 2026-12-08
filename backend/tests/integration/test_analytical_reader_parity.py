"""Regression tests for SQL-aggregated GSC and GA4 analytical readers (Iteration 2G.1)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import delete, select

from product_intelligence.application.analytics_queries import AnalyticsQueryService
from product_intelligence.application.gsc_queries import GscQueryService
from product_intelligence.domain.analytics import ACTIVE_GA4_REPORT_DEFINITION
from product_intelligence.domain.auth import AnalyticalAuthorizationError, PrincipalContext
from product_intelligence.domain.gsc import (
    ACTIVE_GSC_REPORT_DEFINITION,
    GSC_SEARCH_TYPE_WEB,
    compute_ctr,
    compute_weighted_position,
)
from product_intelligence.infrastructure.config import get_settings
from product_intelligence.infrastructure.db.analytics_repository import (
    SqlAlchemyAnalyticsQueryRepository,
)
from product_intelligence.infrastructure.db.gsc_repository import SqlAlchemyGscQueryRepository
from product_intelligence.infrastructure.db.intelligence.ga4_reader import (
    SqlAlchemyGa4IntelligenceReader,
)
from product_intelligence.infrastructure.db.intelligence.read_session import (
    SqlAlchemyAnalyticalReadScope,
)
from product_intelligence.infrastructure.db.models import (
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


async def _clean_tables(db: DatabaseManager) -> None:
    async with db.session_factory() as session, session.begin():
        for model in (
            Ga4ItemDailyFactModel,
            AnalyticsImportRunModel,
            AnalyticsPropertyModel,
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


@pytest.mark.asyncio
async def test_gsc_sql_aggregated_readers_preserve_semantics_and_auth() -> None:
    """Verify SQL-aggregated GSC summary, products, and pages match raw fact semantics."""
    settings = get_settings()
    db = DatabaseManager(settings.database_url)
    try:
        await _clean_tables(db)
        now = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)

        async with db.session_factory() as session, session.begin():
            src_a = SourceSystemModel(code="store_a", name="Store A", source_type="woocommerce")
            src_b = SourceSystemModel(code="store_b", name="Store B", source_type="woocommerce")
            session.add_all([src_a, src_b])
            await session.flush()

            cp1 = CanonicalProductModel(canonical_slug="alpha-laptop", title="Alpha Laptop")
            cp2 = CanonicalProductModel(canonical_slug="beta-tablet", title="Beta Tablet")
            cp3 = CanonicalProductModel(canonical_slug="store-b-monitor", title="Store B Monitor")
            session.add_all([cp1, cp2, cp3])
            await session.flush()

            sp1 = SourceProductModel(
                source_system_id=src_a.id,
                canonical_product_id=cp1.id,
                external_id="101",
                sku="SKU-ALPHA",
                title="Alpha Laptop",
                permalink="https://store-a.example/producto/alpha-laptop/",
                language_code="es",
                status="publish",
                product_type="simple",
                currency="EUR",
                content_hash="test-hash",
                stock_status="instock",
                is_active=True,
                raw_payload={},
            )
            sp2 = SourceProductModel(
                source_system_id=src_a.id,
                canonical_product_id=cp2.id,
                external_id="102",
                sku="SKU-BETA",
                title="Beta Tablet",
                permalink="https://store-a.example/producto/beta-tablet/",
                language_code="es",
                status="publish",
                product_type="simple",
                currency="EUR",
                content_hash="test-hash",
                stock_status="instock",
                is_active=True,
                raw_payload={},
            )
            sp3 = SourceProductModel(
                source_system_id=src_b.id,
                canonical_product_id=cp3.id,
                external_id="201",
                sku="SKU-MON",
                title="Store B Monitor",
                permalink="https://store-b.example/producto/monitor/",
                language_code="es",
                status="publish",
                product_type="simple",
                currency="EUR",
                content_hash="test-hash",
                stock_status="instock",
                is_active=True,
                raw_payload={},
            )
            session.add_all([sp1, sp2, sp3])
            await session.flush()

            # Multilingual aliases: genuine FR translation + PT display fallback + ambiguous path
            session.add_all(
                [
                    SourceProductUrlAliasModel(
                        source_system_id=src_a.id,
                        source_product_id=sp1.id,
                        normalized_path="/fr/produit/alpha-laptop/",
                        reference_url="https://store-a.example/fr/produit/alpha-laptop/",
                        language_code="fr",
                        alias_type="wpml_translation",
                        provenance="wcml_rest_translations",
                        is_active=True,
                    ),
                    SourceProductUrlAliasModel(
                        source_system_id=src_a.id,
                        source_product_id=sp1.id,
                        normalized_path="/pt-pt/producto/alpha-laptop/",
                        reference_url="https://store-a.example/pt-pt/producto/alpha-laptop/",
                        language_code="pt-pt",
                        alias_type="wpml_display_fallback",
                        provenance="wpml_fallback",
                        is_active=True,
                    ),
                    SourceProductUrlAliasModel(
                        source_system_id=src_a.id,
                        source_product_id=sp1.id,
                        normalized_path="/producto/shared-collision/",
                        reference_url="https://store-a.example/producto/shared-collision/",
                        language_code="es",
                        alias_type="wpml_translation",
                        provenance="test",
                        is_active=True,
                    ),
                    SourceProductUrlAliasModel(
                        source_system_id=src_a.id,
                        source_product_id=sp2.id,
                        normalized_path="/producto/shared-collision/",
                        reference_url="https://store-a.example/producto/shared-collision/",
                        language_code="es",
                        alias_type="wpml_translation",
                        provenance="test",
                        is_active=True,
                    ),
                ]
            )

            prop_a = GscPropertyModel(
                property_code="gsc-a",
                display_name="Store A GSC",
                site_url="sc-domain:store-a.example",
                canonical_hosts=["store-a.example"],
                snapshot_hosts=[],
                eligible_source_codes=["store_a"],
                search_type=GSC_SEARCH_TYPE_WEB,
                source_kind="gsc_api",
            )
            prop_b = GscPropertyModel(
                property_code="gsc-b",
                display_name="Store B GSC",
                site_url="sc-domain:store-b.example",
                canonical_hosts=["store-b.example"],
                snapshot_hosts=[],
                eligible_source_codes=["store_b"],
                search_type=GSC_SEARCH_TYPE_WEB,
                source_kind="gsc_api",
            )
            session.add_all([prop_a, prop_b])
            await session.flush()

            session.add(
                GscImportRunModel(
                    gsc_property_id=prop_a.id,
                    report_definition=ACTIVE_GSC_REPORT_DEFINITION,
                    fixture_name="synthetic-gsc",
                    date_start=date(2026, 11, 1),
                    date_end=date(2026, 11, 3),
                    search_type=GSC_SEARCH_TYPE_WEB,
                    data_state="final",
                    status="succeeded",
                    records_total=6,
                    records_created=6,
                    quality_metadata={"pagination_complete": True},
                    started_at=now,
                    finished_at=now,
                )
            )

            # Multi-date facts for prop_a + one isolated fact for prop_b
            session.add_all(
                [
                    # Day 1: ES primary (10 clicks, 100 impr, pos 2.0 -> sum 200)
                    GscPageDailyFactModel(
                        gsc_property_id=prop_a.id,
                        report_definition=ACTIVE_GSC_REPORT_DEFINITION,
                        report_date=date(2026, 11, 1),
                        search_type=GSC_SEARCH_TYPE_WEB,
                        raw_page_url="https://store-a.example/producto/alpha-laptop/",
                        normalized_path="/producto/alpha-laptop/",
                        clicks=10,
                        impressions=100,
                        reported_position=Decimal("2.0000"),
                        position_impressions_sum=Decimal("200.0000"),
                        content_hash="h1",
                        imported_at=now,
                    ),
                    # Day 2: ES primary (0 clicks, 50 impr, pos 4.0 -> sum 200)
                    GscPageDailyFactModel(
                        gsc_property_id=prop_a.id,
                        report_definition=ACTIVE_GSC_REPORT_DEFINITION,
                        report_date=date(2026, 11, 2),
                        search_type=GSC_SEARCH_TYPE_WEB,
                        raw_page_url="https://store-a.example/producto/alpha-laptop/",
                        normalized_path="/producto/alpha-laptop/",
                        clicks=0,
                        impressions=50,
                        reported_position=Decimal("4.0000"),
                        position_impressions_sum=Decimal("200.0000"),
                        content_hash="h2",
                        imported_at=now,
                    ),
                    # Day 2: FR genuine translation (5 clicks, 50 impr, pos 6.0 -> sum 300)
                    GscPageDailyFactModel(
                        gsc_property_id=prop_a.id,
                        report_definition=ACTIVE_GSC_REPORT_DEFINITION,
                        report_date=date(2026, 11, 2),
                        search_type=GSC_SEARCH_TYPE_WEB,
                        raw_page_url="https://store-a.example/fr/produit/alpha-laptop/",
                        normalized_path="/fr/produit/alpha-laptop/",
                        clicks=5,
                        impressions=50,
                        reported_position=Decimal("6.0000"),
                        position_impressions_sum=Decimal("300.0000"),
                        content_hash="h3",
                        imported_at=now,
                    ),
                    # Day 3: PT display fallback (2 clicks, 20 impr, pos 5.0 -> sum 100)
                    GscPageDailyFactModel(
                        gsc_property_id=prop_a.id,
                        report_definition=ACTIVE_GSC_REPORT_DEFINITION,
                        report_date=date(2026, 11, 3),
                        search_type=GSC_SEARCH_TYPE_WEB,
                        raw_page_url="https://store-a.example/pt-pt/producto/alpha-laptop/",
                        normalized_path="/pt-pt/producto/alpha-laptop/",
                        clicks=2,
                        impressions=20,
                        reported_position=Decimal("5.0000"),
                        position_impressions_sum=Decimal("100.0000"),
                        content_hash="h4",
                        imported_at=now,
                    ),
                    # Day 3: Ambiguous colliding URL (3 clicks, 30 impr, pos 10.0 -> sum 300)
                    GscPageDailyFactModel(
                        gsc_property_id=prop_a.id,
                        report_definition=ACTIVE_GSC_REPORT_DEFINITION,
                        report_date=date(2026, 11, 3),
                        search_type=GSC_SEARCH_TYPE_WEB,
                        raw_page_url="https://store-a.example/producto/shared-collision/",
                        normalized_path="/producto/shared-collision/",
                        clicks=3,
                        impressions=30,
                        reported_position=Decimal("10.0000"),
                        position_impressions_sum=Decimal("300.0000"),
                        content_hash="h5",
                        imported_at=now,
                    ),
                    # Day 3: Unmatched product-like URL (1 click, 10 impr, pos 8.0 -> sum 80)
                    GscPageDailyFactModel(
                        gsc_property_id=prop_a.id,
                        report_definition=ACTIVE_GSC_REPORT_DEFINITION,
                        report_date=date(2026, 11, 3),
                        search_type=GSC_SEARCH_TYPE_WEB,
                        raw_page_url="https://store-a.example/producto/retired-item/",
                        normalized_path="/producto/retired-item/",
                        clicks=1,
                        impressions=10,
                        reported_position=Decimal("8.0000"),
                        position_impressions_sum=Decimal("80.0000"),
                        content_hash="h6",
                        imported_at=now,
                    ),
                    # Isolated prop_b fact (must not bleed into gsc-a)
                    GscPageDailyFactModel(
                        gsc_property_id=prop_b.id,
                        report_definition=ACTIVE_GSC_REPORT_DEFINITION,
                        report_date=date(2026, 11, 1),
                        search_type=GSC_SEARCH_TYPE_WEB,
                        raw_page_url="https://store-b.example/producto/monitor/",
                        normalized_path="/producto/monitor/",
                        clicks=999,
                        impressions=9999,
                        reported_position=Decimal("1.0000"),
                        position_impressions_sum=Decimal("9999.0000"),
                        content_hash="h7",
                        imported_at=now,
                    ),
                ]
            )

        repo = SqlAlchemyGscQueryRepository(db.session_factory)
        service = GscQueryService(repo)
        principal_a = PrincipalContext(
            principal_id="tester-a",
            allowed_source_codes=frozenset({"store_a"}),
            allowed_gsc_properties=frozenset({"gsc-a"}),
        )

        # Authorization boundary check
        with pytest.raises(AnalyticalAuthorizationError):
            await service.get_summary(
                property_code="gsc-b",
                date_from=date(2026, 11, 1),
                date_to=date(2026, 11, 3),
                principal=principal_a,
            )

        # Direct parity between SQL aggregates and raw facts
        raw_facts = await repo.list_facts_for_window(
            property_code="gsc-a",
            report_definition=ACTIVE_GSC_REPORT_DEFINITION,
            search_type=GSC_SEARCH_TYPE_WEB,
            date_from=date(2026, 11, 1),
            date_to=date(2026, 11, 3),
        )
        url_aggs = await repo.list_url_aggregates_for_window(
            property_code="gsc-a",
            report_definition=ACTIVE_GSC_REPORT_DEFINITION,
            search_type=GSC_SEARCH_TYPE_WEB,
            date_from=date(2026, 11, 1),
            date_to=date(2026, 11, 3),
        )
        assert sum(u.observation_rows for u in url_aggs) == len(raw_facts) == 6
        assert sum(u.clicks for u in url_aggs) == sum(f.clicks for f in raw_facts) == 21
        assert sum(u.impressions for u in url_aggs) == sum(f.impressions for f in raw_facts) == 260

        summary = await service.get_summary(
            property_code="gsc-a",
            date_from=date(2026, 11, 1),
            date_to=date(2026, 11, 3),
            principal=principal_a,
        )
        assert summary.total_observation_rows == 6
        assert summary.distinct_raw_urls == 5
        assert summary.total_clicks == 21
        assert summary.total_impressions == 260
        assert summary.ctr == compute_ctr(21, 260)
        assert summary.avg_position == compute_weighted_position(Decimal("1180.0000"), 260)
        assert summary.matched_clicks == 17
        assert summary.matched_impressions == 220
        assert summary.quality.latest_data_date == date(2026, 11, 3)
        assert len(summary.daily_trend) == 3
        assert summary.daily_trend[1].report_date == date(2026, 11, 2)
        assert summary.daily_trend[1].distinct_urls == 2
        assert summary.daily_trend[1].clicks == 5
        assert summary.daily_trend[1].impressions == 100

        buckets = {b.classification: b for b in summary.classification_breakdown}
        assert buckets["matched_product"].distinct_urls == 3
        assert buckets["matched_product"].observation_rows == 4
        assert buckets["ambiguous"].clicks == 3
        assert buckets["unmatched_potential_product"].clicks == 1

        products_page = await service.list_products(
            property_code="gsc-a",
            date_from=date(2026, 11, 1),
            date_to=date(2026, 11, 3),
            principal=principal_a,
        )
        assert products_page.total == 1
        prod = products_page.items[0]
        assert prod.canonical_title == "Alpha Laptop"
        assert prod.clicks == 17
        assert prod.impressions == 220
        assert prod.observation_rows == 4
        assert prod.avg_position == compute_weighted_position(Decimal("800.0000"), 220)
        assert prod.translated_languages == ("es", "fr")
        assert prod.fallback_languages == ("pt-pt",)

        pages_ambig = await service.list_pages(
            property_code="gsc-a",
            date_from=date(2026, 11, 1),
            date_to=date(2026, 11, 3),
            classification="ambiguous",
            principal=principal_a,
        )
        assert pages_ambig.total == 1
        assert pages_ambig.items[0].clicks == 3
    finally:
        await db.dispose()


@pytest.mark.asyncio
async def test_ga4_sql_aggregated_readers_and_detail_preserve_semantics_and_auth() -> None:
    """Verify SQL-aggregated GA4 summary/products/items/daily/detail preserve all invariants."""
    settings = get_settings()
    db = DatabaseManager(settings.database_url)
    try:
        await _clean_tables(db)
        now = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)

        async with db.session_factory() as session, session.begin():
            src_a = SourceSystemModel(code="store_a", name="Store A", source_type="woocommerce")
            src_b = SourceSystemModel(code="store_b", name="Store B", source_type="woocommerce")
            session.add_all([src_a, src_b])
            await session.flush()

            cp_uniq = CanonicalProductModel(canonical_slug="unique-monitor", title="Unique Monitor")
            cp_zero = CanonicalProductModel(
                canonical_slug="zero-purchase-cable", title="Zero Purchase Cable"
            )
            cp_dup1 = CanonicalProductModel(canonical_slug="duplicate-a", title="Duplicate A")
            cp_dup2 = CanonicalProductModel(canonical_slug="duplicate-b", title="Duplicate B")
            cp_missing = CanonicalProductModel(
                canonical_slug="never-viewed-mouse", title="Never Viewed Mouse"
            )
            session.add_all([cp_uniq, cp_zero, cp_dup1, cp_dup2, cp_missing])
            await session.flush()

            sp_uniq = SourceProductModel(
                source_system_id=src_a.id,
                canonical_product_id=cp_uniq.id,
                external_id="1001",
                sku="SKU-UNIQ",
                title="Unique Monitor",
                language_code="es",
                status="publish",
                product_type="simple",
                currency="EUR",
                content_hash="test-hash",
                stock_status="instock",
                is_active=True,
                raw_payload={},
            )
            sp_zero = SourceProductModel(
                source_system_id=src_a.id,
                canonical_product_id=cp_zero.id,
                external_id="1002",
                sku="SKU-ZERO",
                title="Zero Purchase Cable",
                language_code="es",
                status="publish",
                product_type="simple",
                currency="EUR",
                content_hash="test-hash",
                stock_status="instock",
                is_active=True,
                raw_payload={},
            )
            sp_dup1 = SourceProductModel(
                source_system_id=src_a.id,
                canonical_product_id=cp_dup1.id,
                external_id="1003",
                sku="SKU-DUP",
                title="Duplicate A",
                language_code="es",
                status="publish",
                product_type="simple",
                currency="EUR",
                content_hash="test-hash",
                stock_status="instock",
                is_active=True,
                raw_payload={},
            )
            sp_dup2 = SourceProductModel(
                source_system_id=src_a.id,
                canonical_product_id=cp_dup2.id,
                external_id="1004",
                sku="SKU-DUP",
                title="Duplicate B",
                language_code="es",
                status="publish",
                product_type="simple",
                currency="EUR",
                content_hash="test-hash",
                stock_status="instock",
                is_active=True,
                raw_payload={},
            )
            sp_missing = SourceProductModel(
                source_system_id=src_a.id,
                canonical_product_id=cp_missing.id,
                external_id="1005",
                sku="SKU-MISSING",
                title="Never Viewed Mouse",
                language_code="es",
                status="publish",
                product_type="simple",
                currency="EUR",
                content_hash="test-hash",
                stock_status="instock",
                is_active=True,
                raw_payload={},
            )
            session.add_all([sp_uniq, sp_zero, sp_dup1, sp_dup2, sp_missing])
            await session.flush()
            sp_uniq_id, sp_dup1_id, sp_missing_id = sp_uniq.id, sp_dup1.id, sp_missing.id

            prop_a = AnalyticsPropertyModel(
                property_code="ga4-a",
                display_name="Store A GA4",
                time_zone="Europe/Madrid",
                currency_code="EUR",
                eligible_source_codes=["store_a"],
                item_id_strategy="sku_then_external_id",
                source_kind="ga4_data_api",
                ga4_property_id="111111",
                lifecycle_status="active",
                is_preferred=True,
            )
            prop_b = AnalyticsPropertyModel(
                property_code="ga4-b",
                display_name="Store B GA4",
                time_zone="Europe/Madrid",
                currency_code="EUR",
                eligible_source_codes=["store_b"],
                item_id_strategy="sku_then_external_id",
                source_kind="ga4_data_api",
                ga4_property_id="222222",
                lifecycle_status="active",
                is_preferred=True,
            )
            session.add_all([prop_a, prop_b])
            await session.flush()

            session.add(
                AnalyticsImportRunModel(
                    property_id=prop_a.id,
                    report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                    fixture_name="synthetic-ga4",
                    currency_code="EUR",
                    date_start=date(2026, 11, 1),
                    date_end=date(2026, 11, 2),
                    status="succeeded",
                    records_total=6,
                    records_created=6,
                    quality_metadata={},
                    started_at=now,
                    finished_at=now,
                )
            )

            session.add_all(
                [
                    # Matched unique SKU across 2 dates
                    Ga4ItemDailyFactModel(
                        property_id=prop_a.id,
                        report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                        report_date=date(2026, 11, 1),
                        item_id="SKU-UNIQ",
                        item_variant=None,
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=100,
                        items_added_to_cart=10,
                        items_purchased=2,
                        item_revenue=Decimal("200.00"),
                        content_hash="g1",
                        imported_at=now,
                    ),
                    Ga4ItemDailyFactModel(
                        property_id=prop_a.id,
                        report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                        report_date=date(2026, 11, 2),
                        item_id="SKU-UNIQ",
                        item_variant=None,
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=50,
                        items_added_to_cart=5,
                        items_purchased=1,
                        item_revenue=Decimal("100.00"),
                        content_hash="g2",
                        imported_at=now,
                    ),
                    # Matched zero-purchase product
                    Ga4ItemDailyFactModel(
                        property_id=prop_a.id,
                        report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                        report_date=date(2026, 11, 1),
                        item_id="SKU-ZERO",
                        item_variant=None,
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=30,
                        items_added_to_cart=0,
                        items_purchased=0,
                        item_revenue=Decimal("0.00"),
                        content_hash="g3",
                        imported_at=now,
                    ),
                    # Ambiguous duplicate SKU (withheld)
                    Ga4ItemDailyFactModel(
                        property_id=prop_a.id,
                        report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                        report_date=date(2026, 11, 2),
                        item_id="SKU-DUP",
                        item_variant=None,
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=20,
                        items_added_to_cart=2,
                        items_purchased=1,
                        item_revenue=Decimal("50.00"),
                        content_hash="g4",
                        imported_at=now,
                    ),
                    # Unmatched add-on item (0 views, 1 purchase)
                    Ga4ItemDailyFactModel(
                        property_id=prop_a.id,
                        report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                        report_date=date(2026, 11, 2),
                        item_id="AMP00140",
                        item_variant=None,
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=0,
                        items_added_to_cart=3,
                        items_purchased=1,
                        item_revenue=Decimal("25.00"),
                        content_hash="g5",
                        imported_at=now,
                    ),
                    # Invalid placeholder
                    Ga4ItemDailyFactModel(
                        property_id=prop_a.id,
                        report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                        report_date=date(2026, 11, 1),
                        item_id="(not set)",
                        item_variant=None,
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=0,
                        items_added_to_cart=0,
                        items_purchased=0,
                        item_revenue=Decimal("0.00"),
                        content_hash="g6",
                        imported_at=now,
                    ),
                    # Isolated prop_b row
                    Ga4ItemDailyFactModel(
                        property_id=prop_b.id,
                        report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                        report_date=date(2026, 11, 1),
                        item_id="SKU-UNIQ",
                        item_variant=None,
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=9999,
                        items_added_to_cart=999,
                        items_purchased=99,
                        item_revenue=Decimal("9999.00"),
                        content_hash="g7",
                        imported_at=now,
                    ),
                ]
            )

        repo = SqlAlchemyAnalyticsQueryRepository(db.session_factory)
        service = AnalyticsQueryService(repo)
        principal_a = PrincipalContext(
            principal_id="tester-a",
            allowed_source_codes=frozenset({"store_a"}),
            allowed_ga4_properties=frozenset({"ga4-a"}),
        )

        # Authorization scoping
        with pytest.raises(AnalyticalAuthorizationError):
            await service.get_summary(
                property_code="ga4-b",
                date_from=date(2026, 11, 1),
                date_to=date(2026, 11, 2),
                principal=principal_a,
            )

        # Summary verification
        summary = await service.get_summary(
            property_code="ga4-a",
            date_from=date(2026, 11, 1),
            date_to=date(2026, 11, 2),
            principal=principal_a,
        )
        assert summary.total_fact_rows == 6
        assert summary.matched_fact_rows == 3
        assert summary.ambiguous_fact_rows == 1
        assert summary.unmatched_fact_rows == 1
        assert summary.invalid_fact_rows == 1
        assert summary.distinct_item_ids == 5
        assert summary.matched_distinct_item_ids == 2
        assert summary.ambiguous_distinct_item_ids == 1
        assert summary.unmatched_distinct_item_ids == 1
        assert summary.reported_totals.items_viewed == 200
        assert summary.attributed_totals.items_viewed == 180
        assert summary.reported_totals.item_revenue == Decimal("375.00")
        assert summary.attributed_totals.item_revenue == Decimal("300.00")
        assert summary.attributed_view_coverage == 0.9
        assert summary.attributed_revenue_coverage == 0.8

        # Ranked products verification
        prods = await service.list_products(
            property_code="ga4-a",
            date_from=date(2026, 11, 1),
            date_to=date(2026, 11, 2),
            principal=principal_a,
        )
        assert prods.total == 2
        assert prods.items[0].canonical_title == "Unique Monitor"
        assert prods.items[0].items_viewed == 150
        assert prods.items[0].item_revenue == Decimal("300.00")
        assert prods.items[0].fact_row_count == 2
        assert prods.items[1].canonical_title == "Zero Purchase Cable"
        assert prods.items[1].items_purchased == 0

        # Items pagination (SQL-paginated status=None vs filtered status="ambiguous")
        items_all = await service.list_items(
            property_code="ga4-a",
            date_from=date(2026, 11, 1),
            date_to=date(2026, 11, 2),
            page=1,
            page_size=2,
            principal=principal_a,
        )
        assert items_all.total == 6
        assert len(items_all.items) == 2
        assert items_all.items[0].fact.report_date == date(2026, 11, 2)
        assert items_all.items[0].fact.item_id == "AMP00140"

        items_ambig = await service.list_items(
            property_code="ga4-a",
            date_from=date(2026, 11, 1),
            date_to=date(2026, 11, 2),
            status="ambiguous",
            principal=principal_a,
        )
        assert items_ambig.total == 1
        assert items_ambig.items[0].fact.item_id == "SKU-DUP"

        # Daily trend verification
        _, daily = await service.list_daily(
            property_code="ga4-a",
            date_from=date(2026, 11, 1),
            date_to=date(2026, 11, 2),
            principal=principal_a,
        )
        assert len(daily) == 2
        assert daily[0].report_date == date(2026, 11, 1)
        assert daily[0].reported.items_viewed == 130
        assert daily[0].attributed.items_viewed == 130
        assert daily[1].report_date == date(2026, 11, 2)
        assert daily[1].reported.items_viewed == 70
        assert daily[1].attributed.items_viewed == 50

        # Product Detail reader (SQL-aggregated coverage + targeted product trend)
        read_scope = SqlAlchemyAnalyticalReadScope(db.session_factory)
        ga4_reader = SqlAlchemyGa4IntelligenceReader()
        async with read_scope.open_readonly() as ctx:
            detail_uniq = await ga4_reader.get_product_detail_performance(
                ctx,
                source_code="store_a",
                ga4_property_code="ga4-a",
                target_sp_ids={sp_uniq_id},
                date_from=date(2026, 11, 1),
                date_to=date(2026, 11, 2),
            )
            assert detail_uniq.performance.availability.state == "matched_available"
            assert detail_uniq.performance.items_viewed == 150
            assert detail_uniq.performance.item_revenue == Decimal("300.00")
            assert len(detail_uniq.performance.daily_trend) == 2
            assert detail_uniq.quality_stats.view_coverage == 0.9
            assert detail_uniq.quality_stats.revenue_coverage == 0.8
            assert detail_uniq.quality_stats.ambiguous_item_count == 1
            assert detail_uniq.quality_stats.unmatched_item_count == 2

            detail_dup = await ga4_reader.get_product_detail_performance(
                ctx,
                source_code="store_a",
                ga4_property_code="ga4-a",
                target_sp_ids={sp_dup1_id},
                date_from=date(2026, 11, 1),
                date_to=date(2026, 11, 2),
            )
            assert detail_dup.performance.availability.state == "observations_unmatched"
            assert detail_dup.quality_stats.product_ambiguous_skus == ("SKU-DUP",)

            detail_missing = await ga4_reader.get_product_detail_performance(
                ctx,
                source_code="store_a",
                ga4_property_code="ga4-a",
                target_sp_ids={sp_missing_id},
                date_from=date(2026, 11, 1),
                date_to=date(2026, 11, 2),
            )
            assert detail_missing.performance.availability.state == "no_observations_in_window"
            assert detail_missing.performance.items_viewed is None
    finally:
        await db.dispose()


@pytest.mark.asyncio
async def test_gsc_lookup_cache_invalidation_isolation_concurrency_and_rollback() -> None:
    """Verify DB-watermark GSC lookup cache invalidates on mutations and stays rollback-safe."""
    import asyncio

    from product_intelligence.infrastructure.db.gsc_lookup_cache import GscLookupIndexCache

    settings = get_settings()
    db = DatabaseManager(settings.database_url)
    try:
        await _clean_tables(db)

        async with db.session_factory() as session, session.begin():
            src_a = SourceSystemModel(code="store_a", name="Store A", source_type="woocommerce")
            src_b = SourceSystemModel(code="store_b", name="Store B", source_type="woocommerce")
            session.add_all([src_a, src_b])
            await session.flush()

            cp1 = CanonicalProductModel(canonical_slug="alpha-1", title="Alpha Original")
            cp2 = CanonicalProductModel(canonical_slug="beta-1", title="Beta Store B")
            session.add_all([cp1, cp2])
            await session.flush()

            sp1 = SourceProductModel(
                source_system_id=src_a.id,
                canonical_product_id=cp1.id,
                external_id="101",
                sku="SKU-A1",
                title="Alpha Original",
                permalink="https://store-a.example/producto/alpha-1/",
                language_code="es",
                status="publish",
                product_type="simple",
                currency="EUR",
                content_hash="hash-a1",
                stock_status="instock",
                is_active=True,
                raw_payload={},
            )
            sp2 = SourceProductModel(
                source_system_id=src_b.id,
                canonical_product_id=cp2.id,
                external_id="201",
                sku="SKU-B1",
                title="Beta Store B",
                permalink="https://store-b.example/producto/beta-1/",
                language_code="es",
                status="publish",
                product_type="simple",
                currency="EUR",
                content_hash="hash-b1",
                stock_status="instock",
                is_active=True,
                raw_payload={},
            )
            session.add_all([sp1, sp2])
            await session.flush()
            src_a_id, sp1_id, cp1_id = src_a.id, sp1.id, cp1.id

        cache = GscLookupIndexCache(max_entries=2)
        hosts_a = frozenset({"store-a.example"})
        hosts_b = frozenset({"store-b.example"})

        # 1. Concurrent cold construction builds cleanly and isolates by source/host key
        async def _read_a() -> tuple[int, int]:
            async with db.session_factory() as s:
                d_idx, a_idx = await cache.get_or_build(
                    s, eligible_source_codes=["store_a"], allowed_catalog_hosts=hosts_a
                )
                return len(d_idx), len(a_idx)

        results = await asyncio.gather(*[_read_a() for _ in range(5)])
        assert all(r == (1, 0) for r in results)
        assert cache.size() == 1

        # 2. Source & host isolation + bounded LRU eviction (max_entries=2)
        async with db.session_factory() as s:
            d_b, _ = await cache.get_or_build(
                s, eligible_source_codes=["store_b"], allowed_catalog_hosts=hosts_b
            )
            assert "/producto/beta-1/" in d_b
            assert "/producto/alpha-1/" not in d_b
            assert cache.size() == 2

            # Third distinct key must evict oldest entry keeping size <= 2 and locks bounded
            await cache.get_or_build(
                s,
                eligible_source_codes=["store_a"],
                allowed_catalog_hosts=frozenset({"other-host.example"}),
            )
            assert cache.size() == 2
            assert cache.lock_count() <= 2

        # 3. Rolled-back transaction must NOT pollute or invalidate committed cache
        async with db.session_factory() as s:
            s.add(
                SourceProductUrlAliasModel(
                    source_system_id=src_a_id,
                    source_product_id=sp1_id,
                    normalized_path="/fr/produit/rolled-back/",
                    reference_url="https://store-a.example/fr/produit/rolled-back/",
                    language_code="fr",
                    alias_type="wpml_translation",
                    provenance="test",
                    is_active=True,
                )
            )
            await s.flush()
            await s.rollback()

        async with db.session_factory() as s:
            _, a_idx = await cache.get_or_build(
                s, eligible_source_codes=["store_a"], allowed_catalog_hosts=hosts_a
            )
            assert "/fr/produit/rolled-back/" not in a_idx

        # 4. Committed localization alias immediately invalidates cache (no TTL wait)
        async with db.session_factory() as s, s.begin():
            s.add(
                SourceProductUrlAliasModel(
                    source_system_id=src_a_id,
                    source_product_id=sp1_id,
                    normalized_path="/fr/produit/alpha-1/",
                    reference_url="https://store-a.example/fr/produit/alpha-1/",
                    language_code="fr",
                    alias_type="wpml_translation",
                    provenance="wcml_rest_translations",
                    is_active=True,
                )
            )

        async with db.session_factory() as s:
            _, a_idx = await cache.get_or_build(
                s, eligible_source_codes=["store_a"], allowed_catalog_hosts=hosts_a
            )
            assert "/fr/produit/alpha-1/" in a_idx

        # 5. Permalink replacement WITHOUT changing row count or timestamps invalidates cache
        async with db.session_factory() as s, s.begin():
            sp = await s.get(SourceProductModel, sp1_id)
            assert sp is not None
            sp.permalink = "https://store-a.example/producto/alpha-1-renamed/"

        async with db.session_factory() as s:
            d_idx, _ = await cache.get_or_build(
                s, eligible_source_codes=["store_a"], allowed_catalog_hosts=hosts_a
            )
            assert "/producto/alpha-1/" not in d_idx
            assert "/producto/alpha-1-renamed/" in d_idx

        # 6. Swapping canonical_product_id between two products (preserving SUM & COUNT)
        #    and deactivating an alias immediately invalidate the content-digest cache.
        async with db.session_factory() as s, s.begin():
            cp3 = CanonicalProductModel(canonical_slug="gamma-1", title="Gamma Title")
            s.add(cp3)
            await s.flush()
            sp3 = SourceProductModel(
                source_system_id=src_a_id,
                canonical_product_id=cp3.id,
                external_id="103",
                sku="SKU-A3",
                title="Gamma Title",
                permalink="https://store-a.example/producto/gamma-1/",
                language_code="es",
                status="publish",
                product_type="simple",
                currency="EUR",
                content_hash="hash-a3",
                stock_status="instock",
                is_active=True,
                raw_payload={},
            )
            s.add(sp3)
            await s.flush()
            sp3_id, cp3_id = sp3.id, cp3.id

        async with db.session_factory() as s:
            d_before, _ = await cache.get_or_build(
                s, eligible_source_codes=["store_a"], allowed_catalog_hosts=hosts_a
            )
            assert d_before["/producto/alpha-1-renamed/"][0].canonical_product_id == cp1_id
            assert d_before["/producto/gamma-1/"][0].canonical_product_id == cp3_id

        # Swap canonical_product_id (SUM unchanged!) + deactivate FR alias
        async with db.session_factory() as s, s.begin():
            sp_a = await s.get(SourceProductModel, sp1_id)
            sp_g = await s.get(SourceProductModel, sp3_id)
            assert sp_a is not None and sp_g is not None
            sp_a.canonical_product_id, sp_g.canonical_product_id = cp3_id, cp1_id
            alias_rows = (await s.scalars(select(SourceProductUrlAliasModel))).all()
            for a in alias_rows:
                a.is_active = False

        async with db.session_factory() as s:
            d_after, a_after = await cache.get_or_build(
                s, eligible_source_codes=["store_a"], allowed_catalog_hosts=hosts_a
            )
            assert d_after["/producto/alpha-1-renamed/"][0].canonical_product_id == cp3_id
            assert d_after["/producto/gamma-1/"][0].canonical_product_id == cp1_id
            assert "/fr/produit/alpha-1/" not in a_after
    finally:
        await db.dispose()


@pytest.mark.asyncio
async def test_ga4_four_metrics_parity_across_unified_detail_and_comparison_readers(
    client: httpx.AsyncClient,
) -> None:
    """Verify all 4 GA4 product metrics match across unified, detail, and comparison readers.

    Regression guard for the omitted ``entry.atc += a`` bug in
    ``SqlAlchemyGa4IntelligenceReader.aggregate_for_source`` (Iteration 2H.1 corrective patch).
    Covers nonzero multi-row ATC aggregation, observed zero, missing observations, ambiguous
    identity withholding, and Explorer filtering/sorting by ``ga4_items_added_to_cart``.
    """
    settings = get_settings()
    db = DatabaseManager(settings.database_url)
    try:
        await _clean_tables(db)
        now = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)

        async with db.session_factory() as session, session.begin():
            src_a = SourceSystemModel(code="store_a", name="Store A", source_type="woocommerce")
            session.add(src_a)
            await session.flush()

            cp_high = CanonicalProductModel(canonical_slug="high-atc", title="High ATC Laptop")
            cp_mid = CanonicalProductModel(canonical_slug="mid-atc", title="Mid ATC Tablet")
            cp_zero = CanonicalProductModel(
                canonical_slug="obs-zero", title="Observed Zero Monitor"
            )
            cp_none = CanonicalProductModel(canonical_slug="no-obs", title="No Obs Dock")
            cp_amb1 = CanonicalProductModel(canonical_slug="ambig-1", title="Ambiguous Unit 1")
            cp_amb2 = CanonicalProductModel(canonical_slug="ambig-2", title="Ambiguous Unit 2")
            session.add_all([cp_high, cp_mid, cp_zero, cp_none, cp_amb1, cp_amb2])
            await session.flush()

            def _make_sp(
                cp: CanonicalProductModel, ext: str, sku: str, slug: str
            ) -> SourceProductModel:
                return SourceProductModel(
                    source_system_id=src_a.id,
                    canonical_product_id=cp.id,
                    external_id=ext,
                    sku=sku,
                    title=cp.title,
                    permalink=f"https://store-a.example/producto/{slug}/",
                    language_code="es",
                    status="publish",
                    product_type="simple",
                    currency="EUR",
                    content_hash=f"hash-{ext}",
                    stock_status="instock",
                    is_active=True,
                    raw_payload={},
                )

            sp_high = _make_sp(cp_high, "201", "SKU-HIGH-ATC", "high-atc")
            sp_mid = _make_sp(cp_mid, "202", "SKU-MID-ATC", "mid-atc")
            sp_zero = _make_sp(cp_zero, "203", "SKU-OBS-ZERO", "obs-zero")
            sp_none = _make_sp(cp_none, "204", "SKU-NO-OBS", "no-obs")
            sp_amb1 = _make_sp(cp_amb1, "205", "SKU-DUP", "ambig-1")
            sp_amb2 = _make_sp(cp_amb2, "206", "SKU-DUP", "ambig-2")
            session.add_all([sp_high, sp_mid, sp_zero, sp_none, sp_amb1, sp_amb2])
            await session.flush()

            prop = AnalyticsPropertyModel(
                property_code="prop-a",
                ga4_property_id="properties/999001",
                display_name="Store A GA4",
                source_kind="ga4_data_api",
                eligible_source_codes=["store_a"],
                item_id_strategy="sku_then_external_id",
                currency_code="EUR",
                time_zone="Europe/Madrid",
                lifecycle_status="active",
                is_preferred=True,
            )
            session.add(prop)
            await session.flush()

            run = AnalyticsImportRunModel(
                property_id=prop.id,
                report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                fixture_name="ga4-parity-regression",
                currency_code="EUR",
                date_start=date(2026, 11, 1),
                date_end=date(2026, 11, 10),
                status="succeeded",
                records_total=5,
                records_created=5,
                quality_metadata={},
                started_at=now,
                finished_at=now,
            )
            session.add(run)
            await session.flush()

            facts = [
                # SKU-HIGH-ATC: 2 days & 2 variants -> viewed=120, atc=15, purch=1, rev=199.50
                Ga4ItemDailyFactModel(
                    property_id=prop.id,
                    report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                    report_date=date(2026, 11, 2),
                    item_id="SKU-HIGH-ATC",
                    item_variant=None,
                    normalized_item_variant="",
                    currency_code="EUR",
                    items_viewed=70,
                    items_added_to_cart=6,
                    items_purchased=1,
                    item_revenue=Decimal("199.50"),
                    content_hash="h-high-1",
                    imported_at=now,
                ),
                Ga4ItemDailyFactModel(
                    property_id=prop.id,
                    report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                    report_date=date(2026, 11, 5),
                    item_id="SKU-HIGH-ATC",
                    item_variant="16gb",
                    normalized_item_variant="16gb",
                    currency_code="EUR",
                    items_viewed=50,
                    items_added_to_cart=9,
                    items_purchased=0,
                    item_revenue=Decimal("0.00"),
                    content_hash="h-high-2",
                    imported_at=now,
                ),
                # SKU-MID-ATC: viewed=50, atc=4, purchased=2, revenue=420.00
                Ga4ItemDailyFactModel(
                    property_id=prop.id,
                    report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                    report_date=date(2026, 11, 3),
                    item_id="SKU-MID-ATC",
                    item_variant=None,
                    normalized_item_variant="",
                    currency_code="EUR",
                    items_viewed=50,
                    items_added_to_cart=4,
                    items_purchased=2,
                    item_revenue=Decimal("420.00"),
                    content_hash="h-mid-1",
                    imported_at=now,
                ),
                # SKU-OBS-ZERO: observed row with explicit zero ATC / purchases / revenue
                Ga4ItemDailyFactModel(
                    property_id=prop.id,
                    report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                    report_date=date(2026, 11, 4),
                    item_id="SKU-OBS-ZERO",
                    item_variant=None,
                    normalized_item_variant="",
                    currency_code="EUR",
                    items_viewed=30,
                    items_added_to_cart=0,
                    items_purchased=0,
                    item_revenue=Decimal("0.00"),
                    content_hash="h-zero-1",
                    imported_at=now,
                ),
                # SKU-DUP: colliding SKU shared by sp_amb1 & sp_amb2 -> must be withheld
                Ga4ItemDailyFactModel(
                    property_id=prop.id,
                    report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                    report_date=date(2026, 11, 6),
                    item_id="SKU-DUP",
                    item_variant=None,
                    normalized_item_variant="",
                    currency_code="EUR",
                    items_viewed=80,
                    items_added_to_cart=12,
                    items_purchased=3,
                    item_revenue=Decimal("300.00"),
                    content_hash="h-dup-1",
                    imported_at=now,
                ),
            ]
            session.add_all(facts)
            await session.flush()

            sp_high_id, cp_high_id = sp_high.id, cp_high.id
            sp_mid_id = sp_mid.id
            sp_zero_id, cp_zero_id = sp_zero.id, cp_zero.id
            sp_none_id, cp_none_id = sp_none.id, cp_none.id
            sp_amb1_id, sp_amb2_id = sp_amb1.id, sp_amb2.id

        # 1. Direct reader parity across unified, detail, and comparison readers
        reader = SqlAlchemyGa4IntelligenceReader()
        scope = SqlAlchemyAnalyticalReadScope(db.session_factory)
        date_from = date(2026, 11, 1)
        date_to = date(2026, 11, 10)

        async with scope.open_readonly() as ctx:
            unified = await reader.aggregate_for_source(
                ctx,
                source_code="store_a",
                ga4_property_code="prop-a",
                date_from=date_from,
                date_to=date_to,
            )
            detail_high = await reader.get_product_detail_performance(
                ctx,
                source_code="store_a",
                target_sp_ids={sp_high_id},
                ga4_property_code="prop-a",
                date_from=date_from,
                date_to=date_to,
                catalog_currency="EUR",
            )
            detail_mid = await reader.get_product_detail_performance(
                ctx,
                source_code="store_a",
                target_sp_ids={sp_mid_id},
                ga4_property_code="prop-a",
                date_from=date_from,
                date_to=date_to,
                catalog_currency="EUR",
            )
            detail_zero = await reader.get_product_detail_performance(
                ctx,
                source_code="store_a",
                target_sp_ids={sp_zero_id},
                ga4_property_code="prop-a",
                date_from=date_from,
                date_to=date_to,
                catalog_currency="EUR",
            )
            detail_none = await reader.get_product_detail_performance(
                ctx,
                source_code="store_a",
                target_sp_ids={sp_none_id},
                ga4_property_code="prop-a",
                date_from=date_from,
                date_to=date_to,
                catalog_currency="EUR",
            )
            detail_amb1 = await reader.get_product_detail_performance(
                ctx,
                source_code="store_a",
                target_sp_ids={sp_amb1_id},
                ga4_property_code="prop-a",
                date_from=date_from,
                date_to=date_to,
                catalog_currency="EUR",
            )
            comp = await reader.fetch_comparison_slice(
                ctx,
                source_code="store_a",
                ga4_property_code="prop-a",
                date_from=date_from,
                date_to=date_to,
                all_target_sp_ids={sp_high_id, sp_mid_id, sp_zero_id, sp_none_id, sp_amb1_id},
                sp_to_target_indices={
                    sp_high_id: [0],
                    sp_mid_id: [1],
                    sp_zero_id: [2],
                    sp_none_id: [3],
                    sp_amb1_id: [4],
                },
                target_indices=[0, 1, 2, 3, 4],
                collect_source_maps=True,
            )

        # Assert exact 4-metric parity for nonzero, observed zero, missing, and ambiguous products
        assert comp.source_by_sp is not None
        assert comp.source_ambiguous_sp_ids == {sp_amb1_id, sp_amb2_id}
        assert unified.ambiguous_sp_ids == {sp_amb1_id, sp_amb2_id}

        expected_matched = [
            (sp_high_id, 0, detail_high.performance, (120, 15, 1, Decimal("199.50"))),
            (sp_mid_id, 1, detail_mid.performance, (50, 4, 2, Decimal("420.00"))),
            (sp_zero_id, 2, detail_zero.performance, (30, 0, 0, Decimal("0.00"))),
        ]
        for sp_id, t_idx, det, (exp_v, exp_a, exp_p, exp_r) in expected_matched:
            u_agg = unified.by_sp[sp_id]
            c_sp = comp.source_by_sp[sp_id]
            c_tgt = comp.per_target[t_idx]
            assert (u_agg.viewed, u_agg.atc, u_agg.purchased, u_agg.revenue) == (
                exp_v,
                exp_a,
                exp_p,
                exp_r,
            )
            assert (c_sp.viewed, c_sp.atc, c_sp.purchased, c_sp.revenue) == (
                exp_v,
                exp_a,
                exp_p,
                exp_r,
            )
            assert (c_tgt.viewed, c_tgt.atc, c_tgt.purchased, c_tgt.revenue) == (
                exp_v,
                exp_a,
                exp_p,
                exp_r,
            )
            assert (
                det.items_viewed,
                det.items_added_to_cart,
                det.items_purchased,
                det.item_revenue,
            ) == (exp_v, exp_a, exp_p, exp_r)

        # Missing observations
        assert sp_none_id not in unified.by_sp
        assert sp_none_id not in comp.source_by_sp
        assert detail_none.performance.availability.state == "no_observations_in_window"
        assert detail_none.performance.items_added_to_cart is None
        assert comp.per_target[3].matched_rows == 0

        # Ambiguous identity withholding
        assert sp_amb1_id not in unified.by_sp
        assert sp_amb2_id not in unified.by_sp
        assert detail_amb1.performance.availability.state == "observations_unmatched"
        assert detail_amb1.performance.items_added_to_cart is None
        assert detail_amb1.quality_stats.product_ambiguous_skus == ("SKU-DUP",)
        assert comp.per_target[4].ambiguous_skus == {"SKU-DUP"}

        # 2. HTTP API parity: Explorer sorting, filtering, Detail, and Product Comparison
        base_params = {
            "source_code": "store_a",
            "ga4_property_code": "prop-a",
            "date_from": "2026-11-01",
            "date_to": "2026-11-10",
        }

        # Sort DESC by ga4_items_added_to_cart (nulls last)
        resp_desc = await client.get(
            "/api/v1/intelligence/products",
            params={**base_params, "sort_by": "ga4_items_added_to_cart", "sort_dir": "desc"},
        )
        assert resp_desc.status_code == 200
        items_desc = resp_desc.json()["items"]
        assert [(it["sku"], it["ga4_items_added_to_cart"]) for it in items_desc[:3]] == [
            ("SKU-HIGH-ATC", 15),
            ("SKU-MID-ATC", 4),
            ("SKU-OBS-ZERO", 0),
        ]
        assert all(it["ga4_items_added_to_cart"] is None for it in items_desc[3:])

        # Sort ASC by ga4_items_added_to_cart (observed zero first, nulls still last)
        resp_asc = await client.get(
            "/api/v1/intelligence/products",
            params={**base_params, "sort_by": "ga4_items_added_to_cart", "sort_dir": "asc"},
        )
        assert resp_asc.status_code == 200
        items_asc = resp_asc.json()["items"]
        assert [(it["sku"], it["ga4_items_added_to_cart"]) for it in items_asc[:3]] == [
            ("SKU-OBS-ZERO", 0),
            ("SKU-MID-ATC", 4),
            ("SKU-HIGH-ATC", 15),
        ]
        assert all(it["ga4_items_added_to_cart"] is None for it in items_asc[3:])

        # Filter: high Add to Cart (>= 3) & low purchase (<= 1) -> only SKU-HIGH-ATC
        resp_wf = await client.get(
            "/api/v1/intelligence/products",
            params=[
                *base_params.items(),
                ("assortment_scope", "in_stock_now"),
                ("metric_filter", "ga4_items_added_to_cart:gte:3"),
                ("metric_filter", "ga4_items_purchased:lte:1"),
            ],
        )
        assert resp_wf.status_code == 200
        wf_items = resp_wf.json()["items"]
        assert [it["sku"] for it in wf_items] == ["SKU-HIGH-ATC"]
        assert wf_items[0]["ga4_items_added_to_cart"] == 15

        # Filter: has_value includes observed zero; no_value includes missing + ambiguous
        resp_has = await client.get(
            "/api/v1/intelligence/products",
            params=[*base_params.items(), ("metric_filter", "ga4_items_added_to_cart:has_value")],
        )
        assert resp_has.status_code == 200
        assert {it["sku"] for it in resp_has.json()["items"]} == {
            "SKU-HIGH-ATC",
            "SKU-MID-ATC",
            "SKU-OBS-ZERO",
        }

        resp_no = await client.get(
            "/api/v1/intelligence/products",
            params=[*base_params.items(), ("metric_filter", "ga4_items_added_to_cart:no_value")],
        )
        assert resp_no.status_code == 200
        assert len(resp_no.json()["items"]) == 3
        assert {it["sku"] for it in resp_no.json()["items"]} == {"SKU-NO-OBS", "SKU-DUP"}

        # End-to-end HTTP parity with Product Detail & Product Comparison
        resp_det = await client.get(
            f"/api/v1/intelligence/products/{cp_high_id}/performance",
            params=base_params,
        )
        assert resp_det.status_code == 200
        det_ga4 = resp_det.json()["ga4"]
        assert (
            det_ga4["items_viewed"],
            det_ga4["items_added_to_cart"],
            det_ga4["items_purchased"],
            Decimal(det_ga4["item_revenue"]),
        ) == (120, 15, 1, Decimal("199.50"))

        resp_cmp = await client.post(
            "/api/v1/intelligence/comparisons/products",
            json={
                **base_params,
                "include_previous_period": False,
                "targets": [
                    {"canonical_product_id": cp_high_id},
                    {"canonical_product_id": cp_zero_id},
                    {"canonical_product_id": cp_none_id},
                ],
            },
        )
        assert resp_cmp.status_code == 200
        cmp_products = resp_cmp.json()["products"]
        assert [p["current"]["metrics"]["ga4_items_viewed"] for p in cmp_products] == [
            120,
            30,
            None,
        ]
        assert [p["current"]["metrics"]["ga4_items_added_to_cart"] for p in cmp_products] == [
            15,
            0,
            None,
        ]
        assert [p["current"]["metrics"]["ga4_items_purchased"] for p in cmp_products] == [
            1,
            0,
            None,
        ]
        assert [p["current"]["metrics"]["ga4_item_revenue"] for p in cmp_products] == [
            "199.50",
            "0.00",
            None,
        ]
    finally:
        await db.dispose()
