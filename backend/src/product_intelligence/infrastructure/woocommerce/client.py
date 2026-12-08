import asyncio
import logging
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import cast

import httpx

from product_intelligence.domain.categories import PriceTaxBasis
from product_intelligence.domain.woocommerce import (
    WooCommerceMetadataClient,
    WooCommercePage,
    WooCommerceRestClient,
    WooCommerceSourceConfig,
    WooCommerceTaxSettingsProbe,
    WooCommerceTransportError,
)

logger = logging.getLogger(__name__)

_RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})
DEFAULT_LOCALIZATION_FIELDS: tuple[str, ...] = (
    "id",
    "slug",
    "permalink",
    "status",
    "lang",
    "translations",
)
DEFAULT_CATEGORY_SYNC_FIELDS: tuple[str, ...] = (
    "id",
    "name",
    "slug",
    "parent",
    "lang",
)
# Explicit WooCommerce REST v3 _fields allowlist for product sync acquisition.
# Excludes _links, related_ids, upsell_ids, cross_sell_ids, price_html, yoast_head, etc.
# Note: WooCommerce REST v3 does not support per-key filtering inside meta_data, so
# meta_data is still fetched transiently to extract dcatalogo_id/gtin/mpn and then
# discarded by sanitize_woocommerce_raw_payload() before persistence.
DEFAULT_PRODUCT_SYNC_FIELDS: tuple[str, ...] = (
    "id",
    "name",
    "slug",
    "permalink",
    "type",
    "status",
    "catalog_visibility",
    "description",
    "short_description",
    "sku",
    "global_unique_id",
    "price",
    "regular_price",
    "sale_price",
    "manage_stock",
    "stock_quantity",
    "stock_status",
    "virtual",
    "downloadable",
    "categories",
    "images",
    "attributes",
    "date_modified_gmt",
    "lang",
    "translations",
    "gpf_data",
    "meta_data",
)


def _parse_optional_int_header(headers: httpx.Headers, name: str) -> int | None:
    raw = headers.get(name)
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        value = int(cleaned)
    except ValueError:
        return None
    return value if value >= 0 else None


class HttpxWooCommerceClient(WooCommerceRestClient, WooCommerceMetadataClient):
    """Read-only HTTPX client for WooCommerce REST API v3."""

    def __init__(
        self,
        config: WooCommerceSourceConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._config = config
        self._base_url = config.base_url.rstrip("/")
        self._transport = transport

    async def _request_json(
        self,
        *,
        path: str,
        params: dict[str, str | int],
        context_label: str,
        allow_forbidden: bool = False,
    ) -> tuple[object | None, httpx.Headers, int]:
        """Execute a GET-only WooCommerce REST v3 request with bounded retries."""
        endpoint = f"{self._base_url}{path}"
        auth = httpx.BasicAuth(self._config.consumer_key, self._config.consumer_secret)
        max_attempts = max(1, self._config.max_retries)
        last_error: str = "Unknown transport error"

        async with httpx.AsyncClient(
            timeout=self._config.timeout_seconds,
            verify=self._config.verify_ssl,
            transport=self._transport,
            follow_redirects=False,
        ) as client:
            for attempt in range(1, max_attempts + 1):
                try:
                    response = await client.get(
                        endpoint,
                        params=params,
                        auth=auth,
                        headers={"Accept": "application/json"},
                    )
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_error = f"{type(exc).__name__} while requesting {endpoint} {context_label}"
                    logger.warning(
                        "woocommerce_request_retry",
                        extra={
                            "source_code": self._config.source_code,
                            "context": context_label,
                            "attempt": attempt,
                            "error_type": type(exc).__name__,
                        },
                    )
                    if attempt < max_attempts:
                        await asyncio.sleep(0.5 * (2 ** (attempt - 1)))
                        continue
                    raise WooCommerceTransportError(last_error) from exc

                if response.status_code in _RETRYABLE_STATUS_CODES:
                    last_error = f"HTTP {response.status_code} from {endpoint} {context_label}"
                    logger.warning(
                        "woocommerce_http_retry",
                        extra={
                            "source_code": self._config.source_code,
                            "context": context_label,
                            "attempt": attempt,
                            "status_code": response.status_code,
                        },
                    )
                    if attempt < max_attempts:
                        await asyncio.sleep(0.5 * (2 ** (attempt - 1)))
                        continue
                    raise WooCommerceTransportError(last_error)

                if allow_forbidden and response.status_code in (401, 403, 404):
                    return None, response.headers, response.status_code

                if response.status_code != 200:
                    raise WooCommerceTransportError(
                        f"WooCommerce API returned HTTP {response.status_code} "
                        f"for {endpoint} {context_label}"
                    )

                try:
                    payload = response.json()
                except ValueError as exc:
                    raise WooCommerceTransportError(
                        f"Invalid JSON returned from {endpoint} {context_label}"
                    ) from exc
                return payload, response.headers, response.status_code

        raise WooCommerceTransportError(last_error)

    async def _request_collection_json(
        self,
        *,
        path: str,
        params: dict[str, str | int],
        context_label: str,
    ) -> tuple[list[dict[str, object]], httpx.Headers]:
        """Execute a GET-only WooCommerce REST v3 list request."""
        payload, headers, _ = await self._request_json(
            path=path,
            params=params,
            context_label=context_label,
        )
        if not isinstance(payload, list):
            raise WooCommerceTransportError(
                f"Expected JSON array from {self._base_url}{path} {context_label}, "
                f"got {type(payload).__name__}"
            )
        items = [
            cast(dict[str, object], item)
            for item in cast(list[object], payload)
            if isinstance(item, dict)
        ]
        return items, headers

    async def _request_products_json(
        self,
        *,
        params: dict[str, str | int],
        context_label: str,
    ) -> tuple[list[dict[str, object]], httpx.Headers]:
        """Execute a GET-only /wp-json/wc/v3/products request with bounded retries."""
        return await self._request_collection_json(
            path="/wp-json/wc/v3/products",
            params=params,
            context_label=context_label,
        )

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
        """Execute a GET-only request for one page of WooCommerce products with bounded retries."""
        params: dict[str, str | int] = {
            "page": page,
            "per_page": per_page,
            "type": product_type,
            "wpml_language": language,
            "lang": language,
            "orderby": "id",
            "order": "asc",
            "dates_are_gmt": "true",
            "_fields": ",".join(DEFAULT_PRODUCT_SYNC_FIELDS),
        }
        if modified_after is not None:
            utc_dt = (
                modified_after.replace(tzinfo=UTC)
                if modified_after.tzinfo is None
                else modified_after.astimezone(UTC)
            )
            params["modified_after"] = utc_dt.strftime("%Y-%m-%dT%H:%M:%S")
        if modified_before is not None:
            utc_before = (
                modified_before.replace(tzinfo=UTC)
                if modified_before.tzinfo is None
                else modified_before.astimezone(UTC)
            )
            params["modified_before"] = utc_before.strftime("%Y-%m-%dT%H:%M:%S")

        items, headers = await self._request_products_json(
            params=params,
            context_label=f"page={page}",
        )
        return WooCommercePage(
            page=page,
            items=items,
            total=_parse_optional_int_header(headers, "X-WP-Total"),
            total_pages=_parse_optional_int_header(headers, "X-WP-TotalPages"),
        )

    async def fetch_products_by_ids(
        self,
        *,
        post_ids: Sequence[str],
        language: str,
        fields: Sequence[str] | None = None,
    ) -> Sequence[dict[str, object]]:
        """Fetch a bounded batch (1..100) of products by ID in a specific WPML language context."""
        cleaned_ids = [pid.strip() for pid in post_ids if pid.strip()]
        if not cleaned_ids:
            return ()
        if len(cleaned_ids) > 100:
            raise ValueError("WooCommerce REST include batch size must not exceed 100 IDs.")
        requested_fields = tuple(fields) if fields is not None else DEFAULT_LOCALIZATION_FIELDS
        params: dict[str, str | int] = {
            "include": ",".join(cleaned_ids),
            "per_page": len(cleaned_ids),
            "lang": language,
            "wpml_language": language,
            "status": "any",
            "orderby": "id",
            "order": "asc",
        }
        if requested_fields:
            params["_fields"] = ",".join(requested_fields)
        items, _ = await self._request_products_json(
            params=params,
            context_label=f"lang={language} batch_size={len(cleaned_ids)}",
        )
        return items

    async def fetch_categories_page(
        self,
        *,
        page: int,
        per_page: int,
        language: str,
    ) -> WooCommercePage:
        """Fetch one page of product categories using minimal field projection."""
        params: dict[str, str | int] = {
            "page": page,
            "per_page": per_page,
            "orderby": "id",
            "order": "asc",
            "wpml_language": language,
            "lang": language,
            "_fields": ",".join(DEFAULT_CATEGORY_SYNC_FIELDS),
        }
        items, headers = await self._request_collection_json(
            path="/wp-json/wc/v3/products/categories",
            params=params,
            context_label=f"categories page={page} lang={language}",
        )
        return WooCommercePage(
            page=page,
            items=items,
            total=_parse_optional_int_header(headers, "X-WP-Total"),
            total_pages=_parse_optional_int_header(headers, "X-WP-TotalPages"),
        )

    async def fetch_price_tax_basis(self) -> WooCommerceTaxSettingsProbe:
        """Read-only probe of WooCommerce catalogue price tax basis via /settings/tax."""
        tax_payload, _, tax_status = await self._request_json(
            path="/wp-json/wc/v3/settings/tax",
            params={},
            context_label="settings/tax",
            allow_forbidden=True,
        )
        if tax_payload is None or not isinstance(tax_payload, list):
            return WooCommerceTaxSettingsProbe(
                price_tax_basis="unspecified",
                provenance=(
                    f"woocommerce_rest:settings/tax unavailable (HTTP {tax_status})"
                    if tax_payload is None
                    else "woocommerce_rest:settings/tax unexpected response"
                ),
                accessible=False,
            )

        settings_map: dict[str, str] = {}
        for item in cast(list[object], tax_payload):
            if not isinstance(item, dict):
                continue
            item_dict = cast(dict[str, object], item)
            setting_id = item_dict.get("id")
            val = item_dict.get("value")
            if isinstance(setting_id, str) and isinstance(val, str):
                settings_map[setting_id.strip()] = val.strip().lower()

        raw_incl = settings_map.get("woocommerce_prices_include_tax")
        raw_display = settings_map.get("woocommerce_tax_display_shop")

        calc_payload, _, _ = await self._request_json(
            path="/wp-json/wc/v3/settings/general/woocommerce_calc_taxes",
            params={},
            context_label="settings/general/woocommerce_calc_taxes",
            allow_forbidden=True,
        )
        raw_calc: str | None = None
        if isinstance(calc_payload, dict):
            calc_val = cast(dict[str, object], calc_payload).get("value")
            if isinstance(calc_val, str) and calc_val.strip():
                raw_calc = calc_val.strip().lower()

        tax_basis: PriceTaxBasis = "unspecified"
        if raw_incl == "yes":
            tax_basis = "tax_inclusive"
        elif raw_incl == "no":
            tax_basis = "tax_exclusive"

        details: list[str] = []
        if raw_incl is not None:
            details.append(f"woocommerce_prices_include_tax={raw_incl}")
        if raw_calc is not None:
            details.append(f"calc_taxes={raw_calc}")
        if raw_display is not None:
            details.append(f"display_shop={raw_display}")
        provenance = (
            f"woocommerce_rest:settings/tax ({', '.join(details)})"
            if details
            else "woocommerce_rest:settings/tax (woocommerce_prices_include_tax absent)"
        )
        return WooCommerceTaxSettingsProbe(
            price_tax_basis=tax_basis,
            provenance=provenance[:255],
            accessible=True,
            prices_include_tax_raw=raw_incl,
            calc_taxes_raw=raw_calc,
            tax_display_shop_raw=raw_display,
        )
