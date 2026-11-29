import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal, Protocol, cast

ProductStatus = Literal["publish", "draft", "private", "archived"]
ProductType = Literal["simple", "variable", "variation", "grouped", "external"]
StockStatus = Literal["instock", "outofstock", "onbackorder"]
IngestionStatus = Literal["running", "succeeded", "failed"]
SkuNormalizationPolicy = Literal["exact_trimmed", "upper_trimmed"]


@dataclass(frozen=True, slots=True)
class NormalizedProductCategory:
    """Normalized source-scoped product category membership."""

    external_category_id: str
    name: str
    slug: str | None = None
    is_primary: bool = False
    is_authoritative_id: bool = True


def extract_categories_from_payload(
    *,
    category_name: str | None,
    raw_payload: Mapping[str, object] | None = None,
) -> tuple[NormalizedProductCategory, ...]:
    """Extract normalized category memberships from raw payload with name fallback."""
    out: list[NormalizedProductCategory] = []
    seen_ext_ids: set[str] = set()
    raw_cats = raw_payload.get("categories") if raw_payload is not None else None
    if isinstance(raw_cats, list):
        for entry in cast(list[object], raw_cats):
            if not isinstance(entry, dict):
                continue
            entry_map = cast(dict[str, object], entry)
            raw_name = entry_map.get("name")
            if not isinstance(raw_name, str) or not raw_name.strip():
                continue
            cleaned_name = raw_name.strip()[:255]
            raw_id = entry_map.get("id")
            if raw_id is not None and not isinstance(raw_id, bool) and str(raw_id).strip():
                ext_id = str(raw_id).strip()[:128]
                is_auth = True
            else:
                ext_id = f"name:{cleaned_name}"[:128]
                is_auth = False
            if ext_id in seen_ext_ids:
                continue
            seen_ext_ids.add(ext_id)
            raw_slug = entry_map.get("slug")
            slug = (
                raw_slug.strip()[:255] if isinstance(raw_slug, str) and raw_slug.strip() else None
            )
            out.append(
                NormalizedProductCategory(
                    external_category_id=ext_id,
                    name=cleaned_name,
                    slug=slug,
                    is_primary=(len(out) == 0),
                    is_authoritative_id=is_auth,
                )
            )
    if out:
        return tuple(out)
    if category_name and category_name.strip():
        cleaned = category_name.strip()
        return (
            NormalizedProductCategory(
                external_category_id=f"name:{cleaned}"[:128],
                name=cleaned[:255],
                slug=None,
                is_primary=True,
                is_authoritative_id=False,
            ),
        )
    return ()


class ProductValidationError(ValueError):
    """Raised when an imported product batch fails domain validation."""


def normalize_optional_code(value: str | None) -> str | None:
    """Trim identifier whitespace and normalize empty strings to None."""
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned if cleaned else None


def normalize_sku(sku: str | None) -> str | None:
    """Trim SKU whitespace and normalize empty strings to None."""
    return normalize_optional_code(sku)


def normalize_sku_with_policy(
    sku: str | None,
    policy: SkuNormalizationPolicy = "exact_trimmed",
) -> str | None:
    """Normalize a SKU under an explicit source-scoped normalization policy."""
    cleaned = normalize_optional_code(sku)
    if cleaned is None:
        return None
    if policy == "upper_trimmed":
        return cleaned.upper()
    return cleaned


def normalize_variant_attributes(attrs: dict[str, str] | None) -> dict[str, str] | None:
    """Normalize variant attribute keys and values to lowercase trimmed strings."""
    if not attrs:
        return None
    cleaned = {
        k.strip().lower(): v.strip().lower() for k, v in attrs.items() if k.strip() and v.strip()
    }
    return dict(sorted(cleaned.items())) if cleaned else None


def compute_product_content_hash(
    *,
    sku: str | None,
    gtin: str | None = None,
    mpn: str | None = None,
    dcatalogo_id: str | None = None,
    parent_external_id: str | None = None,
    variant_attributes: dict[str, str] | None = None,
    title: str,
    status: ProductStatus,
    product_type: ProductType,
    price_amount: Decimal | None,
    regular_price_amount: Decimal | None = None,
    sale_price_amount: Decimal | None = None,
    currency: str,
    stock_status: StockStatus,
    stock_quantity: int | None = None,
    manage_stock: bool | None = None,
    virtual: bool = False,
    downloadable: bool = False,
    language_code: str | None = None,
    catalog_visibility: str | None = None,
    description: str | None = None,
    short_description: str | None = None,
    attributes: list[dict[str, object]] | None = None,
    source_modified_at: datetime | None = None,
    is_active: bool = True,
    category_name: str | None,
    categories: tuple[NormalizedProductCategory, ...] = (),
    permalink: str | None,
) -> str:
    """Compute a deterministic SHA-256 hash of normalized product attributes."""
    canonical_payload: dict[str, object] = {
        "sku": sku,
        "gtin": gtin,
        "mpn": mpn,
        "parent_external_id": parent_external_id,
        "variant_attributes": variant_attributes,
        "title": title,
        "status": status,
        "product_type": product_type,
        "price_amount": f"{price_amount:.2f}" if price_amount is not None else None,
        "currency": currency,
        "stock_status": stock_status,
        "category_name": category_name,
        "permalink": permalink,
    }
    optional_extras: dict[str, object] = {
        "dcatalogo_id": dcatalogo_id,
        "regular_price_amount": (
            f"{regular_price_amount:.2f}" if regular_price_amount is not None else None
        ),
        "sale_price_amount": (
            f"{sale_price_amount:.2f}" if sale_price_amount is not None else None
        ),
        "stock_quantity": stock_quantity,
        "manage_stock": manage_stock,
        "virtual": virtual if virtual else None,
        "downloadable": downloadable if downloadable else None,
        "language_code": language_code,
        "catalog_visibility": catalog_visibility,
        "description": description,
        "short_description": short_description,
        "attributes": attributes,
        "source_modified_at": (
            source_modified_at.isoformat() if source_modified_at is not None else None
        ),
        "is_active": False if not is_active else None,
        "categories": (
            [
                {
                    "external_category_id": c.external_category_id,
                    "name": c.name,
                    "slug": c.slug,
                    "is_primary": c.is_primary,
                }
                for c in categories
            ]
            if categories
            else None
        ),
    }
    for key, val in optional_extras.items():
        if val is not None:
            canonical_payload[key] = val
    serialized = json.dumps(canonical_payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class SourceDescriptor:
    """Identifies an external source system."""

    code: str
    name: str
    source_type: str
    canonical_hosts: tuple[str, ...] = ()
    local_hosts: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class NormalizedProductInput:
    """Validated and normalized product record ready for persistence."""

    external_id: str
    sku: str | None
    title: str
    status: ProductStatus
    product_type: ProductType
    price_amount: Decimal | None
    currency: str
    stock_status: StockStatus
    category_name: str | None
    permalink: str | None
    content_hash: str
    raw_payload: dict[str, object]
    gtin: str | None = None
    mpn: str | None = None
    dcatalogo_id: str | None = None
    parent_external_id: str | None = None
    variant_attributes: dict[str, str] | None = None
    language_code: str | None = None
    catalog_visibility: str | None = None
    description: str | None = None
    short_description: str | None = None
    regular_price_amount: Decimal | None = None
    sale_price_amount: Decimal | None = None
    stock_quantity: int | None = None
    manage_stock: bool | None = None
    virtual: bool = False
    downloadable: bool = False
    attributes: list[dict[str, object]] | None = None
    source_modified_at: datetime | None = None
    is_active: bool = True
    categories: tuple[NormalizedProductCategory, ...] = ()


@dataclass(frozen=True, slots=True)
class IngestionSummary:
    """Result summary of an ingestion run."""

    run_id: int
    source_code: str
    status: IngestionStatus
    records_total: int
    records_created: int
    records_updated: int
    records_unchanged: int
    records_skipped: int = 0
    records_deactivated: int = 0
    identifier_conflicts: int = 0
    error_summary: str | None = None


@dataclass(frozen=True, slots=True)
class CatalogDiffReport:
    """Read-only difference report comparing incoming products against existing PIP records."""

    source_code: str
    incoming_total: int
    created_external_ids: tuple[str, ...]
    changed_external_ids: tuple[str, ...]
    unchanged_external_ids: tuple[str, ...]
    deactivated_candidate_external_ids: tuple[str, ...]
    missing_existing_external_ids: tuple[str, ...]
    dry_run: bool = True


@dataclass(frozen=True, slots=True)
class ProductListQuery:
    """Validated query parameters for listing products."""

    page: int = 1
    page_size: int = 10
    q: str | None = None
    status: ProductStatus | None = None
    source_code: str | None = None
    stock_status: StockStatus | None = None
    allowed_source_codes: tuple[str, ...] | None = None


@dataclass(frozen=True, slots=True)
class SourceSummary:
    """Lightweight source metadata for UI filters."""

    code: str
    name: str
    source_type: str


@dataclass(frozen=True, slots=True)
class ProductListItem:
    """Read-model projection of a source product with canonical & run provenance."""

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


@dataclass(frozen=True, slots=True)
class ProductListPage:
    """Paginated product list response."""

    items: Sequence[ProductListItem]
    total: int
    page: int
    page_size: int
    total_pages: int
    sources: Sequence[SourceSummary]


class ProductIngestionRepository(Protocol):
    """Port for atomic product batch persistence and failure recording."""

    async def import_batch(
        self,
        source: SourceDescriptor,
        fixture_name: str,
        products: Sequence[NormalizedProductInput],
        *,
        records_skipped: int = 0,
        complete_scope: tuple[str, str] | None = None,
    ) -> IngestionSummary:
        """Persist a validated product batch atomically and return run counts."""
        ...

    async def preview_import_diff(
        self,
        source_code: str,
        products: Sequence[NormalizedProductInput],
        *,
        complete_scope: tuple[str, str] | None = None,
    ) -> CatalogDiffReport:
        """Compute read-only created/changed/unchanged/deactivated counts without writing."""
        ...

    async def record_failed_run(
        self,
        source: SourceDescriptor,
        fixture_name: str,
        total_records: int,
        error_summary: str,
    ) -> int:
        """Persist a failed ingestion run record without mutating products."""
        ...


class ProductQueryRepository(Protocol):
    """Port for querying persisted source products."""

    async def list_products(self, query: ProductListQuery) -> ProductListPage:
        """Return a deterministic, paginated list of source products."""
        ...
