import uuid
from collections.abc import AsyncIterator
from decimal import Decimal

import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError

from product_intelligence.application.product_ingestion import ProductIngestionService
from product_intelligence.domain.products import (
    NormalizedProductInput,
    ProductValidationError,
    SourceDescriptor,
)
from product_intelligence.domain.woocommerce import normalize_woocommerce_simple_product
from product_intelligence.infrastructure.config import get_settings
from product_intelligence.infrastructure.db.models import (
    CanonicalProductModel,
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


@pytest.fixture
async def db_manager() -> AsyncIterator[DatabaseManager]:
    manager = DatabaseManager(get_settings().database_url)
    try:
        yield manager
    finally:
        await manager.dispose()


@pytest.fixture
def test_source_code() -> str:
    return f"test_woo_{uuid.uuid4().hex[:8]}"


@pytest.fixture(autouse=True)
async def cleanup_test_source(
    db_manager: DatabaseManager,
    test_source_code: str,
) -> AsyncIterator[None]:
    yield
    async with db_manager.session_factory() as session, session.begin():
        source = (
            await session.execute(
                select(SourceSystemModel).where(SourceSystemModel.code == test_source_code)
            )
        ).scalar_one_or_none()
        if source is not None:
            canonical_ids = (
                (
                    await session.execute(
                        select(SourceProductModel.canonical_product_id).where(
                            SourceProductModel.source_system_id == source.id
                        )
                    )
                )
                .scalars()
                .all()
            )
            await session.execute(
                delete(SourceProductModel).where(SourceProductModel.source_system_id == source.id)
            )
            if canonical_ids:
                await session.execute(
                    delete(CanonicalProductModel).where(CanonicalProductModel.id.in_(canonical_ids))
                )
            await session.execute(
                delete(IngestionRunModel).where(IngestionRunModel.source_system_id == source.id)
            )
            await session.execute(
                delete(SourceSystemModel).where(SourceSystemModel.id == source.id)
            )


def _sample_payload(source_code: str, *, price_first: str = "199.00") -> dict[str, object]:
    return {
        "source": {
            "code": source_code,
            "name": "Integration Test Store",
            "source_type": "woocommerce",
        },
        "products": [
            {
                "external_id": "p1",
                "sku": "SHARED-SKU",
                "title": "Test Headphones",
                "status": "publish",
                "product_type": "variable",
                "price_amount": price_first,
                "currency": "EUR",
                "stock_status": "instock",
                "category_name": "Audio",
            },
            {
                "external_id": "p2",
                "sku": "SHARED-SKU",
                "title": "Test Headphones — Black",
                "status": "publish",
                "product_type": "variation",
                "price_amount": "199.00",
                "currency": "EUR",
                "stock_status": "onbackorder",
                "category_name": "Audio",
            },
        ],
    }


async def test_import_fixture_persists_products_and_provenance(
    db_manager: DatabaseManager,
    test_source_code: str,
) -> None:
    repo = SqlAlchemyProductIngestionRepository(db_manager.session_factory)
    service = ProductIngestionService(repo)

    summary = await service.import_payload(
        _sample_payload(test_source_code),
        fixture_name="test.json",
    )

    assert summary.status == "succeeded"
    assert summary.records_total == 2
    assert summary.records_created == 2
    assert summary.records_updated == 0
    assert summary.records_unchanged == 0

    async with db_manager.session_factory() as session:
        rows = (
            (
                await session.execute(
                    select(SourceProductModel)
                    .join(SourceSystemModel)
                    .where(SourceSystemModel.code == test_source_code)
                    .order_by(SourceProductModel.external_id.asc())
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 2
        assert rows[0].sku == "SHARED-SKU"
        assert rows[1].sku == "SHARED-SKU"
        assert rows[0].canonical_product_id != rows[1].canonical_product_id
        assert rows[0].last_imported_run_id == summary.run_id


async def test_reimport_same_fixture_is_idempotent(
    db_manager: DatabaseManager,
    test_source_code: str,
) -> None:
    repo = SqlAlchemyProductIngestionRepository(db_manager.session_factory)
    service = ProductIngestionService(repo)
    payload = _sample_payload(test_source_code)

    first = await service.import_payload(payload, fixture_name="test.json")
    second = await service.import_payload(payload, fixture_name="test.json")

    assert first.records_created == 2
    assert second.records_created == 0
    assert second.records_updated == 0
    assert second.records_unchanged == 2


async def test_reimport_detects_and_updates_changed_product(
    db_manager: DatabaseManager,
    test_source_code: str,
) -> None:
    repo = SqlAlchemyProductIngestionRepository(db_manager.session_factory)
    service = ProductIngestionService(repo)

    await service.import_payload(_sample_payload(test_source_code, price_first="199.00"))
    updated = await service.import_payload(_sample_payload(test_source_code, price_first="179.00"))

    assert updated.records_created == 0
    assert updated.records_updated == 1
    assert updated.records_unchanged == 1

    async with db_manager.session_factory() as session:
        row = (
            await session.execute(
                select(SourceProductModel)
                .join(SourceSystemModel)
                .where(
                    SourceSystemModel.code == test_source_code,
                    SourceProductModel.external_id == "p1",
                )
            )
        ).scalar_one()
        assert row.price_amount == Decimal("179.00")


async def test_invalid_or_duplicate_batch_rolls_back_and_records_failed_run(
    db_manager: DatabaseManager,
    test_source_code: str,
) -> None:
    repo = SqlAlchemyProductIngestionRepository(db_manager.session_factory)
    service = ProductIngestionService(repo)

    await service.import_payload(_sample_payload(test_source_code, price_first="199.00"))

    # Duplicate external_id in batch must fail without mutating existing products
    bad_payload: dict[str, object] = {
        "source": {
            "code": test_source_code,
            "name": "Integration Test Store",
            "source_type": "woocommerce",
        },
        "products": [
            {"external_id": "p1", "title": "Changed Title", "status": "publish"},
            {"external_id": "p1", "title": "Duplicate", "status": "publish"},
        ],
    }
    with pytest.raises(ProductValidationError):
        await service.import_payload(bad_payload, fixture_name="bad.json")

    # Simulate DB constraint failure mid-batch -> atomic rollback of all writes in run
    oversized_currency = NormalizedProductInput(
        external_id="p_new",
        sku="NEW-1",
        gtin=None,
        mpn=None,
        parent_external_id=None,
        variant_attributes=None,
        title="Should Roll Back",
        status="publish",
        product_type="simple",
        price_amount=Decimal("10.00"),
        currency="TOOLONG_CURRENCY",
        stock_status="instock",
        category_name=None,
        permalink=None,
        content_hash="abc",
        raw_payload={},
    )
    with pytest.raises(SQLAlchemyError):
        await repo.import_batch(
            SourceDescriptor(
                code=test_source_code,
                name="Integration Test Store",
                source_type="woocommerce",
            ),
            "db_fail.json",
            [oversized_currency],
        )

    async with db_manager.session_factory() as session:
        product_count = len(
            (
                await session.execute(
                    select(SourceProductModel)
                    .join(SourceSystemModel)
                    .where(SourceSystemModel.code == test_source_code)
                )
            )
            .scalars()
            .all()
        )
        failed_runs = (
            (
                await session.execute(
                    select(IngestionRunModel)
                    .join(SourceSystemModel)
                    .where(
                        SourceSystemModel.code == test_source_code,
                        IngestionRunModel.status == "failed",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert product_count == 2
        assert len(failed_runs) == 1


@pytest.mark.asyncio
async def test_partial_import_preserves_untouched_product_categories_and_ids(
    db_manager: DatabaseManager,
) -> None:
    """Normalized categories preserve authoritative IDs and partial imports never wipe others."""
    test_source_code = f"woo_cat_{uuid.uuid4().hex[:8]}"
    repo = SqlAlchemyProductIngestionRepository(db_manager.session_factory)
    desc = SourceDescriptor(code=test_source_code, name="Cat Test Store", source_type="woocommerce")

    p1_raw: dict[str, object] = {
        "id": 1001,
        "sku": "CAT-A",
        "name": "PC Ordenadores Main",
        "status": "publish",
        "type": "simple",
        "price": "399.00",
        "stock_status": "instock",
        "permalink": "https://example.test/producto/pc-main-es/",
        "categories": [
            {"id": 2217, "name": "Ordenadores", "slug": "ordenadores-es"},
        ],
    }
    p2_raw: dict[str, object] = {
        "id": 1002,
        "sku": "CAT-B",
        "name": "PC Con Taras",
        "status": "publish",
        "type": "simple",
        "price": "199.00",
        "stock_status": "instock",
        "permalink": "https://example.test/producto/pc-taras-es/",
        "categories": [
            {"id": 2482, "name": "Ordenadores", "slug": "con-taras-ordenadores-es"},
            {"id": 165, "name": "Con Taras", "slug": "con-taras-es"},
        ],
    }
    norm1, err1, _ = normalize_woocommerce_simple_product(
        p1_raw, expected_language="es", currency="EUR"
    )
    norm2, err2, _ = normalize_woocommerce_simple_product(
        p2_raw, expected_language="es", currency="EUR"
    )
    assert err1 is None and err2 is None and norm1 is not None and norm2 is not None

    # 1. Full import seeds both distinct 'Ordenadores' IDs (2217 and 2482)
    s1 = await repo.import_batch(
        desc, "full_batch.json", [norm1, norm2], complete_scope=("simple", "es")
    )
    assert s1.records_created == 2

    # 2. Partial import updating ONLY p1 with secondary category ID 48; must NOT erase p2!
    p1_updated_raw = dict(p1_raw)
    p1_updated_raw["categories"] = [
        {"id": 2217, "name": "Ordenadores", "slug": "ordenadores-es"},
        {"id": 48, "name": "Kits PC", "slug": "kits-pc-es"},
    ]
    norm1_v2, err1_v2, _ = normalize_woocommerce_simple_product(
        p1_updated_raw, expected_language="es", currency="EUR"
    )
    assert err1_v2 is None and norm1_v2 is not None
    s2 = await repo.import_batch(desc, "partial_update.json", [norm1_v2], complete_scope=None)
    assert s2.records_updated == 1

    async with db_manager.session_factory() as session:
        src = await session.scalar(
            select(SourceSystemModel).where(SourceSystemModel.code == test_source_code)
        )
        assert src is not None
        cats = (
            await session.scalars(
                select(SourceCategoryModel)
                .where(SourceCategoryModel.source_system_id == src.id)
                .order_by(SourceCategoryModel.external_category_id.asc())
            )
        ).all()
        assert {(c.external_category_id, c.name, c.slug) for c in cats} == {
            ("165", "Con Taras", "con-taras-es"),
            ("2217", "Ordenadores", "ordenadores-es"),
            ("2482", "Ordenadores", "con-taras-ordenadores-es"),
            ("48", "Kits PC", "kits-pc-es"),
        }

        links = (
            await session.execute(
                select(
                    SourceProductModel.external_id,
                    SourceCategoryModel.external_category_id,
                    SourceProductCategoryModel.is_primary,
                )
                .join(
                    SourceProductCategoryModel,
                    SourceProductCategoryModel.source_product_id == SourceProductModel.id,
                )
                .join(
                    SourceCategoryModel,
                    SourceCategoryModel.id == SourceProductCategoryModel.source_category_id,
                )
                .where(SourceProductModel.source_system_id == src.id)
                .order_by(
                    SourceProductModel.external_id.asc(),
                    SourceProductCategoryModel.position.asc(),
                )
            )
        ).all()
        assert [(r.external_id, r.external_category_id, r.is_primary) for r in links] == [
            ("1001", "2217", True),
            ("1001", "48", False),
            ("1002", "2482", True),
            ("1002", "165", False),
        ]

    # 3. Complete import omitting p2 deactivates p2 without wiping its historical category links
    s3 = await repo.import_batch(
        desc, "complete_prune.json", [norm1_v2], complete_scope=("simple", "es")
    )
    assert s3.records_unchanged == 1
    assert s3.records_deactivated == 1

    async with db_manager.session_factory() as session:
        p2_row = await session.scalar(
            select(SourceProductModel)
            .join(SourceSystemModel)
            .where(
                SourceSystemModel.code == test_source_code,
                SourceProductModel.external_id == "1002",
            )
        )
        assert p2_row is not None and p2_row.is_active is False
        p2_cats = (
            await session.scalars(
                select(SourceCategoryModel.external_category_id)
                .join(SourceProductCategoryModel)
                .where(SourceProductCategoryModel.source_product_id == p2_row.id)
            )
        ).all()
        assert set(p2_cats) == {"2482", "165"}
