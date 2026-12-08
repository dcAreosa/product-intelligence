"""PostgreSQL integration tests for category hierarchy and source catalogue price tax basis."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import func, select, text

from product_intelligence.domain.categories import NormalizedCategoryMetadata
from product_intelligence.domain.intelligence_ports import AnalyticalReadContext
from product_intelligence.domain.products import (
    NormalizedProductCategory,
    NormalizedProductInput,
    SourceDescriptor,
    compute_product_content_hash,
)
from product_intelligence.infrastructure.config import get_settings
from product_intelligence.infrastructure.db.intelligence.catalog_reader import (
    SqlAlchemyCatalogIntelligenceReader,
)
from product_intelligence.infrastructure.db.intelligence.read_session import (
    SliceLookupCache,
    SqlAlchemyAnalyticalReadContext,
)
from product_intelligence.infrastructure.db.models import (
    IngestionRunModel,
    SourceCategoryModel,
    SourceProductCategoryModel,
    SourceProductModel,
    SourceSystemModel,
)
from product_intelligence.infrastructure.db.product_repository import (
    SqlAlchemyProductIngestionRepository,
)
from product_intelligence.infrastructure.db.session import DatabaseManager


def _make_product(
    *,
    external_id: str,
    sku: str,
    title: str,
    categories: tuple[NormalizedProductCategory, ...],
) -> NormalizedProductInput:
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
        price_amount=Decimal("49.90"),
        regular_price_amount=Decimal("49.90"),
        sale_price_amount=None,
        currency="EUR",
        stock_status="instock",
        stock_quantity=5,
        manage_stock=True,
        virtual=False,
        downloadable=False,
        attributes=None,
        category_name=categories[0].name if categories else None,
        categories=categories,
        permalink=f"https://example.test/product/{sku.lower()}/",
        source_modified_at=datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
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
            price_amount=Decimal("49.90"),
            regular_price_amount=Decimal("49.90"),
            sale_price_amount=None,
            currency="EUR",
            stock_status="instock",
            stock_quantity=5,
            manage_stock=True,
            virtual=False,
            downloadable=False,
            language_code="es",
            catalog_visibility="visible",
            description=None,
            short_description=None,
            attributes=None,
            source_modified_at=datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
            is_active=True,
            category_name=categories[0].name if categories else None,
            categories=categories,
            permalink=f"https://example.test/product/{sku.lower()}/",
        ),
        raw_payload={"id": int(external_id), "slug": sku.lower()},
    )


@pytest.mark.asyncio
async def test_category_hierarchy_source_isolation_and_exact_filtering() -> None:
    db_manager = DatabaseManager(get_settings().database_url)
    try:
        async with db_manager.session_factory() as session, session.begin():
            await session.execute(
                text(
                    """
                    TRUNCATE TABLE
                        source_product_categories,
                        source_categories,
                        source_product_url_aliases,
                        source_product_identifier_history,
                        source_products,
                        canonical_products,
                        ingestion_runs,
                        source_systems
                    RESTART IDENTITY CASCADE
                    """
                )
            )
        await _run_hierarchy_and_tax_basis_assertions(db_manager)
    finally:
        await db_manager.dispose()


async def _run_hierarchy_and_tax_basis_assertions(db_manager: DatabaseManager) -> None:
    pg_session_factory = db_manager.session_factory
    repo = SqlAlchemyProductIngestionRepository(pg_session_factory)
    reader = SqlAlchemyCatalogIntelligenceReader()

    src_a = SourceDescriptor(code="store_a_meta", name="Store A", source_type="woocommerce_rest")
    src_b = SourceDescriptor(code="store_b_meta", name="Store B", source_type="woocommerce_rest")

    cat_leaf = NormalizedProductCategory(
        external_category_id="20", name="Cables", slug="cables-a", is_primary=True
    )
    cat_other = NormalizedProductCategory(
        external_category_id="30", name="Legacy Only", slug="legacy-only", is_primary=False
    )

    await repo.import_batch(
        src_a,
        "test:store_a",
        [
            _make_product(
                external_id="1001",
                sku="SKU-A1",
                title="Cable A",
                categories=(cat_leaf, cat_other),
            )
        ],
    )
    await repo.import_batch(
        src_b,
        "test:store_b",
        [
            _make_product(
                external_id="2001",
                sku="SKU-B1",
                title="Cable B",
                categories=(
                    NormalizedProductCategory(
                        external_category_id="20",
                        name="Cables B",
                        slug="cables-b",
                        is_primary=True,
                    ),
                ),
            )
        ],
    )

    async with pg_session_factory() as session:
        runs_before = int(await session.scalar(select(func.count(IngestionRunModel.id))) or 0)
        sp_before = await session.scalar(
            select(SourceProductModel).where(SourceProductModel.sku == "SKU-A1")
        )
        assert sp_before is not None
        last_seen_before = sp_before.last_seen_at
        cat20_before = await session.scalar(
            select(SourceCategoryModel)
            .join(SourceSystemModel)
            .where(
                SourceSystemModel.code == "store_a_meta",
                SourceCategoryModel.external_category_id == "20",
            )
        )
        assert cat20_before is not None
        cat20_id_before = cat20_before.id

    # Upsert hierarchy for store_a ONLY (including ancestor 10 with 0 products, omitting 30)
    outcome = await repo.upsert_source_categories_hierarchy(
        "store_a_meta",
        [
            NormalizedCategoryMetadata("10", "Accesorios", "accesorios", None),
            NormalizedCategoryMetadata("20", "Cables", "cables-a", "10"),
        ],
        dry_run=False,
    )
    assert outcome.created_count == 1  # ancestor 10
    assert outcome.updated_count == 1  # leaf 20 got parent + hierarchy_synced_at
    assert "30" in outcome.referenced_external_category_ids

    # Verify tax basis update does not touch ingestion_runs or product timestamps
    verified_ts = datetime(2026, 12, 3, 11, 0, tzinfo=UTC)
    tax_outcome = await repo.update_source_price_tax_basis(
        "store_a_meta",
        price_tax_basis="tax_exclusive",
        provenance="woocommerce_rest:settings/tax (woocommerce_prices_include_tax=no)",
        verified_at=verified_ts,
        dry_run=False,
    )
    assert tax_outcome.changed is True
    assert tax_outcome.preserved_existing is False

    # Re-verifying unchanged value refreshes verified_at while remaining content-idempotent
    verified_ts_2 = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
    tax_reverify = await repo.update_source_price_tax_basis(
        "store_a_meta",
        price_tax_basis="tax_exclusive",
        provenance="woocommerce_rest:settings/tax (woocommerce_prices_include_tax=no)",
        verified_at=verified_ts_2,
        dry_run=False,
    )
    assert tax_reverify.changed is False
    assert tax_reverify.preserved_existing is False

    # Subsequent denied/failed probe must NOT erase previously verified metadata
    tax_denied = await repo.update_source_price_tax_basis(
        "store_a_meta",
        price_tax_basis="unspecified",
        provenance="woocommerce_rest:settings/tax unavailable (HTTP 403)",
        verified_at=None,
        dry_run=False,
    )
    assert tax_denied.changed is False
    assert tax_denied.preserved_existing is True
    assert tax_denied.effective_basis == "tax_exclusive"

    async with pg_session_factory() as session:
        src_a_row = await session.scalar(
            select(SourceSystemModel).where(SourceSystemModel.code == "store_a_meta")
        )
        assert src_a_row is not None
        assert src_a_row.price_tax_basis == "tax_exclusive"
        assert src_a_row.price_tax_basis_verified_at == verified_ts_2

    async with pg_session_factory() as session:
        runs_after = int(await session.scalar(select(func.count(IngestionRunModel.id))) or 0)
        assert runs_after == runs_before

        sp_after = await session.scalar(
            select(SourceProductModel).where(SourceProductModel.sku == "SKU-A1")
        )
        assert sp_after is not None
        assert sp_after.last_seen_at == last_seen_before

        # Existing category ID & product-category links preserved, omitted category 30 NOT deleted
        cat20_after = await session.scalar(
            select(SourceCategoryModel)
            .join(SourceSystemModel)
            .where(
                SourceSystemModel.code == "store_a_meta",
                SourceCategoryModel.external_category_id == "20",
            )
        )
        assert cat20_after is not None
        assert cat20_after.id == cat20_id_before
        link_count = int(
            await session.scalar(
                select(func.count(SourceProductCategoryModel.source_category_id)).where(
                    SourceProductCategoryModel.source_product_id == sp_after.id
                )
            )
            or 0
        )
        assert link_count == 2

        # Read context for store_a and verify hierarchy + tax basis
        ctx: AnalyticalReadContext = SqlAlchemyAnalyticalReadContext(
            session=session, cache=SliceLookupCache()
        )
        sources_a, _, cat_opts_a = await reader.load_context_sources_and_categories(
            ctx, source_code="store_a_meta"
        )
        src_a_opt = next(s for s in sources_a if s.code == "store_a_meta")
        src_b_opt = next(s for s in sources_a if s.code == "store_b_meta")
        assert src_a_opt.price_tax_basis == "tax_exclusive"
        assert src_a_opt.price_tax_basis_provenance is not None
        assert src_b_opt.price_tax_basis == "unspecified"

        by_id_a = {c.external_category_id: c for c in cat_opts_a}
        assert by_id_a["10"].hierarchy_status == "root"
        assert by_id_a["10"].hierarchy_path == "Accesorios"
        assert by_id_a["10"].product_count == 0
        assert by_id_a["20"].hierarchy_status == "resolved"
        assert by_id_a["20"].hierarchy_path == "Accesorios > Cables"
        assert by_id_a["20"].depth == 1
        assert by_id_a["20"].product_count == 1
        assert by_id_a["30"].hierarchy_status == "unknown"
        assert by_id_a["30"].hierarchy_path is None

        # Verify source isolation: store_b category 20 remains unknown
        _, _, cat_opts_b = await reader.load_context_sources_and_categories(
            ctx, source_code="store_b_meta"
        )
        by_id_b = {c.external_category_id: c for c in cat_opts_b}
        assert by_id_b["20"].hierarchy_status == "unknown"
        assert by_id_b["20"].hierarchy_path is None

        # Verify exact category filtering: selecting parent "10" does NOT include child "20" product
        src_a_info = await reader.load_source_system(ctx, source_code="store_a_meta")
        parent_products = await reader.list_filtered_source_products(
            ctx,
            source_system_id=src_a_info.id,
            source_code="store_a_meta",
            q=None,
            category=None,
            external_category_id="10",
            status=None,
            stock_status=None,
        )
        assert len(parent_products) == 0

        leaf_products = await reader.list_filtered_source_products(
            ctx,
            source_system_id=src_a_info.id,
            source_code="store_a_meta",
            q=None,
            category=None,
            external_category_id="20",
            status=None,
            stock_status=None,
        )
        assert len(leaf_products) == 1
        assert leaf_products[0].sku == "SKU-A1"

        # Verify Product Detail exposes resolved category path & price_tax_basis
        detail = await reader.get_product_detail(
            ctx,
            canonical_product_id=sp_after.canonical_product_id,
            source_code="store_a_meta",
        )
        assert detail.selected_member.price_tax_basis == "tax_exclusive"
        detail_cats = {c.external_category_id: c for c in detail.category_options}
        assert detail_cats["20"].hierarchy_path == "Accesorios > Cables"
        assert detail_cats["30"].hierarchy_status == "unknown"
