"""Integration tests for primary image ingestion, media host updates, and offline backfill."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

import pytest
from sqlalchemy import func, select

from product_intelligence.application.woocommerce_sync import WooCommerceSyncService
from product_intelligence.domain.woocommerce import (
    WooCommercePage,
    WooCommerceRestClient,
    WooCommerceSourceConfig,
)
from product_intelligence.infrastructure.config import get_settings
from product_intelligence.infrastructure.db.models import (
    IngestionRunModel,
    SourceProductIdentifierHistoryModel,
    SourceProductModel,
    SourceSystemModel,
)
from product_intelligence.infrastructure.db.product_repository import (
    SqlAlchemyProductIngestionRepository,
)
from product_intelligence.infrastructure.db.session import DatabaseManager


class _FakeWooClient(WooCommerceRestClient):
    def __init__(self, items: Sequence[dict[str, object]]) -> None:
        self._items = list(items)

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
        if page > 1:
            return WooCommercePage(page=page, items=[], total=len(self._items), total_pages=1)
        return WooCommercePage(
            page=1,
            items=self._items,
            total=len(self._items),
            total_pages=1,
        )


def _sample_woo_item(
    *,
    ext_id: int = 7001,
    sku: str = "IMG-TEST-01",
    images: Sequence[Mapping[str, object]] | None = None,
) -> dict[str, object]:
    return {
        "id": ext_id,
        "name": "Refurbished ThinkPad T14",
        "type": "simple",
        "status": "publish",
        "sku": sku,
        "price": "349.00",
        "stock_status": "instock",
        "permalink": "https://mirror-local.ddev.site/producto/thinkpad-t14/",
        "categories": [{"id": 11, "name": "Laptops", "slug": "laptops"}],
        "images": [dict(img) for img in images] if images is not None else [],
    }


@pytest.mark.asyncio
async def test_sync_image_lifecycle_and_media_host_independence() -> None:
    db_manager = DatabaseManager(get_settings().database_url)
    try:
        await _run_sync_image_lifecycle(db_manager)
    finally:
        await db_manager.dispose()


async def _run_sync_image_lifecycle(db_manager: DatabaseManager) -> None:
    repo = SqlAlchemyProductIngestionRepository(db_manager.session_factory)
    initial_images = [
        {
            "id": 9001,
            "src": "https://mirror-local.ddev.site/wp-content/uploads/t14.jpg",
            "thumbnail": "https://mirror-local.ddev.site/wp-content/uploads/t14-324x243.jpg",
            "alt": "ThinkPad T14",
        }
    ]
    cfg_local = WooCommerceSourceConfig(
        source_code="img_lifecycle_store",
        source_name="Image Lifecycle Store",
        base_url="https://mirror-local.ddev.site",
        consumer_key="ck",
        consumer_secret="cs",
        canonical_hosts=("store.example.test",),
        local_hosts=("mirror-local.ddev.site",),
        media_delivery_host=None,
    )

    # 1. Initial sync without media_delivery_host preserves local host URLs
    svc = WooCommerceSyncService(repo, _FakeWooClient([_sample_woo_item(images=initial_images)]))
    res1 = await svc.sync(cfg_local, mode="complete")
    assert res1.created_count == 1

    async with db_manager.session_factory() as session:
        sp = await session.scalar(
            select(SourceProductModel).where(SourceProductModel.external_id == "7001")
        )
        assert sp is not None
        assert sp.primary_image_url == "https://mirror-local.ddev.site/wp-content/uploads/t14.jpg"
        assert (
            sp.primary_thumbnail_url
            == "https://mirror-local.ddev.site/wp-content/uploads/t14-324x243.jpg"
        )
        assert sp.primary_image_alt == "ThinkPad T14"
        assert sp.primary_image_external_id == "9001"
        first_seen = sp.first_seen_at
        initial_hash = sp.content_hash

    # 2. Configure media_delivery_host and re-sync same payload -> NOT counted as updated!
    cfg_public = WooCommerceSourceConfig(
        source_code="img_lifecycle_store",
        source_name="Image Lifecycle Store",
        base_url="https://mirror-local.ddev.site",
        consumer_key="ck",
        consumer_secret="cs",
        canonical_hosts=("store.example.test",),
        local_hosts=("mirror-local.ddev.site",),
        media_delivery_host="media.example.test",
    )
    res2 = await svc.sync(cfg_public, mode="complete")
    assert res2.updated_count == 0
    assert res2.unchanged_count == 1

    async with db_manager.session_factory() as session:
        sp = await session.scalar(
            select(SourceProductModel).where(SourceProductModel.external_id == "7001")
        )
        assert sp is not None
        assert sp.primary_image_url == "https://media.example.test/wp-content/uploads/t14.jpg"
        assert (
            sp.primary_thumbnail_url
            == "https://media.example.test/wp-content/uploads/t14-324x243.jpg"
        )
        assert sp.content_hash == initial_hash
        assert sp.first_seen_at == first_seen
        # raw_payload retains original source media URL untouched
        assert (
            sp.raw_payload["images"][0]["src"]
            == "https://mirror-local.ddev.site/wp-content/uploads/t14.jpg"
        )

    # 3. Replace image at source -> updates columns and counts as updated
    replaced_images = [
        {
            "id": 9002,
            "src": "https://mirror-local.ddev.site/wp-content/uploads/t14-v2.jpg",
            "thumbnail": "https://mirror-local.ddev.site/wp-content/uploads/t14-v2-324x243.jpg",
            "alt": "ThinkPad T14 Gen 2",
        }
    ]
    svc_rep = WooCommerceSyncService(
        repo, _FakeWooClient([_sample_woo_item(images=replaced_images)])
    )
    res3 = await svc_rep.sync(cfg_public, mode="complete")
    assert res3.updated_count == 1

    async with db_manager.session_factory() as session:
        sp = await session.scalar(
            select(SourceProductModel).where(SourceProductModel.external_id == "7001")
        )
        assert sp is not None
        assert sp.primary_image_url == "https://media.example.test/wp-content/uploads/t14-v2.jpg"
        assert sp.primary_image_external_id == "9002"

    # 4. Remove image at source -> clears all 4 columns to None
    svc_empty = WooCommerceSyncService(repo, _FakeWooClient([_sample_woo_item(images=[])]))
    res4 = await svc_empty.sync(cfg_public, mode="complete")
    assert res4.updated_count == 1

    async with db_manager.session_factory() as session:
        sp = await session.scalar(
            select(SourceProductModel).where(SourceProductModel.external_id == "7001")
        )
        assert sp is not None
        assert sp.primary_image_url is None
        assert sp.primary_thumbnail_url is None
        assert sp.primary_image_alt is None
        assert sp.primary_image_external_id is None


@pytest.mark.asyncio
async def test_offline_backfill_idempotency_and_provenance_preservation() -> None:
    db_manager = DatabaseManager(get_settings().database_url)
    try:
        await _run_offline_backfill(db_manager)
    finally:
        await db_manager.dispose()


async def _run_offline_backfill(db_manager: DatabaseManager) -> None:
    repo = SqlAlchemyProductIngestionRepository(db_manager.session_factory)
    items = [
        _sample_woo_item(
            ext_id=8001,
            sku="BF-VALID",
            images=[
                {
                    "id": 111,
                    "src": "https://bf-local.ddev.site/wp-content/uploads/bf1.jpg",
                    "thumbnail": "https://bf-local.ddev.site/wp-content/uploads/bf1-300x225.jpg",
                    "alt": "BF Valid",
                }
            ],
        ),
        _sample_woo_item(ext_id=8002, sku="BF-MISSING", images=[]),
        _sample_woo_item(
            ext_id=8003,
            sku="BF-INVALID",
            images=[{"id": 113, "src": "javascript:alert(1)"}],
        ),
    ]
    cfg = WooCommerceSourceConfig(
        source_code="bf_store",
        source_name="Backfill Store",
        base_url="https://bf-local.ddev.site",
        consumer_key="ck",
        consumer_secret="cs",
        local_hosts=("bf-local.ddev.site",),
        media_delivery_host="cdn.bf.example.test",
    )
    svc = WooCommerceSyncService(repo, _FakeWooClient(items))
    await svc.sync(cfg, mode="complete")

    # Simulate pre-migration rows: null out image columns + assign stale pre-image content_hash
    async with db_manager.session_factory() as session, session.begin():
        rows = list(
            (
                await session.execute(
                    select(SourceProductModel)
                    .join(SourceSystemModel)
                    .where(SourceSystemModel.code == "bf_store")
                )
            )
            .scalars()
            .all()
        )
        before_meta: dict[
            str, tuple[datetime, datetime, int | None, datetime | None, dict[str, Any]]
        ] = {}
        for r in rows:
            before_meta[r.external_id] = (
                r.first_seen_at,
                r.last_seen_at,
                r.last_imported_run_id,
                r.source_modified_at,
                r.raw_payload,
            )
            r.primary_image_url = None
            r.primary_thumbnail_url = None
            r.primary_image_alt = None
            r.primary_image_external_id = None
            if r.external_id == "8001":
                r.content_hash = "0" * 64

        run_count_before = int(
            (await session.execute(select(func.count(IngestionRunModel.id)))).scalar_one()
        )
        hist_count_before = int(
            (
                await session.execute(select(func.count(SourceProductIdentifierHistoryModel.id)))
            ).scalar_one()
        )

    # 1. Dry run reports changes without writing
    dry = await repo.backfill_product_images(source_code="bf_store", dry_run=True, batch_size=2)
    assert dry.dry_run is True
    assert dry.eligible_count == 3
    assert dry.populated_count == 1
    assert dry.missing_count == 1
    assert dry.invalid_count == 1
    assert dry.failed_count == 0

    async with db_manager.session_factory() as session:
        sp1 = await session.scalar(
            select(SourceProductModel).where(SourceProductModel.external_id == "8001")
        )
        assert sp1 is not None and sp1.primary_image_url is None

    # 2. Applied run populates image columns and recomputes consistent hash
    applied = await repo.backfill_product_images(
        source_code="bf_store", dry_run=False, batch_size=2
    )
    assert applied.dry_run is False
    assert applied.populated_count == 1
    assert applied.hashes_updated_count == 1
    assert applied.failed_count == 0

    # 3. Second applied run is completely idempotent
    rerun = await repo.backfill_product_images(source_code="bf_store", dry_run=False, batch_size=2)
    assert rerun.populated_count == 0
    assert rerun.unchanged_count == 3
    assert rerun.hashes_updated_count == 0

    # 4. Verify provenance untouched and subsequent sync reports 0 updates!
    async with db_manager.session_factory() as session:
        rows_after = list(
            (
                await session.execute(
                    select(SourceProductModel)
                    .join(SourceSystemModel)
                    .where(SourceSystemModel.code == "bf_store")
                )
            )
            .scalars()
            .all()
        )
        for r in rows_after:
            fs, ls, run_id, sm, rp = before_meta[r.external_id]
            assert r.first_seen_at == fs
            assert r.last_seen_at == ls
            assert r.last_imported_run_id == run_id
            assert r.source_modified_at == sm
            assert r.raw_payload == rp
            if r.external_id == "8001":
                assert (
                    r.primary_image_url == "https://cdn.bf.example.test/wp-content/uploads/bf1.jpg"
                )
                assert (
                    r.primary_thumbnail_url
                    == "https://cdn.bf.example.test/wp-content/uploads/bf1-300x225.jpg"
                )
        run_count_after = int(
            (await session.execute(select(func.count(IngestionRunModel.id)))).scalar_one()
        )
        hist_count_after = int(
            (
                await session.execute(select(func.count(SourceProductIdentifierHistoryModel.id)))
            ).scalar_one()
        )
        assert run_count_after == run_count_before
        assert hist_count_after == hist_count_before

    post_sync = await svc.sync(cfg, mode="complete")
    assert post_sync.updated_count == 0
    assert post_sync.unchanged_count == 3


@pytest.mark.asyncio
async def test_phase2_comparison_and_reconciliation_image_fields() -> None:
    """Verify Phase 2 image metadata on product comparison and reconciliation candidate APIs."""
    from datetime import date

    from httpx import ASGITransport, AsyncClient

    from product_intelligence.infrastructure.db.models import MatchCandidateModel
    from product_intelligence.main import create_app

    db_manager = DatabaseManager(get_settings().database_url)
    try:
        repo = SqlAlchemyProductIngestionRepository(db_manager.session_factory)
        cfg_a = WooCommerceSourceConfig(
            source_code="phase2_img_store_a",
            source_name="Phase 2 Store A",
            base_url="https://a-local.ddev.site",
            consumer_key="ck",
            consumer_secret="cs",
            local_hosts=("a-local.ddev.site",),
            media_delivery_host="media-a.example.test",
        )
        cfg_b = WooCommerceSourceConfig(
            source_code="phase2_img_store_b",
            source_name="Phase 2 Store B",
            base_url="https://b-local.ddev.site",
            consumer_key="ck",
            consumer_secret="cs",
            local_hosts=("b-local.ddev.site",),
            media_delivery_host="media-b.example.test",
        )
        items_a = [
            _sample_woo_item(
                ext_id=9101,
                sku="P2-A1",
                images=[
                    {
                        "id": 501,
                        "src": "https://a-local.ddev.site/wp-content/uploads/a1-full.jpg",
                        "thumbnail": "https://a-local.ddev.site/wp-content/uploads/a1-324x243.jpg",
                        "alt": "Store A Laptop 1",
                    }
                ],
            ),
            _sample_woo_item(ext_id=9102, sku="P2-A2-NOIMG", images=[]),
        ]
        items_b = [
            _sample_woo_item(
                ext_id=9201,
                sku="P2-B1",
                images=[
                    {
                        "id": 601,
                        "src": "https://b-local.ddev.site/wp-content/uploads/b1-full.jpg",
                        "thumbnail": "https://b-local.ddev.site/wp-content/uploads/b1-324x243.jpg",
                        "alt": "Store B Monitor 1",
                    }
                ],
            ),
            _sample_woo_item(
                ext_id=9202,
                sku="P2-B2-SHARED",
                images=[
                    {
                        "id": 602,
                        "src": "https://media-a.example.test/wp-content/uploads/a1-full.jpg",
                        "thumbnail": "https://media-a.example.test/wp-content/uploads/a1-324x243.jpg",
                        "alt": "Shared Photo",
                    }
                ],
            ),
        ]
        await WooCommerceSyncService(repo, _FakeWooClient(items_a)).sync(cfg_a, mode="complete")
        await WooCommerceSyncService(repo, _FakeWooClient(items_b)).sync(cfg_b, mode="complete")

        async with db_manager.session_factory() as session, session.begin():
            a1 = await session.scalar(
                select(SourceProductModel).where(SourceProductModel.external_id == "9101")
            )
            a2 = await session.scalar(
                select(SourceProductModel).where(SourceProductModel.external_id == "9102")
            )
            b1 = await session.scalar(
                select(SourceProductModel).where(SourceProductModel.external_id == "9201")
            )
            b2 = await session.scalar(
                select(SourceProductModel).where(SourceProductModel.external_id == "9202")
            )
            assert a1 and a2 and b1 and b2
            a1_canon_id, a2_canon_id = a1.canonical_product_id, a2.canonical_product_id
            # Create 3 candidates: different images, identical images, one-side missing
            c_diff = MatchCandidateModel(
                left_source_product_id=a1.id,
                right_source_product_id=b1.id,
                rule_name="phase2_diff_img",
                confidence_score=0.91,
                status="pending",
                evidence={"case": "different"},
            )
            c_same = MatchCandidateModel(
                left_source_product_id=a1.id,
                right_source_product_id=b2.id,
                rule_name="phase2_same_img",
                confidence_score=0.88,
                status="pending",
                evidence={"case": "identical"},
            )
            c_missing = MatchCandidateModel(
                left_source_product_id=a2.id,
                right_source_product_id=b1.id,
                rule_name="phase2_one_missing",
                confidence_score=0.77,
                status="pending",
                evidence={"case": "one_missing"},
            )
            session.add_all([c_diff, c_same, c_missing])

        app = create_app()
        app.state.db_manager = db_manager
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            today = date.today().isoformat()
            comp_resp = await client.post(
                "/api/v1/intelligence/comparisons/products",
                json={
                    "source_code": "phase2_img_store_a",
                    "targets": [
                        {"canonical_product_id": a1_canon_id},
                        {"canonical_product_id": a2_canon_id},
                    ],
                    "date_from": today,
                    "date_to": today,
                },
            )
            assert comp_resp.status_code == 200, comp_resp.text
            comp_data = comp_resp.json()
            by_cid = {p["canonical_product_id"]: p for p in comp_data["products"]}
            assert (
                by_cid[a1_canon_id]["primary_image_url"]
                == "https://media-a.example.test/wp-content/uploads/a1-full.jpg"
            )
            assert (
                by_cid[a1_canon_id]["primary_thumbnail_url"]
                == "https://media-a.example.test/wp-content/uploads/a1-324x243.jpg"
            )
            assert by_cid[a1_canon_id]["primary_image_alt"] == "Store A Laptop 1"
            assert by_cid[a1_canon_id]["primary_image_external_id"] == "501"
            assert by_cid[a2_canon_id]["primary_image_url"] is None
            assert by_cid[a2_canon_id]["primary_thumbnail_url"] is None

            cand_resp = await client.get(
                "/api/v1/reconciliation/candidates/page",
                params={"limit": 50},
            )
            assert cand_resp.status_code == 200, cand_resp.text
            by_rule = {item["rule_name"]: item for item in cand_resp.json()["items"]}
            assert (
                by_rule["phase2_diff_img"]["left_primary_thumbnail_url"]
                == "https://media-a.example.test/wp-content/uploads/a1-324x243.jpg"
            )
            assert (
                by_rule["phase2_diff_img"]["right_primary_thumbnail_url"]
                == "https://media-b.example.test/wp-content/uploads/b1-324x243.jpg"
            )
            assert (
                by_rule["phase2_same_img"]["left_primary_thumbnail_url"]
                == "https://media-a.example.test/wp-content/uploads/a1-324x243.jpg"
            )
            assert (
                by_rule["phase2_same_img"]["right_primary_thumbnail_url"]
                == "https://media-a.example.test/wp-content/uploads/a1-324x243.jpg"
            )
            assert by_rule["phase2_one_missing"]["left_primary_thumbnail_url"] is None
            assert (
                by_rule["phase2_one_missing"]["right_primary_thumbnail_url"]
                == "https://media-b.example.test/wp-content/uploads/b1-324x243.jpg"
            )
    finally:
        await db_manager.dispose()
