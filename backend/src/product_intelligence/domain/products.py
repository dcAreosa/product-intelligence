import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal, Protocol, cast
from urllib.parse import urlsplit, urlunsplit

from product_intelligence.domain.sync import SyncExecutionFence

ProductStatus = Literal["publish", "draft", "private", "archived"]
ProductType = Literal["simple", "variable", "variation", "grouped", "external"]
StockStatus = Literal["instock", "outofstock", "onbackorder"]
IngestionStatus = Literal["running", "succeeded", "failed"]
SkuNormalizationPolicy = Literal["exact_trimmed", "upper_trimmed"]
ImageExtractionStatus = Literal["populated", "missing", "invalid"]

MAX_MEDIA_URL_LENGTH = 1024
MAX_THUMBNAIL_SRCSET_WIDTH = 450
_MEDIA_HOST_RE = re.compile(
    r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)(?:\.(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?))*(?::[0-9]{1,5})?$"
)
_SAFE_LOCAL_ASSET_RE = re.compile(r"^/demo-media/[a-zA-Z0-9._/-]+$")


@dataclass(frozen=True, slots=True)
class PrimaryProductImage:
    """Source-agnostic normalized primary image and thumbnail metadata for a source product."""

    image_url: str | None = None
    thumbnail_url: str | None = None
    alt: str | None = None
    external_id: str | None = None


def _has_control_or_space_chars(value: str) -> bool:
    return any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in value)


def normalize_media_host(value: str | None) -> str | None:
    """Validate and normalize an explicit media delivery host (hostname with optional port)."""
    if value is None:
        return None
    cleaned = value.strip().lower()
    if not cleaned:
        return None
    if _has_control_or_space_chars(cleaned) or "://" in cleaned or "/" in cleaned or "@" in cleaned:
        raise ValueError(f"Invalid media_delivery_host '{value}': must be a bare host[:port].")
    if "*" in cleaned or not _MEDIA_HOST_RE.match(cleaned):
        raise ValueError(f"Invalid media_delivery_host '{value}': malformed hostname.")
    if ":" in cleaned:
        _, port_str = cleaned.rsplit(":", 1)
        port_num = int(port_str)
        if port_num < 1 or port_num > 65535:
            raise ValueError(f"Invalid media_delivery_host '{value}': port out of range.")
    return cleaned


def normalize_media_url(
    raw_url: str | None,
    *,
    local_hosts: Sequence[str] = (),
    media_delivery_host: str | None = None,
) -> str | None:
    """Validate and normalize a media asset URL while preserving exact asset filenames/paths.

    Distinct from source-identity page URL normalization: never appends trailing slashes
    or lowercases asset paths, and rewrites configured ``local_hosts`` only when an
    explicit ``media_delivery_host`` is supplied.
    """
    if raw_url is None:
        return None
    cleaned = raw_url.strip()
    if not cleaned or len(cleaned) > MAX_MEDIA_URL_LENGTH:
        return None
    if _has_control_or_space_chars(cleaned):
        return None

    # Allow strictly scoped offline synthetic assets served from same-origin /demo-media/
    if cleaned.startswith("/"):
        if ".." in cleaned or "//" in cleaned or "?" in cleaned or "#" in cleaned:
            return None
        return cleaned if _SAFE_LOCAL_ASSET_RE.match(cleaned) else None

    parsed = urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in ("https", "http"):
        return None
    if parsed.username is not None or parsed.password is not None or parsed.fragment:
        return None
    if not parsed.hostname:
        return None
    host = parsed.hostname.lower()
    if not _MEDIA_HOST_RE.match(host):
        return None
    if not parsed.path or parsed.path == "/":
        return None

    norm_local_hosts = {h.strip().lower() for h in local_hosts if h and h.strip()}
    is_local_host = host in norm_local_hosts or host in ("localhost", "127.0.0.1")
    if scheme == "http" and not is_local_host:
        return None

    target_netloc = parsed.netloc.lower()
    target_scheme = scheme
    validated_delivery_host = normalize_media_host(media_delivery_host)
    if validated_delivery_host is not None and host in norm_local_hosts:
        target_scheme = "https"
        target_netloc = validated_delivery_host

    rebuilt = urlunsplit((target_scheme, target_netloc, parsed.path, parsed.query, ""))
    if len(rebuilt) > MAX_MEDIA_URL_LENGTH:
        return None
    return rebuilt


def media_identity_fingerprint(
    url: str | None,
    *,
    local_hosts: Sequence[str] = (),
    media_delivery_host: str | None = None,
) -> str | None:
    """Extract an asset identity fingerprint for content hashing.

    Normalizes away configured ``local_hosts`` and ``media_delivery_host`` (so deployment
    host rewrites are never misinterpreted as source product modifications) while
    preserving genuine upstream non-local origins so real CDN/origin changes are detected.
    """
    if url is None:
        return None
    cleaned = url.strip()
    if not cleaned:
        return None
    if cleaned.startswith("/"):
        return cleaned
    parsed = urlsplit(cleaned)
    if not parsed.path:
        return None
    path_and_query = f"{parsed.path}?{parsed.query}" if parsed.query else parsed.path
    host = (parsed.hostname or "").lower()
    netloc = parsed.netloc.lower()
    managed_hosts = {h.strip().lower() for h in local_hosts if h and h.strip()}
    validated_delivery_host = normalize_media_host(media_delivery_host)
    if validated_delivery_host is not None:
        managed_hosts.add(validated_delivery_host)
        managed_hosts.add(validated_delivery_host.split(":", 1)[0])
    if host in managed_hosts or netloc in managed_hosts:
        return f"<delivery-host>{path_and_query}"
    return f"{netloc}{path_and_query}" if netloc else path_and_query


def _select_srcset_thumbnail(
    srcset: object,
    *,
    local_hosts: Sequence[str] = (),
    media_delivery_host: str | None = None,
) -> str | None:
    """Select the largest valid srcset candidate <= MAX_THUMBNAIL_SRCSET_WIDTH (450w)."""
    if not isinstance(srcset, str) or not srcset.strip():
        return None
    best_width = -1
    best_url: str | None = None
    for part in srcset.split(","):
        tokens = part.strip().split()
        if len(tokens) < 2:
            continue
        candidate_url, descriptor = tokens[0], tokens[1].lower()
        if not descriptor.endswith("w"):
            continue
        width_str = descriptor[:-1]
        if not width_str.isdigit():
            continue
        width = int(width_str)
        if width <= 0 or width > MAX_THUMBNAIL_SRCSET_WIDTH:
            continue
        normalized = normalize_media_url(
            candidate_url,
            local_hosts=local_hosts,
            media_delivery_host=media_delivery_host,
        )
        if normalized is not None and width > best_width:
            best_width = width
            best_url = normalized
    return best_url


def extract_primary_image_from_payload(
    raw_payload: Mapping[str, object] | None,
    *,
    local_hosts: Sequence[str] = (),
    media_delivery_host: str | None = None,
) -> tuple[PrimaryProductImage, ImageExtractionStatus]:
    """Extract normalized primary image & thumbnail metadata from WooCommerce or generic payloads.

    Strict thumbnail policy:
    1. Prefer source-provided ``thumbnail`` field.
    2. Else select largest valid ``srcset`` candidate <= 450w.
    3. Never fall back to full-resolution ``src`` for thumbnail_url.
    """
    if not raw_payload:
        return PrimaryProductImage(), "missing"

    # 1. Standard WooCommerce REST v3 `images` list
    raw_images = raw_payload.get("images")
    if isinstance(raw_images, list):
        images_list = cast(list[object], raw_images)
        if not images_list:
            return PrimaryProductImage(), "missing"
        first = images_list[0]
        if not isinstance(first, dict):
            return PrimaryProductImage(), "invalid"
        first_map = cast(dict[str, object], first)

        raw_src = first_map.get("src")
        raw_thumb = first_map.get("thumbnail")
        raw_srcset = first_map.get("srcset")
        raw_alt = first_map.get("alt")
        raw_ext_id = first_map.get("id")

        image_url = (
            normalize_media_url(
                raw_src,
                local_hosts=local_hosts,
                media_delivery_host=media_delivery_host,
            )
            if isinstance(raw_src, str)
            else None
        )
        thumbnail_url = (
            normalize_media_url(
                raw_thumb,
                local_hosts=local_hosts,
                media_delivery_host=media_delivery_host,
            )
            if isinstance(raw_thumb, str)
            else None
        )
        if thumbnail_url is None:
            thumbnail_url = _select_srcset_thumbnail(
                raw_srcset,
                local_hosts=local_hosts,
                media_delivery_host=media_delivery_host,
            )

        alt = raw_alt.strip()[:255] if isinstance(raw_alt, str) and raw_alt.strip() else None
        external_id = (
            str(raw_ext_id).strip()[:128]
            if raw_ext_id is not None
            and not isinstance(raw_ext_id, bool)
            and str(raw_ext_id).strip()
            else None
        )

        if image_url is None and thumbnail_url is None:
            has_any_raw = any(
                isinstance(v, str) and v.strip() for v in (raw_src, raw_thumb, raw_srcset)
            )
            return PrimaryProductImage(), ("invalid" if has_any_raw else "missing")

        return (
            PrimaryProductImage(
                image_url=image_url,
                thumbnail_url=thumbnail_url,
                alt=alt,
                external_id=external_id,
            ),
            "populated",
        )

    # 2. Source-agnostic / fixture top-level fields
    has_generic_keys = any(
        k in raw_payload
        for k in (
            "primary_image_url",
            "primary_thumbnail_url",
            "primary_image_alt",
            "primary_image_external_id",
        )
    )
    if not has_generic_keys:
        return PrimaryProductImage(), "missing"

    raw_main = raw_payload.get("primary_image_url")
    raw_th = raw_payload.get("primary_thumbnail_url")
    raw_alt_g = raw_payload.get("primary_image_alt")
    raw_id_g = raw_payload.get("primary_image_external_id")

    image_url = (
        normalize_media_url(
            raw_main,
            local_hosts=local_hosts,
            media_delivery_host=media_delivery_host,
        )
        if isinstance(raw_main, str)
        else None
    )
    thumbnail_url = (
        normalize_media_url(
            raw_th,
            local_hosts=local_hosts,
            media_delivery_host=media_delivery_host,
        )
        if isinstance(raw_th, str)
        else None
    )
    alt = raw_alt_g.strip()[:255] if isinstance(raw_alt_g, str) and raw_alt_g.strip() else None
    external_id = (
        str(raw_id_g).strip()[:128]
        if raw_id_g is not None and not isinstance(raw_id_g, bool) and str(raw_id_g).strip()
        else None
    )
    if image_url is None and thumbnail_url is None:
        has_any_raw = any(isinstance(v, str) and v.strip() for v in (raw_main, raw_th))
        return PrimaryProductImage(), ("invalid" if has_any_raw else "missing")
    return (
        PrimaryProductImage(
            image_url=image_url,
            thumbnail_url=thumbnail_url,
            alt=alt,
            external_id=external_id,
        ),
        "populated",
    )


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
    primary_image_url: str | None = None,
    primary_thumbnail_url: str | None = None,
    primary_image_alt: str | None = None,
    primary_image_external_id: str | None = None,
    local_hosts: Sequence[str] = (),
    media_delivery_host: str | None = None,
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
        "primary_image_fingerprint": media_identity_fingerprint(
            primary_image_url,
            local_hosts=local_hosts,
            media_delivery_host=media_delivery_host,
        ),
        "primary_thumbnail_fingerprint": media_identity_fingerprint(
            primary_thumbnail_url,
            local_hosts=local_hosts,
            media_delivery_host=media_delivery_host,
        ),
        "primary_image_alt": primary_image_alt,
        "primary_image_external_id": primary_image_external_id,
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
    media_delivery_host: str | None = None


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
    primary_image_url: str | None = None
    primary_thumbnail_url: str | None = None
    primary_image_alt: str | None = None
    primary_image_external_id: str | None = None


@dataclass(frozen=True, slots=True)
class ProductImageBackfillReport:
    """Summary counters for an offline, idempotent product image backfill run."""

    source_codes: tuple[str, ...]
    dry_run: bool
    eligible_count: int
    populated_count: int
    unchanged_count: int
    missing_count: int
    invalid_count: int
    failed_count: int
    cleared_count: int = 0
    hashes_updated_count: int = 0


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
    primary_image_url: str | None = None
    primary_thumbnail_url: str | None = None
    primary_image_alt: str | None = None
    primary_image_external_id: str | None = None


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
        fence: SyncExecutionFence | None = None,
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
