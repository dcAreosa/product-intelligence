from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Literal, Protocol, cast
from urllib.parse import urlparse

from product_intelligence.domain.categories import PriceTaxBasis
from product_intelligence.domain.products import (
    NormalizedProductInput,
    ProductStatus,
    StockStatus,
    compute_product_content_hash,
    extract_categories_from_payload,
    extract_primary_image_from_payload,
    normalize_optional_code,
    normalize_sku,
)

SyncMode = Literal["sample", "complete", "modified_since"]

_NON_DEFAULT_LANG_PREFIXES: tuple[str, ...] = ("en", "fr", "it", "pt-pt")
_ALLOWED_STATUSES: frozenset[str] = frozenset({"publish", "private", "draft"})
_ALLOWED_STOCK_STATUSES: frozenset[str] = frozenset({"instock", "outofstock", "onbackorder"})

WOOCOMMERCE_RAW_PAYLOAD_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "id",
        "slug",
        "type",
        "status",
        "lang",
        "translations",
        "permalink",
        "date_modified_gmt",
        "images",
        "categories",
    }
)
WOOCOMMERCE_RAW_IMAGE_ALLOWED_KEYS: tuple[str, ...] = (
    "id",
    "src",
    "thumbnail",
    "srcset",
    "alt",
)
WOOCOMMERCE_RAW_CATEGORY_ALLOWED_KEYS: tuple[str, ...] = (
    "id",
    "name",
    "slug",
)


@dataclass(frozen=True, slots=True)
class PayloadSanitationReport:
    """Summary of a dry-run or executed WooCommerce raw_payload sanitation pass."""

    source_code: str
    dry_run: bool
    scanned_products: int
    eligible_products: int
    updated_products: int
    unchanged_products: int
    bytes_before: int
    bytes_after: int
    bytes_saved: int
    removed_top_level_key_counts: dict[str, int] = field(default_factory=dict[str, int])
    removed_meta_key_counts: dict[str, int] = field(default_factory=dict[str, int])


def _sanitize_scalar(value: object) -> str | int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned if cleaned else None
    return None


def _sanitize_translations_map(raw_translations: object) -> dict[str, str] | None:
    if not isinstance(raw_translations, Mapping):
        return None
    mapping = cast(Mapping[object, object], raw_translations)
    sanitized: dict[str, str] = {}
    for k, v in mapping.items():
        if not isinstance(k, str):
            continue
        lang_key = k.strip().lower()
        if not lang_key or v is None or isinstance(v, bool):
            continue
        val_str = str(v).strip()
        if val_str:
            sanitized[lang_key] = val_str
    if not sanitized:
        return None
    return dict(sorted(sanitized.items()))


def _sanitize_primary_image_list(raw_images: object) -> list[dict[str, object]] | None:
    if not isinstance(raw_images, list):
        return None
    images_list = cast(list[object], raw_images)
    if not images_list:
        return []
    first = images_list[0]
    if not isinstance(first, Mapping):
        return None
    first_map = cast(Mapping[object, object], first)
    sanitized_img: dict[str, object] = {}
    for key in WOOCOMMERCE_RAW_IMAGE_ALLOWED_KEYS:
        val = first_map.get(key)
        if key == "id":
            scalar = _sanitize_scalar(val)
            if scalar is not None:
                sanitized_img[key] = scalar
        elif isinstance(val, str):
            cleaned = val.strip()
            if cleaned:
                sanitized_img[key] = cleaned
    return [sanitized_img] if sanitized_img else []


def _sanitize_categories_list(raw_categories: object) -> list[dict[str, object]] | None:
    if not isinstance(raw_categories, list):
        return None
    cats_list = cast(list[object], raw_categories)
    sanitized_cats: list[dict[str, object]] = []
    for entry in cats_list:
        if not isinstance(entry, Mapping):
            continue
        entry_map = cast(Mapping[object, object], entry)
        sanitized_entry: dict[str, object] = {}
        for key in WOOCOMMERCE_RAW_CATEGORY_ALLOWED_KEYS:
            val = entry_map.get(key)
            if key == "id":
                scalar = _sanitize_scalar(val)
                if scalar is not None:
                    sanitized_entry[key] = scalar
            elif isinstance(val, str):
                cleaned = val.strip()
                if cleaned:
                    sanitized_entry[key] = cleaned
        if sanitized_entry:
            sanitized_cats.append(sanitized_entry)
    return sanitized_cats


def sanitize_woocommerce_raw_payload(raw: Mapping[str, object] | None) -> dict[str, object]:
    """Return a minimal, deterministic allowlist projection of a WooCommerce product payload.

    Excludes all unknown top-level keys and all ``meta_data`` entries by default.
    Structured commercial identifiers (``dcatalogo_id``, ``gtin``, ``mpn``), descriptions,
    prices, stock, and attributes are extracted into dedicated columns before sanitation.
    """
    if not raw:
        return {}
    result: dict[str, object] = {}

    for scalar_key in ("id", "slug", "type", "status", "lang", "permalink", "date_modified_gmt"):
        if scalar_key in raw:
            val = _sanitize_scalar(raw.get(scalar_key))
            if val is not None:
                result[scalar_key] = val

    if "translations" in raw:
        t_map = _sanitize_translations_map(raw.get("translations"))
        if t_map is not None:
            result["translations"] = t_map

    if "images" in raw:
        imgs = _sanitize_primary_image_list(raw.get("images"))
        if imgs is not None:
            result["images"] = imgs

    if "categories" in raw:
        cats = _sanitize_categories_list(raw.get("categories"))
        if cats is not None:
            result["categories"] = cats

    return result


class WooCommerceTransportError(RuntimeError):
    """Raised when the WooCommerce REST API cannot be reached or returns an invalid response."""


@dataclass(frozen=True, slots=True)
class WooCommerceSourceConfig:
    """Read-only connection and scope configuration for a WooCommerce store."""

    source_code: str
    source_name: str
    base_url: str
    consumer_key: str
    consumer_secret: str
    currency: str = "EUR"
    language_code: str = "es"
    per_page: int = 50
    timeout_seconds: float = 20.0
    max_retries: int = 3
    verify_ssl: bool = True
    request_delay_seconds: float = 0.0
    canonical_hosts: tuple[str, ...] = ()
    local_hosts: tuple[str, ...] = ()
    media_delivery_host: str | None = None

    def __repr__(self) -> str:
        return (
            "WooCommerceSourceConfig("
            f"source_code={self.source_code!r}, "
            f"source_name={self.source_name!r}, "
            f"base_url={self.base_url!r}, "
            "consumer_key='***', consumer_secret='***', "
            f"currency={self.currency!r}, language_code={self.language_code!r})"
        )


@dataclass(frozen=True, slots=True)
class WooCommercePage:
    """Single paginated response from GET /wp-json/wc/v3/products."""

    page: int
    items: Sequence[dict[str, object]]
    total: int | None
    total_pages: int | None


class WooCommerceRestClient(Protocol):
    """Port for read-only WooCommerce REST v3 product retrieval."""

    async def fetch_products_page(
        self,
        *,
        page: int,
        per_page: int,
        product_type: str,
        language: str,
        modified_after: datetime | None = None,
        modified_before: datetime | None = None,
    ) -> WooCommercePage:
        """Fetch one page of products from /wp-json/wc/v3/products."""
        ...


class WooCommerceBatchProductClient(Protocol):
    """Segregated port for bounded read-only WooCommerce REST v3 batch lookups by post ID."""

    async def fetch_products_by_ids(
        self,
        *,
        post_ids: Sequence[str],
        language: str,
        fields: Sequence[str] | None = None,
    ) -> Sequence[dict[str, object]]:
        """Fetch a bounded batch of products by ID in the requested language context."""
        ...


@dataclass(frozen=True, slots=True)
class WooCommerceTaxSettingsProbe:
    """Read-only result of probing WooCommerce REST v3 tax configuration."""

    price_tax_basis: PriceTaxBasis
    provenance: str | None
    accessible: bool
    prices_include_tax_raw: str | None = None
    calc_taxes_raw: str | None = None
    tax_display_shop_raw: str | None = None


class WooCommerceMetadataClient(Protocol):
    """Segregated port for read-only WooCommerce category hierarchy and tax-basis retrieval."""

    async def fetch_categories_page(
        self,
        *,
        page: int,
        per_page: int,
        language: str,
    ) -> WooCommercePage:
        """Fetch one page of product categories from /wp-json/wc/v3/products/categories."""
        ...

    async def fetch_price_tax_basis(self) -> WooCommerceTaxSettingsProbe:
        """Read-only probe of WooCommerce catalogue price tax settings when permitted."""
        ...


@dataclass(frozen=True, slots=True)
class WooCommerceSyncResult:
    """Detailed outcome of a WooCommerce sample or complete sync run."""

    source_code: str
    mode: SyncMode
    run_id: int
    status: str
    fetched_count: int
    imported_count: int
    created_count: int
    updated_count: int
    unchanged_count: int
    skipped_count: int
    rejected_count: int
    deactivated_count: int
    skip_reasons: dict[str, int]
    reject_reasons: dict[str, int]
    duplicate_skus: list[str]
    missing_sku_count: int
    pages_fetched: int
    expected_total: int | None
    expected_total_pages: int | None
    pagination_complete: bool
    duration_seconds: float
    dry_run: bool = False
    duplicate_external_ids: list[str] = field(default_factory=list[str])
    unexpected_fallback_languages: dict[str, int] = field(default_factory=dict[str, int])
    deactivated_candidate_external_ids: list[str] = field(default_factory=list[str])
    pagination_header_mismatches: int = 0


def extract_language_from_product(
    raw: dict[str, object],
    *,
    default_language: str = "es",
) -> str:
    """Detect product language from explicit REST fields or WPML directory permalink."""
    explicit_lang = raw.get("lang") or raw.get("language")
    if isinstance(explicit_lang, str) and explicit_lang.strip():
        return explicit_lang.strip().lower()

    permalink = raw.get("permalink")
    if isinstance(permalink, str) and permalink.strip():
        path = urlparse(permalink).path.strip("/")
        if path:
            first_segment = path.split("/", 1)[0].lower()
            if first_segment in _NON_DEFAULT_LANG_PREFIXES:
                return first_segment

    return default_language.lower()


def _extract_meta_map(raw: dict[str, object]) -> dict[str, object]:
    meta_map: dict[str, object] = {}
    raw_meta = raw.get("meta_data")
    if not isinstance(raw_meta, list):
        return meta_map
    for entry in cast(list[object], raw_meta):
        if not isinstance(entry, dict):
            continue
        entry_dict = cast(dict[str, object], entry)
        key = entry_dict.get("key")
        if isinstance(key, str) and key not in meta_map:
            meta_map[key] = entry_dict.get("value")
    return meta_map


def _parse_optional_decimal(value: object) -> tuple[Decimal | None, bool]:
    """Parse a WooCommerce numeric string into 2dp Decimal. Returns (value, is_valid)."""
    if value is None:
        return None, True
    if isinstance(value, bool):
        return None, False
    text = str(value).strip()
    if not text:
        return None, True
    try:
        parsed = Decimal(text).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None, False
    if parsed < Decimal("0.00"):
        return None, False
    return parsed, True


def _parse_optional_gmt_datetime(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _extract_attributes(raw: dict[str, object]) -> list[dict[str, object]] | None:
    raw_attrs = raw.get("attributes")
    if not isinstance(raw_attrs, list) or not raw_attrs:
        return None
    cleaned: list[dict[str, object]] = []
    for attr in cast(list[object], raw_attrs):
        if not isinstance(attr, dict):
            continue
        attr_dict = cast(dict[str, object], attr)
        name = attr_dict.get("name")
        slug = attr_dict.get("slug")
        options = attr_dict.get("options")
        opt_list = (
            [str(o).strip() for o in cast(list[object], options) if str(o).strip()]
            if isinstance(options, list)
            else []
        )
        cleaned.append(
            {
                "name": str(name).strip() if name is not None else "",
                "slug": str(slug).strip() if slug is not None else "",
                "options": opt_list,
            }
        )
    return cleaned or None


def normalize_woocommerce_simple_product(
    raw: dict[str, object],
    *,
    currency: str,
    expected_language: str = "es",
    local_hosts: Sequence[str] = (),
    media_delivery_host: str | None = None,
) -> tuple[NormalizedProductInput | None, str | None, str | None]:
    """Validate and normalize one WooCommerce REST product into NormalizedProductInput.

    Returns ``(normalized_product, skip_reason, reject_reason)``.
    """
    raw_type = str(raw.get("type") or "").strip().lower()
    if raw_type != "simple":
        return None, f"unsupported_type:{raw_type or 'unknown'}", None

    raw_status = str(raw.get("status") or "").strip().lower()
    if raw_status not in _ALLOWED_STATUSES:
        return None, f"unsupported_status:{raw_status or 'unknown'}", None
    status = cast(ProductStatus, raw_status)

    detected_lang = extract_language_from_product(raw, default_language=expected_language)
    if detected_lang != expected_language.lower():
        return None, f"non_target_language:{detected_lang}", None

    raw_id = raw.get("id")
    if raw_id is None or isinstance(raw_id, bool) or not str(raw_id).strip():
        return None, None, "missing_external_id"
    external_id = str(raw_id).strip()
    if len(external_id) > 128:
        return None, None, "external_id_too_long"

    raw_name = raw.get("name")
    if not isinstance(raw_name, str) or not raw_name.strip():
        return None, None, "missing_title"
    title = raw_name.strip()[:255]

    price_amount, price_ok = _parse_optional_decimal(raw.get("price"))
    regular_price_amount, reg_ok = _parse_optional_decimal(raw.get("regular_price"))
    sale_price_amount, sale_ok = _parse_optional_decimal(raw.get("sale_price"))
    if not (price_ok and reg_ok and sale_ok):
        return None, None, "invalid_price"

    raw_stock_status = str(raw.get("stock_status") or "instock").strip().lower()
    if raw_stock_status not in _ALLOWED_STOCK_STATUSES:
        return None, None, f"invalid_stock_status:{raw_stock_status}"
    stock_status = cast(StockStatus, raw_stock_status)

    meta_map = _extract_meta_map(raw)
    gpf_raw = raw.get("gpf_data")
    gpf_data = cast(dict[str, object], gpf_raw) if isinstance(gpf_raw, dict) else {}

    sku = normalize_sku(cast(str | None, raw.get("sku")) if raw.get("sku") is not None else None)
    gtin = normalize_optional_code(
        str(
            raw.get("global_unique_id")
            or gpf_data.get("gtin")
            or meta_map.get("_global_unique_id")
            or meta_map.get("gtin")
            or meta_map.get("ean")
            or ""
        )
    )
    mpn = normalize_optional_code(str(meta_map.get("mpn") or gpf_data.get("mpn") or ""))
    dcatalogo_id = normalize_optional_code(
        str(meta_map.get("dcatalogo_id")) if meta_map.get("dcatalogo_id") is not None else None
    )

    raw_qty = raw.get("stock_quantity")
    stock_quantity = (
        int(raw_qty) if isinstance(raw_qty, int) and not isinstance(raw_qty, bool) else None
    )
    manage_stock = bool(raw.get("manage_stock")) if raw.get("manage_stock") is not None else None
    virtual = bool(raw.get("virtual", False))
    downloadable = bool(raw.get("downloadable", False))

    raw_visibility = raw.get("catalog_visibility")
    catalog_visibility = (
        str(raw_visibility).strip()[:32]
        if isinstance(raw_visibility, str) and raw_visibility.strip()
        else None
    )
    raw_desc = raw.get("description")
    description = raw_desc if isinstance(raw_desc, str) and raw_desc.strip() else None
    raw_short = raw.get("short_description")
    short_description = raw_short if isinstance(raw_short, str) and raw_short.strip() else None

    raw_permalink = raw.get("permalink")
    permalink = (
        raw_permalink.strip()[:512]
        if isinstance(raw_permalink, str) and raw_permalink.strip()
        else None
    )
    categories = extract_categories_from_payload(
        category_name=None,
        raw_payload=raw,
    )
    category_name = categories[0].name[:128] if categories else None
    primary_image, _ = extract_primary_image_from_payload(
        raw,
        local_hosts=local_hosts,
        media_delivery_host=media_delivery_host,
    )
    attributes = _extract_attributes(raw)
    source_modified_at = _parse_optional_gmt_datetime(raw.get("date_modified_gmt"))
    normalized_currency = currency.strip().upper()

    content_hash = compute_product_content_hash(
        sku=sku,
        gtin=gtin,
        mpn=mpn,
        dcatalogo_id=dcatalogo_id,
        parent_external_id=None,
        variant_attributes=None,
        title=title,
        status=status,
        product_type="simple",
        price_amount=price_amount,
        regular_price_amount=regular_price_amount,
        sale_price_amount=sale_price_amount,
        currency=normalized_currency,
        stock_status=stock_status,
        stock_quantity=stock_quantity,
        manage_stock=manage_stock,
        virtual=virtual,
        downloadable=downloadable,
        language_code=expected_language.lower(),
        catalog_visibility=catalog_visibility,
        description=description,
        short_description=short_description,
        attributes=attributes,
        source_modified_at=source_modified_at,
        is_active=True,
        category_name=category_name,
        categories=categories,
        permalink=permalink,
        primary_image_url=primary_image.image_url,
        primary_thumbnail_url=primary_image.thumbnail_url,
        primary_image_alt=primary_image.alt,
        primary_image_external_id=primary_image.external_id,
        local_hosts=local_hosts,
        media_delivery_host=media_delivery_host,
    )

    product = NormalizedProductInput(
        external_id=external_id,
        sku=sku,
        gtin=gtin,
        mpn=mpn,
        dcatalogo_id=dcatalogo_id,
        parent_external_id=None,
        variant_attributes=None,
        language_code=expected_language.lower(),
        catalog_visibility=catalog_visibility,
        title=title,
        description=description,
        short_description=short_description,
        status=status,
        product_type="simple",
        price_amount=price_amount,
        regular_price_amount=regular_price_amount,
        sale_price_amount=sale_price_amount,
        currency=normalized_currency,
        stock_status=stock_status,
        stock_quantity=stock_quantity,
        manage_stock=manage_stock,
        virtual=virtual,
        downloadable=downloadable,
        attributes=attributes,
        category_name=category_name,
        categories=categories,
        permalink=permalink,
        source_modified_at=source_modified_at,
        is_active=True,
        primary_image_url=primary_image.image_url,
        primary_thumbnail_url=primary_image.thumbnail_url,
        primary_image_alt=primary_image.alt,
        primary_image_external_id=primary_image.external_id,
        content_hash=content_hash,
        raw_payload=sanitize_woocommerce_raw_payload(raw),
    )
    return product, None, None
