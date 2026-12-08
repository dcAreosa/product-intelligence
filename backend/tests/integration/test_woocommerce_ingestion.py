import uuid
from collections.abc import AsyncIterator, Sequence
from datetime import datetime

import pytest
from sqlalchemy import delete, select

from product_intelligence.application.reconciliation_service import ReconciliationService
from product_intelligence.application.woocommerce_sync import WooCommerceSyncService
from product_intelligence.domain.woocommerce import (
    WooCommercePage,
    WooCommerceRestClient,
    WooCommerceSourceConfig,
    WooCommerceTransportError,
)
from product_intelligence.infrastructure.config import get_settings
from product_intelligence.infrastructure.db.models import (
    CanonicalProductModel,
    IngestionRunModel,
    MatchCandidateModel,
    SourceProductModel,
    SourceSystemModel,
)
from product_intelligence.infrastructure.db.product_repository import (
    SqlAlchemyProductIngestionRepository,
)
from product_intelligence.infrastructure.db.reconciliation_repository import (
    SqlAlchemyReconciliationRepository,
)
from product_intelligence.infrastructure.db.session import DatabaseManager


@pytest.fixture
async def db_manager() -> AsyncIterator[DatabaseManager]:
    manager = DatabaseManager(get_settings().database_url)
    try:
        yield manager
    finally:
        await manager.dispose()


async def _cleanup_sources(db_manager: DatabaseManager, source_codes: list[str]) -> None:
    async with db_manager.session_factory() as session, session.begin():
        src_ids = (
            (
                await session.execute(
                    select(SourceSystemModel.id).where(SourceSystemModel.code.in_(source_codes))
                )
            )
            .scalars()
            .all()
        )
        if not src_ids:
            return
        sp_rows = (
            await session.execute(
                select(SourceProductModel.id, SourceProductModel.canonical_product_id).where(
                    SourceProductModel.source_system_id.in_(src_ids)
                )
            )
        ).all()
        sp_ids = [r[0] for r in sp_rows]
        canon_ids = list({r[1] for r in sp_rows})
        if sp_ids:
            await session.execute(
                delete(MatchCandidateModel).where(
                    MatchCandidateModel.left_source_product_id.in_(sp_ids)
                    | MatchCandidateModel.right_source_product_id.in_(sp_ids)
                )
            )
            await session.execute(
                delete(SourceProductModel).where(SourceProductModel.id.in_(sp_ids))
            )
        if canon_ids:
            await session.execute(
                delete(CanonicalProductModel).where(CanonicalProductModel.id.in_(canon_ids))
            )
        await session.execute(
            delete(IngestionRunModel).where(IngestionRunModel.source_system_id.in_(src_ids))
        )
        await session.execute(delete(SourceSystemModel).where(SourceSystemModel.id.in_(src_ids)))


class _FakeWooClient(WooCommerceRestClient):
    def __init__(
        self, pages: dict[int, WooCommercePage], *, fail_on_page: int | None = None
    ) -> None:
        self._pages = pages
        self._fail_on_page = fail_on_page

    async def fetch_products_page(
        self,
        *,
        page: int,
        per_page: int,
        product_type: str,
        language: str,
        modified_after: datetime | None = None,
        modified_before: datetime | None = None,
        fields: Sequence[str] | None = None,
    ) -> WooCommercePage:
        if self._fail_on_page == page:
            raise WooCommerceTransportError("Simulated network failure on page 2")
        return self._pages.get(page, WooCommercePage(page=page, items=[], total=0, total_pages=1))


def _woo_item(
    item_id: int,
    *,
    sku: str | None = "SYN-100",
    item_type: str = "simple",
    permalink: str = "https://zoca.example.test/producto/item/",
    price: str = "40.0000",
    dcatalogo_id: str = "DCAT-100",
) -> dict[str, object]:
    return {
        "id": item_id,
        "name": f"Product {item_id}",
        "type": item_type,
        "status": "publish",
        "catalog_visibility": "visible",
        "sku": sku or "",
        "global_unique_id": "",
        "price": price,
        "regular_price": price,
        "sale_price": "",
        "stock_status": "instock",
        "stock_quantity": 10,
        "manage_stock": True,
        "virtual": False,
        "downloadable": False,
        "permalink": permalink,
        "categories": [{"id": 1, "name": "Laptops"}],
        "attributes": [{"name": "RAM", "slug": "pa_ram_size", "options": ["8 GB"]}],
        "meta_data": [
            {"key": "dcatalogo_id", "value": dcatalogo_id},
            {"key": "mpn", "value": f"MPN-{item_id}"},
        ],
        "date_modified_gmt": "2026-10-15T09:20:00",
    }


def _cfg(code: str, name: str, base_url: str) -> WooCommerceSourceConfig:
    return WooCommerceSourceConfig(
        source_code=code,
        source_name=name,
        base_url=base_url,
        consumer_key="ck_test",
        consumer_secret="cs_test",
        per_page=2,
    )


async def test_woocommerce_sample_complete_idempotency_and_scope_preservation(
    db_manager: DatabaseManager,
) -> None:
    repo = SqlAlchemyProductIngestionRepository(db_manager.session_factory)
    src_code = f"zoca_test_{uuid.uuid4().hex[:8]}"
    zoca_cfg = _cfg(src_code, "Zoca WooCommerce (B2C)", "https://zoca.example.test")
    try:
        # Page 1 has: 1 valid ES simple, 1 bundle (skip), 1 EN translation (skip)
        # Page 2 has: 2 valid ES simples (one sharing duplicate SKU SYN-100)
        pages_initial = {
            1: WooCommercePage(
                page=1,
                items=[
                    _woo_item(101, sku="SYN-100"),
                    _woo_item(102, sku="SYN-BDL", item_type="bundle"),
                    _woo_item(
                        103,
                        sku="SYN-100",
                        permalink="https://zoca.example.test/en/producto/item-en/",
                    ),
                ],
                total=5,
                total_pages=2,
            ),
            2: WooCommercePage(
                page=2,
                items=[
                    _woo_item(104, sku="SYN-100"),  # duplicate SKU in ES
                    _woo_item(105, sku=None),  # missing SKU
                ],
                total=5,
                total_pages=2,
            ),
        }

        # 1. Sample mode (limit=1): imports only 1, does NOT mark anything absent
        sample_svc = WooCommerceSyncService(repo, _FakeWooClient(pages_initial))
        sample_res = await sample_svc.sync(zoca_cfg, mode="sample", sample_limit=1)
        assert sample_res.imported_count == 1
        assert sample_res.created_count == 1
        assert sample_res.deactivated_count == 0

        # 2. Complete mode: imports all 3 ES simples, skips 2 (bundle + EN), detects dup/missing SKU
        complete_svc = WooCommerceSyncService(repo, _FakeWooClient(pages_initial))
        res1 = await complete_svc.sync(zoca_cfg, mode="complete")
        assert res1.imported_count == 3
        assert res1.created_count == 2
        assert res1.unchanged_count == 1
        assert res1.skipped_count == 2
        assert res1.skip_reasons == {"unsupported_type:bundle": 1, "non_target_language:en": 1}
        assert res1.duplicate_skus == ["SYN-100"]
        assert res1.missing_sku_count == 1
        assert res1.pagination_complete is True

        # 3. Reimport complete: 100% idempotent, canonical_product_id preserved
        res2 = await complete_svc.sync(zoca_cfg, mode="complete")
        assert res2.created_count == 0
        assert res2.updated_count == 0
        assert res2.unchanged_count == 3

        async with db_manager.session_factory() as session:
            rows = (
                (
                    await session.execute(
                        select(SourceProductModel)
                        .join(SourceSystemModel)
                        .where(SourceSystemModel.code == src_code)
                        .order_by(SourceProductModel.external_id)
                    )
                )
                .scalars()
                .all()
            )
            assert len(rows) == 3
            canonical_ids_before = {r.external_id: r.canonical_product_id for r in rows}

        # 4. Complete mode with 105 absent + 101 price updated -> 105 deactivated, 101 preserved
        pages_updated = {
            1: WooCommercePage(
                page=1,
                items=[
                    _woo_item(101, sku="SYN-100", price="45.0000"),
                    _woo_item(104, sku="SYN-100"),
                ],
                total=2,
                total_pages=1,
            )
        }
        res3 = await WooCommerceSyncService(repo, _FakeWooClient(pages_updated)).sync(
            zoca_cfg, mode="complete"
        )
        assert res3.updated_count == 1
        assert res3.unchanged_count == 1
        assert res3.deactivated_count == 1

        async with db_manager.session_factory() as session:
            rows = (
                (
                    await session.execute(
                        select(SourceProductModel)
                        .join(SourceSystemModel)
                        .where(SourceSystemModel.code == src_code)
                        .order_by(SourceProductModel.external_id)
                    )
                )
                .scalars()
                .all()
            )
            by_ext = {r.external_id: r for r in rows}
            assert by_ext["101"].canonical_product_id == canonical_ids_before["101"]
            assert by_ext["101"].is_active is True
            assert by_ext["105"].is_active is False

        # 5. Complete mode with 105 returning -> reactivates is_active=True & preserves canonical ID
        pages_reactivated = {
            1: WooCommercePage(
                page=1,
                items=[
                    _woo_item(101, sku="SYN-100", price="45.0000"),
                    _woo_item(104, sku="SYN-100"),
                    _woo_item(105, sku=None),
                ],
                total=3,
                total_pages=1,
            )
        }
        res4 = await WooCommerceSyncService(repo, _FakeWooClient(pages_reactivated)).sync(
            zoca_cfg, mode="complete"
        )
        assert res4.updated_count == 1
        assert res4.unchanged_count == 2
        assert res4.deactivated_count == 0
        async with db_manager.session_factory() as session:
            row_105 = (
                await session.execute(
                    select(SourceProductModel)
                    .join(SourceSystemModel)
                    .where(
                        SourceSystemModel.code == src_code,
                        SourceProductModel.external_id == "105",
                    )
                )
            ).scalar_one()
            assert row_105.is_active is True
            assert row_105.canonical_product_id == canonical_ids_before["105"]
    finally:
        await _cleanup_sources(db_manager, [src_code])


async def test_incomplete_pagination_rolls_back_and_records_failed_run(
    db_manager: DatabaseManager,
) -> None:
    repo = SqlAlchemyProductIngestionRepository(db_manager.session_factory)
    src_code = f"digalco_test_{uuid.uuid4().hex[:8]}"
    cfg = _cfg(src_code, "Digalco WooCommerce (B2B)", "https://digalco.example.test")
    try:
        pages = {
            1: WooCommercePage(
                page=1,
                items=[_woo_item(201, sku="DGL-201")],
                total=2,
                total_pages=2,
            )
        }
        await WooCommerceSyncService(
            repo,
            _FakeWooClient(
                {
                    1: pages[1],
                    2: WooCommercePage(
                        page=2, items=[_woo_item(202, sku="DGL-202")], total=2, total_pages=2
                    ),
                }
            ),
        ).sync(cfg, mode="complete")

        failing_svc = WooCommerceSyncService(repo, _FakeWooClient(pages, fail_on_page=2))
        with pytest.raises(WooCommerceTransportError):
            await failing_svc.sync(cfg, mode="complete")

        async with db_manager.session_factory() as session:
            rows = (
                (
                    await session.execute(
                        select(SourceProductModel)
                        .join(SourceSystemModel)
                        .where(SourceSystemModel.code == src_code)
                    )
                )
                .scalars()
                .all()
            )
            assert all(r.is_active is True for r in rows)
            failed_runs = (
                (
                    await session.execute(
                        select(IngestionRunModel)
                        .join(SourceSystemModel)
                        .where(
                            SourceSystemModel.code == src_code,
                            IngestionRunModel.status == "failed",
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert len(failed_runs) == 1
    finally:
        await _cleanup_sources(db_manager, [src_code])


async def test_source_isolation_between_zoca_and_digalco(db_manager: DatabaseManager) -> None:
    repo = SqlAlchemyProductIngestionRepository(db_manager.session_factory)
    zoca_code = f"zoca_iso_{uuid.uuid4().hex[:8]}"
    digalco_code = f"digalco_iso_{uuid.uuid4().hex[:8]}"
    zoca_cfg = _cfg(zoca_code, "Zoca WooCommerce (B2C)", "https://zoca.example.test")
    digalco_cfg = _cfg(digalco_code, "Digalco WooCommerce (B2B)", "https://digalco.example.test")
    try:
        shared_sku = f"SHARED-{uuid.uuid4().hex[:6]}"
        shared_sku_page_zoca = {
            1: WooCommercePage(
                page=1,
                items=[_woo_item(101, sku=shared_sku, dcatalogo_id="DCAT-999")],
                total=1,
                total_pages=1,
            )
        }
        shared_sku_page_digalco = {
            1: WooCommercePage(
                page=1,
                items=[
                    _woo_item(
                        101,
                        sku=shared_sku,
                        dcatalogo_id="DCAT-999",
                        permalink="https://digalco.example.test/tienda/item/",
                    )
                ],
                total=1,
                total_pages=1,
            )
        }

        await WooCommerceSyncService(repo, _FakeWooClient(shared_sku_page_zoca)).sync(
            zoca_cfg, mode="complete"
        )
        await WooCommerceSyncService(repo, _FakeWooClient(shared_sku_page_digalco)).sync(
            digalco_cfg, mode="complete"
        )

        async with db_manager.session_factory() as session:
            products: Sequence[SourceProductModel] = (
                (
                    await session.execute(
                        select(SourceProductModel)
                        .join(SourceSystemModel)
                        .where(SourceSystemModel.code.in_([zoca_code, digalco_code]))
                    )
                )
                .scalars()
                .all()
            )
            assert len(products) == 2
            assert len({p.canonical_product_id for p in products}) == 2

        rec_service = ReconciliationService(
            SqlAlchemyReconciliationRepository(db_manager.session_factory)
        )
        report = await rec_service.generate_candidates()
        assert report.evaluated_pairs >= 1
    finally:
        await _cleanup_sources(db_manager, [zoca_code, digalco_code])


async def test_woocommerce_dry_run_diff_and_pagination_drift_guard(
    db_manager: DatabaseManager,
) -> None:
    repo = SqlAlchemyProductIngestionRepository(db_manager.session_factory)
    src_code = f"woo_dry_{uuid.uuid4().hex[:8]}"
    cfg = _cfg(src_code, "Zoca WooCommerce (B2C)", "https://zoca.example.test")
    try:
        # 1. Seed initial complete snapshot: 101 and 102
        initial_pages = {
            1: WooCommercePage(
                page=1,
                items=[_woo_item(101, sku="SKU-101"), _woo_item(102, sku="SKU-102")],
                total=2,
                total_pages=1,
            )
        }
        await WooCommerceSyncService(repo, _FakeWooClient(initial_pages)).sync(cfg, mode="complete")

        # 2. Dry-run complete scan:
        # - 101 modified price
        # - 103 created
        # - 102 missing -> deactivated candidate
        # - 101 duplicated across pages + unexpected WPML fallback (/fr/)
        dry_pages = {
            1: WooCommercePage(
                page=1,
                items=[
                    _woo_item(101, sku="SKU-101", price="55.0000"),
                    _woo_item(
                        999,
                        sku="SKU-FR",
                        permalink="https://zoca.example.test/fr/produit/fallback-fr/",
                    ),
                ],
                total=4,
                total_pages=2,
            ),
            2: WooCommercePage(
                page=2,
                items=[
                    _woo_item(101, sku="SKU-101", price="55.0000"),  # duplicate external_id
                    _woo_item(103, sku="SKU-103"),
                ],
                total=4,
                total_pages=2,
            ),
        }
        dry_res = await WooCommerceSyncService(repo, _FakeWooClient(dry_pages)).sync(
            cfg, mode="complete", dry_run=True
        )
        assert dry_res.dry_run is True
        assert dry_res.status == "dry_run"
        assert dry_res.created_count == 1
        assert dry_res.updated_count == 1
        assert dry_res.unchanged_count == 0
        assert dry_res.deactivated_count == 0
        assert dry_res.deactivated_candidate_external_ids == ["102"]
        assert dry_res.duplicate_external_ids == ["101"]
        assert dry_res.unexpected_fallback_languages == {"fr": 1}

        # Confirm ZERO mutations happened during dry-run
        async with db_manager.session_factory() as session:
            products = (
                (
                    await session.execute(
                        select(SourceProductModel)
                        .join(SourceSystemModel)
                        .where(SourceSystemModel.code == src_code)
                        .order_by(SourceProductModel.external_id)
                    )
                )
                .scalars()
                .all()
            )
            assert [p.external_id for p in products] == ["101", "102"]
            assert all(p.is_active for p in products)

        # 3. Mid-pagination header drift (total changes 2 -> 3 on page 2) aborts cleanly
        drift_pages = {
            1: WooCommercePage(
                page=1, items=[_woo_item(101, sku="SKU-101")], total=2, total_pages=2
            ),
            2: WooCommercePage(
                page=2, items=[_woo_item(102, sku="SKU-102")], total=3, total_pages=2
            ),
        }
        with pytest.raises(WooCommerceTransportError, match="Inconsistent pagination headers"):
            await WooCommerceSyncService(repo, _FakeWooClient(drift_pages)).sync(
                cfg, mode="complete"
            )
    finally:
        await _cleanup_sources(db_manager, [src_code])
