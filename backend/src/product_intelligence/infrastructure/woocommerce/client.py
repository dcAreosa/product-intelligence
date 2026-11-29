import asyncio
import logging
from datetime import UTC, datetime
from typing import cast

import httpx

from product_intelligence.domain.woocommerce import (
    WooCommercePage,
    WooCommerceRestClient,
    WooCommerceSourceConfig,
    WooCommerceTransportError,
)

logger = logging.getLogger(__name__)

_RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})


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


class HttpxWooCommerceClient(WooCommerceRestClient):
    """Read-only HTTPX client for WooCommerce REST API v3 (/wp-json/wc/v3/products)."""

    def __init__(
        self,
        config: WooCommerceSourceConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._config = config
        self._base_url = config.base_url.rstrip("/")
        self._transport = transport

    async def fetch_products_page(
        self,
        *,
        page: int,
        per_page: int,
        product_type: str,
        language: str,
        modified_after: datetime | None = None,
    ) -> WooCommercePage:
        """Execute a GET-only request for one page of WooCommerce products with bounded retries."""
        endpoint = f"{self._base_url}/wp-json/wc/v3/products"
        params: dict[str, str | int] = {
            "page": page,
            "per_page": per_page,
            "type": product_type,
            "wpml_language": language,
            "lang": language,
            "orderby": "id",
            "order": "asc",
            "dates_are_gmt": "true",
        }
        if modified_after is not None:
            utc_dt = (
                modified_after.replace(tzinfo=UTC)
                if modified_after.tzinfo is None
                else modified_after.astimezone(UTC)
            )
            params["modified_after"] = utc_dt.strftime("%Y-%m-%dT%H:%M:%S")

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
                    last_error = f"{type(exc).__name__} while requesting {endpoint} page={page}"
                    logger.warning(
                        "woocommerce_request_retry",
                        extra={
                            "source_code": self._config.source_code,
                            "page": page,
                            "attempt": attempt,
                            "error_type": type(exc).__name__,
                        },
                    )
                    if attempt < max_attempts:
                        await asyncio.sleep(0.5 * (2 ** (attempt - 1)))
                        continue
                    raise WooCommerceTransportError(last_error) from exc

                if response.status_code in _RETRYABLE_STATUS_CODES:
                    last_error = f"HTTP {response.status_code} from {endpoint} page={page}"
                    logger.warning(
                        "woocommerce_http_retry",
                        extra={
                            "source_code": self._config.source_code,
                            "page": page,
                            "attempt": attempt,
                            "status_code": response.status_code,
                        },
                    )
                    if attempt < max_attempts:
                        await asyncio.sleep(0.5 * (2 ** (attempt - 1)))
                        continue
                    raise WooCommerceTransportError(last_error)

                if response.status_code != 200:
                    raise WooCommerceTransportError(
                        f"WooCommerce API returned HTTP {response.status_code} "
                        f"for {endpoint} page={page}"
                    )

                try:
                    payload = response.json()
                except ValueError as exc:
                    raise WooCommerceTransportError(
                        f"Invalid JSON returned from {endpoint} page={page}"
                    ) from exc

                if not isinstance(payload, list):
                    raise WooCommerceTransportError(
                        f"Expected JSON array from {endpoint} page={page}, "
                        f"got {type(payload).__name__}"
                    )

                items = [
                    cast(dict[str, object], item)
                    for item in cast(list[object], payload)
                    if isinstance(item, dict)
                ]
                total = _parse_optional_int_header(response.headers, "X-WP-Total")
                total_pages = _parse_optional_int_header(response.headers, "X-WP-TotalPages")
                return WooCommercePage(
                    page=page,
                    items=items,
                    total=total,
                    total_pages=total_pages,
                )

        raise WooCommerceTransportError(last_error)
