import uuid
from collections.abc import AsyncIterator

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, select

from product_intelligence.application.product_ingestion import ProductIngestionService
from product_intelligence.infrastructure.config import get_settings
from product_intelligence.infrastructure.db.models import (
    CanonicalProductModel,
    IngestionRunModel,
    SourceProductModel,
    SourceSystemModel,
)
from product_intelligence.infrastructure.db.product_repository import (
    SqlAlchemyProductIngestionRepository,
)
from product_intelligence.infrastructure.db.session import DatabaseManager


@pytest.fixture
def api_test_source() -> str:
    return f"api_woo_{uuid.uuid4().hex[:8]}"


@pytest.fixture
async def seeded_products(api_test_source: str) -> AsyncIterator[str]:
    manager = DatabaseManager(get_settings().database_url)
    repo = SqlAlchemyProductIngestionRepository(manager.session_factory)
    service = ProductIngestionService(repo)
    await service.import_payload(
        {
            "source": {
                "code": api_test_source,
                "name": "API Test Store",
                "source_type": "woocommerce",
            },
            "products": [
                {
                    "external_id": "201",
                    "sku": "ALP-01",
                    "title": "Alpha Speaker",
                    "status": "publish",
                    "price_amount": "150.00",
                    "currency": "EUR",
                    "stock_status": "instock",
                    "category_name": "Audio",
                },
                {
                    "external_id": "202",
                    "sku": "BET-02",
                    "title": "Beta Microphone",
                    "status": "draft",
                    "price_amount": None,
                    "currency": "EUR",
                    "stock_status": "outofstock",
                    "category_name": "Audio",
                },
                {
                    "external_id": "203",
                    "sku": "GAM-03",
                    "title": "Gamma Stand",
                    "status": "publish",
                    "price_amount": "35.00",
                    "currency": "EUR",
                    "stock_status": "onbackorder",
                    "category_name": "Accessories",
                },
            ],
        },
        fixture_name="api_test.json",
    )
    try:
        yield api_test_source
    finally:
        async with manager.session_factory() as session, session.begin():
            source = (
                await session.execute(
                    select(SourceSystemModel).where(SourceSystemModel.code == api_test_source)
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
                    delete(SourceProductModel).where(
                        SourceProductModel.source_system_id == source.id
                    )
                )
                if canonical_ids:
                    await session.execute(
                        delete(CanonicalProductModel).where(
                            CanonicalProductModel.id.in_(canonical_ids)
                        )
                    )
                await session.execute(
                    delete(IngestionRunModel).where(IngestionRunModel.source_system_id == source.id)
                )
                await session.execute(
                    delete(SourceSystemModel).where(SourceSystemModel.id == source.id)
                )
        await manager.dispose()


async def test_list_products_deterministic_pagination(
    client: AsyncClient,
    seeded_products: str,
) -> None:
    page1 = await client.get(
        "/api/v1/products",
        params={"source_code": seeded_products, "page": 1, "page_size": 2},
    )
    page2 = await client.get(
        "/api/v1/products",
        params={"source_code": seeded_products, "page": 2, "page_size": 2},
    )

    assert page1.status_code == 200
    assert page2.status_code == 200
    body1 = page1.json()
    body2 = page2.json()

    assert body1["total"] == 3
    assert body1["total_pages"] == 2
    assert [item["title"] for item in body1["items"]] == ["Alpha Speaker", "Beta Microphone"]
    assert [item["title"] for item in body2["items"]] == ["Gamma Stand"]
    assert body1["items"][0]["last_imported_at"] is not None


async def test_list_products_search_and_filters(
    client: AsyncClient,
    seeded_products: str,
) -> None:
    by_sku = await client.get(
        "/api/v1/products",
        params={"source_code": seeded_products, "q": "BET-02"},
    )
    assert by_sku.status_code == 200
    assert by_sku.json()["total"] == 1
    assert by_sku.json()["items"][0]["external_id"] == "202"

    by_status = await client.get(
        "/api/v1/products",
        params={
            "source_code": seeded_products,
            "status": "publish",
            "stock_status": "onbackorder",
        },
    )
    assert by_status.status_code == 200
    assert by_status.json()["total"] == 1
    assert by_status.json()["items"][0]["title"] == "Gamma Stand"


async def test_list_products_rejects_invalid_query_params(client: AsyncClient) -> None:
    bad_page = await client.get("/api/v1/products", params={"page": 0})
    assert bad_page.status_code == 422

    bad_size = await client.get("/api/v1/products", params={"page_size": 101})
    assert bad_size.status_code == 422

    bad_status = await client.get("/api/v1/products", params={"status": "unknown"})
    assert bad_status.status_code == 422
