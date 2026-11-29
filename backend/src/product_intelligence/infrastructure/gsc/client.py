"""Read-only HTTP client for Google Search Console Search Analytics API v1."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, cast
from urllib.parse import quote

import httpx

from product_intelligence.domain.gsc import (
    GscDataState,
    GscReportRowInput,
    GscSearchAnalyticsClient,
    GscSearchAnalyticsPage,
    GscSearchType,
)
from product_intelligence.domain.gsc_auth import GscAccessTokenProvider, GscTransportError
from product_intelligence.infrastructure.gsc.auth import (
    extract_api_error_message,
    parse_retry_after,
)

_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
_GSC_API_BASE_URL = "https://www.googleapis.com/webmasters/v3"


class HttpxGscSearchAnalyticsClient(GscSearchAnalyticsClient):
    """Async httpx client for POST /sites/{siteUrl}/searchAnalytics/query."""

    def __init__(
        self,
        *,
        token_provider: GscAccessTokenProvider,
        base_url: str = _GSC_API_BASE_URL,
        timeout_seconds: float = 30.0,
        max_retries: int = 3,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._token_provider = token_provider
        self._base_url = base_url.rstrip("/")
        self._timeout_seconds = timeout_seconds
        self._max_retries = max(0, max_retries)
        self._transport = transport
        self._sleep_fn = sleep_fn

    async def query_search_analytics_page(
        self,
        *,
        site_url: str,
        date_start: date,
        date_end: date,
        dimensions: Sequence[str],
        search_type: GscSearchType,
        data_state: GscDataState,
        aggregation_type: str,
        row_limit: int,
        start_row: int,
    ) -> GscSearchAnalyticsPage:
        """Fetch one paginated slice from searchAnalytics.query with retry/backoff."""
        encoded_site = quote(site_url.strip(), safe="")
        url = f"{self._base_url}/sites/{encoded_site}/searchAnalytics/query"
        payload: dict[str, object] = {
            "startDate": date_start.isoformat(),
            "endDate": date_end.isoformat(),
            "dimensions": list(dimensions),
            "type": search_type,
            "dataState": data_state,
            "aggregationType": aggregation_type,
            "rowLimit": row_limit,
            "startRow": start_row,
        }

        last_error = "unknown error"
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(self._timeout_seconds),
            transport=self._transport,
        ) as client:
            for attempt in range(self._max_retries + 1):
                token = self._token_provider.get_access_token()
                headers = {
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                }
                try:
                    response = await client.post(url, json=payload, headers=headers)
                except httpx.TimeoutException as exc:
                    last_error = f"request timed out after {self._timeout_seconds}s"
                    if attempt < self._max_retries:
                        await self._sleep_fn(min(2.0**attempt, 8.0))
                        continue
                    raise GscTransportError(f"GSC Search Analytics failed ({last_error}).") from exc
                except httpx.RequestError as exc:
                    last_error = f"network transport error ({type(exc).__name__})"
                    if attempt < self._max_retries:
                        await self._sleep_fn(min(2.0**attempt, 8.0))
                        continue
                    raise GscTransportError(f"GSC Search Analytics failed ({last_error}).") from exc

                if response.status_code in _RETRYABLE_STATUS_CODES:
                    last_error = f"HTTP {response.status_code}"
                    if attempt < self._max_retries:
                        delay = parse_retry_after(response.headers.get("Retry-After"), attempt)
                        await self._sleep_fn(delay)
                        continue
                    raise GscTransportError(
                        f"GSC Search Analytics returned retryable error HTTP "
                        f"{response.status_code} after {self._max_retries + 1} attempts."
                    )

                if response.status_code >= 400:
                    detail = extract_api_error_message(response)
                    raise GscTransportError(
                        f"GSC Search Analytics returned HTTP {response.status_code}: {detail}"
                    )

                try:
                    data: object = response.json()
                except ValueError as exc:
                    raise GscTransportError("GSC Search Analytics returned invalid JSON.") from exc

                if not isinstance(data, dict):
                    raise GscTransportError(
                        "GSC Search Analytics response root must be a JSON object."
                    )
                return _parse_page(cast(dict[str, Any], data))

        raise GscTransportError(f"GSC Search Analytics failed ({last_error}).")


def _parse_page(data: dict[str, Any]) -> GscSearchAnalyticsPage:
    raw_agg = data.get("responseAggregationType")
    agg_type = str(raw_agg) if isinstance(raw_agg, str) and raw_agg.strip() else None

    raw_rows = data.get("rows")
    if raw_rows is None:
        return GscSearchAnalyticsPage(rows=(), response_aggregation_type=agg_type)
    if not isinstance(raw_rows, list):
        raise GscTransportError("GSC Search Analytics 'rows' field must be a list.")

    parsed_rows: list[GscReportRowInput] = []
    for item in cast(list[object], raw_rows):
        if not isinstance(item, dict):
            raise GscTransportError("GSC Search Analytics row entry must be an object.")
        row_dict = cast(dict[str, object], item)
        raw_keys = row_dict.get("keys")
        if not isinstance(raw_keys, list):
            raise GscTransportError("GSC Search Analytics row 'keys' must contain [date, page].")
        keys = cast(list[object], raw_keys)
        if len(keys) < 2:
            raise GscTransportError("GSC Search Analytics row 'keys' must contain [date, page].")
        raw_date = str(keys[0]).strip()
        raw_page = str(keys[1]).strip()
        try:
            report_date = date.fromisoformat(raw_date)
        except ValueError as exc:
            raise GscTransportError(f"Invalid GSC row date: {raw_date!r}") from exc

        clicks = _parse_nonneg_int(row_dict.get("clicks"), field_name="clicks")
        impressions = _parse_nonneg_int(row_dict.get("impressions"), field_name="impressions")
        position = _parse_decimal(row_dict.get("position"), field_name="position")
        parsed_rows.append(
            GscReportRowInput(
                report_date=report_date,
                raw_page_url=raw_page,
                clicks=clicks,
                impressions=impressions,
                reported_position=position,
            )
        )

    return GscSearchAnalyticsPage(
        rows=tuple(parsed_rows),
        response_aggregation_type=agg_type,
    )


def _parse_nonneg_int(value: object, *, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise GscTransportError(f"GSC row '{field_name}' must be numeric.")
    parsed = int(value)
    if parsed < 0:
        raise GscTransportError(f"GSC row '{field_name}' must be >= 0.")
    return parsed


def _parse_decimal(value: object, *, field_name: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise GscTransportError(f"GSC row '{field_name}' must be numeric.")
    try:
        return Decimal(str(value)).quantize(Decimal("0.0001"))
    except InvalidOperation as exc:
        raise GscTransportError(f"GSC row '{field_name}' is not a valid decimal.") from exc
