from datetime import datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel

from product_intelligence.api.dependencies import ProductQueryServiceDep
from product_intelligence.domain.products import (
    ProductListQuery,
    ProductStatus,
    ProductType,
    StockStatus,
)

router = APIRouter(prefix="/products", tags=["products"])


class SourceSummaryResponse(BaseModel):
    """Source system metadata returned for filter controls."""

    code: str
    name: str
    source_type: str


class ProductItemResponse(BaseModel):
    """Typed product read-model response item."""

    id: int
    canonical_product_id: int
    source_code: str
    source_name: str
    external_id: str
    sku: str | None
    gtin: str | None
    mpn: str | None
    parent_external_id: str | None
    variant_attributes: dict[str, str] | None
    title: str
    status: ProductStatus
    product_type: ProductType
    price_amount: Decimal | None
    currency: str
    stock_status: StockStatus
    category_name: str | None
    permalink: str | None
    first_seen_at: datetime
    last_seen_at: datetime
    last_imported_at: datetime | None
    primary_image_url: str | None = None
    primary_thumbnail_url: str | None = None
    primary_image_alt: str | None = None
    primary_image_external_id: str | None = None


class ProductListResponse(BaseModel):
    """Paginated list of source products."""

    items: list[ProductItemResponse]
    total: int
    page: int
    page_size: int
    total_pages: int
    sources: list[SourceSummaryResponse]


@router.get(
    "",
    response_model=ProductListResponse,
    summary="List imported source products",
)
async def list_products(
    query_service: ProductQueryServiceDep,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 10,
    q: Annotated[str | None, Query(max_length=120)] = None,
    status: ProductStatus | None = None,
    source_code: Annotated[str | None, Query(max_length=64)] = None,
    stock_status: StockStatus | None = None,
) -> ProductListResponse:
    """Return a paginated, filtered list of source products with provenance."""
    result = await query_service.list_products(
        ProductListQuery(
            page=page,
            page_size=page_size,
            q=q.strip() if q and q.strip() else None,
            status=status,
            source_code=source_code.strip() if source_code and source_code.strip() else None,
            stock_status=stock_status,
        )
    )
    return ProductListResponse(
        items=[
            ProductItemResponse(
                id=item.id,
                canonical_product_id=item.canonical_product_id,
                source_code=item.source_code,
                source_name=item.source_name,
                external_id=item.external_id,
                sku=item.sku,
                gtin=item.gtin,
                mpn=item.mpn,
                parent_external_id=item.parent_external_id,
                variant_attributes=item.variant_attributes,
                title=item.title,
                status=item.status,
                product_type=item.product_type,
                price_amount=item.price_amount,
                currency=item.currency,
                stock_status=item.stock_status,
                category_name=item.category_name,
                permalink=item.permalink,
                first_seen_at=item.first_seen_at,
                last_seen_at=item.last_seen_at,
                last_imported_at=item.last_imported_at,
                primary_image_url=item.primary_image_url,
                primary_thumbnail_url=item.primary_thumbnail_url,
                primary_image_alt=item.primary_image_alt,
                primary_image_external_id=item.primary_image_external_id,
            )
            for item in result.items
        ],
        total=result.total,
        page=result.page,
        page_size=result.page_size,
        total_pages=result.total_pages,
        sources=[
            SourceSummaryResponse(
                code=s.code,
                name=s.name,
                source_type=s.source_type,
            )
            for s in result.sources
        ],
    )
