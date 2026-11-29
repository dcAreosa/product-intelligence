"""Read-only HTTP and OAuth2 service-account client for GA4 Data API v1beta."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Sequence
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, cast

import httpx
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2 import service_account

from product_intelligence.domain.ga4_connector import (
    GA4_READONLY_SCOPE,
    Ga4AccessTokenProvider,
    Ga4CompatibilityResult,
    Ga4ConfigurationError,
    Ga4DataApiClient,
    Ga4ReportPage,
    Ga4ReportRow,
    Ga4TransportError,
)

_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


def _as_str_dict(value: object) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return cast(dict[str, Any], value)
    return None


def _as_dict_list(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [
        cast(dict[str, Any], item) for item in cast(list[object], value) if isinstance(item, dict)
    ]


class ServiceAccountTokenProvider(Ga4AccessTokenProvider):
    """Obtain read-only OAuth2 bearer tokens from a GCP service account."""

    def __init__(
        self,
        *,
        credentials_path: str | None = None,
        credentials_json: str | None = None,
    ) -> None:
        self._credentials_path = credentials_path.strip() if credentials_path else None
        self._credentials_json = credentials_json.strip() if credentials_json else None
        self._credentials: Any | None = None

    def _load_credentials(self) -> Any:
        creds_cls = cast(Any, service_account.Credentials)
        if self._credentials_json:
            try:
                info: object = json.loads(self._credentials_json)
            except json.JSONDecodeError as exc:
                raise Ga4ConfigurationError("GA4 service account JSON is not valid JSON.") from exc
            if not isinstance(info, dict):
                raise Ga4ConfigurationError("GA4 service account JSON must be an object.")
            try:
                return creds_cls.from_service_account_info(
                    info,
                    scopes=[GA4_READONLY_SCOPE],
                )
            except (ValueError, GoogleAuthError) as exc:
                raise Ga4ConfigurationError(
                    "GA4 service account JSON is missing required credential fields."
                ) from exc

        if self._credentials_path:
            path = Path(self._credentials_path)
            if not path.is_file():
                raise Ga4ConfigurationError(
                    f"GA4 service account credentials file does not exist: {path.name}."
                )
            try:
                return creds_cls.from_service_account_file(
                    str(path),
                    scopes=[GA4_READONLY_SCOPE],
                )
            except (OSError, ValueError, GoogleAuthError) as exc:
                raise Ga4ConfigurationError(
                    f"Failed to load GA4 service account credentials file {path.name}."
                ) from exc

        raise Ga4ConfigurationError(
            "GA4 credentials are not configured. Provide GA4_CREDENTIALS_PATH or "
            "GA4_CREDENTIALS_JSON."
        )

    def get_access_token(self) -> str:
        """Return a fresh or cached analytics.readonly OAuth2 access token."""
        creds = self._credentials
        if creds is None:
            creds = self._load_credentials()
            self._credentials = creds

        if not creds.valid or not creds.token:
            try:
                creds.refresh(GoogleAuthRequest())
            except GoogleAuthError as exc:
                raise Ga4TransportError(
                    f"Failed to refresh GA4 OAuth2 access token: {type(exc).__name__}."
                ) from exc

        token = creds.token
        if not isinstance(token, str) or not token:
            raise Ga4TransportError("GA4 OAuth2 token refresh returned an empty token.")
        return token


class HttpxGa4DataApiClient(Ga4DataApiClient):
    """Async httpx client for GA4 Data API v1beta checkCompatibility and runReport."""

    def __init__(
        self,
        *,
        token_provider: Ga4AccessTokenProvider,
        base_url: str = "https://analyticsdata.googleapis.com/v1beta",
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

    async def _post_json(self, path: str, payload: dict[str, object]) -> dict[str, Any]:
        url = f"{self._base_url}/{path.lstrip('/')}"
        last_error: str = "unknown error"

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
                    raise Ga4TransportError(f"GA4 Data API request failed ({last_error}).") from exc
                except httpx.RequestError as exc:
                    last_error = f"network transport error ({type(exc).__name__})"
                    if attempt < self._max_retries:
                        await self._sleep_fn(min(2.0**attempt, 8.0))
                        continue
                    raise Ga4TransportError(f"GA4 Data API request failed ({last_error}).") from exc

                if response.status_code in _RETRYABLE_STATUS_CODES:
                    last_error = f"HTTP {response.status_code}"
                    if attempt < self._max_retries:
                        delay = _parse_retry_after(response.headers.get("Retry-After"), attempt)
                        await self._sleep_fn(delay)
                        continue
                    raise Ga4TransportError(
                        f"GA4 Data API returned retryable error HTTP {response.status_code} "
                        f"after {self._max_retries + 1} attempts."
                    )

                if response.status_code >= 400:
                    detail = _extract_api_error_message(response)
                    raise Ga4TransportError(
                        f"GA4 Data API returned HTTP {response.status_code}: {detail}"
                    )

                try:
                    data = response.json()
                except ValueError as exc:
                    raise Ga4TransportError("GA4 Data API returned invalid JSON.") from exc

                if not isinstance(data, dict):
                    raise Ga4TransportError("GA4 Data API response root must be a JSON object.")
                return cast(dict[str, Any], data)

        raise Ga4TransportError(f"GA4 Data API request failed ({last_error}).")

    async def check_compatibility(
        self,
        *,
        ga4_property_id: str,
        dimensions: Sequence[str],
        metrics: Sequence[str],
    ) -> Ga4CompatibilityResult:
        """Check dimension/metric compatibility on the target GA4 property."""
        prop_id = ga4_property_id.strip()
        payload: dict[str, object] = {
            "dimensions": [{"name": name} for name in dimensions],
            "metrics": [{"name": name} for name in metrics],
        }
        data = await self._post_json(f"properties/{prop_id}:checkCompatibility", payload)

        requested_dims = set(dimensions)
        requested_metrics = set(metrics)

        incompatible_dims: list[str] = []
        for item in _as_dict_list(data.get("dimensionCompatibilities")):
            dim_meta = _as_str_dict(item.get("dimensionMetadata"))
            dim_name = str(dim_meta.get("apiName", "unknown")) if dim_meta else "unknown"
            if dim_name in requested_dims and item.get("compatibility") != "COMPATIBLE":
                incompatible_dims.append(dim_name)

        incompatible_metrics: list[str] = []
        for item in _as_dict_list(data.get("metricCompatibilities")):
            metric_meta = _as_str_dict(item.get("metricMetadata"))
            metric_name = str(metric_meta.get("apiName", "unknown")) if metric_meta else "unknown"
            if metric_name in requested_metrics and item.get("compatibility") != "COMPATIBLE":
                incompatible_metrics.append(metric_name)

        compatible = not incompatible_dims and not incompatible_metrics
        reason: str | None = None
        if not compatible:
            reason = f"Incompatible dimensions={incompatible_dims}, metrics={incompatible_metrics}."
        return Ga4CompatibilityResult(
            compatible=compatible,
            incompatible_dimensions=tuple(incompatible_dims),
            incompatible_metrics=tuple(incompatible_metrics),
            reason=reason,
        )

    async def run_report_page(
        self,
        *,
        ga4_property_id: str,
        date_start: date,
        date_end: date,
        dimensions: Sequence[str],
        metrics: Sequence[str],
        limit: int,
        offset: int,
        currency_code: str | None = None,
    ) -> Ga4ReportPage:
        """Fetch one deterministic paginated slice from GA4 Data API v1beta runReport."""
        prop_id = ga4_property_id.strip()
        payload: dict[str, object] = {
            "dateRanges": [
                {
                    "startDate": date_start.isoformat(),
                    "endDate": date_end.isoformat(),
                }
            ],
            "dimensions": [{"name": name} for name in dimensions],
            "metrics": [{"name": name} for name in metrics],
            "limit": str(limit),
            "offset": str(offset),
            "keepEmptyRows": False,
            "orderBys": [{"dimension": {"dimensionName": name}} for name in dimensions],
        }
        if currency_code:
            payload["currencyCode"] = currency_code

        data = await self._post_json(f"properties/{prop_id}:runReport", payload)
        return _parse_run_report_page(data)


def _parse_retry_after(header_value: str | None, attempt: int) -> float:
    if header_value:
        try:
            parsed = float(header_value.strip())
            if parsed >= 0.0:
                return min(parsed, 10.0)
        except ValueError:
            pass
    return min(2.0**attempt, 8.0)


def _extract_api_error_message(response: httpx.Response) -> str:
    try:
        payload = _as_str_dict(response.json())
        if payload is not None:
            error_obj = _as_str_dict(payload.get("error"))
            if error_obj is not None:
                message = error_obj.get("message")
                if isinstance(message, str) and message.strip():
                    return message.strip()
    except ValueError:
        pass
    return response.reason_phrase or "GA4 Data API error"


def _parse_ga4_date(raw_date: str) -> date:
    cleaned = raw_date.strip()
    try:
        return datetime.strptime(cleaned, "%Y%m%d").date()
    except ValueError:
        try:
            return date.fromisoformat(cleaned)
        except ValueError as exc:
            raise Ga4TransportError(f"Invalid GA4 report date '{raw_date}'.") from exc


def _parse_int(raw_value: str, field_name: str) -> int:
    try:
        return int(raw_value)
    except ValueError as exc:
        raise Ga4TransportError(
            f"Invalid integer metric value for '{field_name}': {raw_value!r}."
        ) from exc


def _parse_decimal(raw_value: str, field_name: str) -> Decimal:
    try:
        return Decimal(raw_value)
    except InvalidOperation as exc:
        raise Ga4TransportError(
            f"Invalid decimal metric value for '{field_name}': {raw_value!r}."
        ) from exc


def _parse_run_report_page(data: dict[str, Any]) -> Ga4ReportPage:
    dim_headers = [str(h.get("name", "")) for h in _as_dict_list(data.get("dimensionHeaders"))]
    metric_headers = [str(h.get("name", "")) for h in _as_dict_list(data.get("metricHeaders"))]

    dim_index = {name: idx for idx, name in enumerate(dim_headers)}
    metric_index = {name: idx for idx, name in enumerate(metric_headers)}

    required_dims = ("date", "itemId", "itemVariant")
    required_metrics = ("itemsViewed", "itemsAddedToCart", "itemsPurchased", "itemRevenue")

    raw_rows_obj: object = data.get("rows", [])
    if not isinstance(raw_rows_obj, list):
        raise Ga4TransportError("GA4 runReport 'rows' field must be a list.")
    raw_rows = cast(list[object], raw_rows_obj)

    if raw_rows:
        missing_dims = [d for d in required_dims if d not in dim_index]
        missing_metrics = [m for m in required_metrics if m not in metric_index]
        if missing_dims or missing_metrics:
            raise Ga4TransportError(
                f"GA4 runReport response missing expected headers: "
                f"dims={missing_dims}, metrics={missing_metrics}."
            )

    parsed_rows: list[Ga4ReportRow] = []
    for raw_row_obj in raw_rows:
        raw_row = _as_str_dict(raw_row_obj)
        if raw_row is None:
            raise Ga4TransportError("GA4 runReport row entry must be an object.")
        dim_values_obj: object = raw_row.get("dimensionValues", [])
        metric_values_obj: object = raw_row.get("metricValues", [])
        if not isinstance(dim_values_obj, list) or not isinstance(metric_values_obj, list):
            raise Ga4TransportError("GA4 runReport row missing dimensionValues or metricValues.")
        dim_values = cast(list[object], dim_values_obj)
        metric_values = cast(list[object], metric_values_obj)

        def _dim_val(name: str, dv: list[object] = dim_values) -> str:
            idx = dim_index[name]
            if idx >= len(dv):
                return ""
            cell = _as_str_dict(dv[idx])
            return str(cell.get("value", "")) if cell else ""

        def _metric_val(name: str, mv: list[object] = metric_values) -> str:
            idx = metric_index[name]
            if idx >= len(mv):
                return "0"
            cell = _as_str_dict(mv[idx])
            return str(cell.get("value", "0")) if cell else "0"

        raw_variant = _dim_val("itemVariant")
        parsed_rows.append(
            Ga4ReportRow(
                report_date=_parse_ga4_date(_dim_val("date")),
                item_id=_dim_val("itemId"),
                item_variant=raw_variant if raw_variant else None,
                items_viewed=_parse_int(_metric_val("itemsViewed"), "itemsViewed"),
                items_added_to_cart=_parse_int(_metric_val("itemsAddedToCart"), "itemsAddedToCart"),
                items_purchased=_parse_int(_metric_val("itemsPurchased"), "itemsPurchased"),
                item_revenue=_parse_decimal(_metric_val("itemRevenue"), "itemRevenue"),
            )
        )

    raw_row_count = data.get("rowCount", len(parsed_rows))
    try:
        row_count = int(raw_row_count)
    except (TypeError, ValueError) as exc:
        raise Ga4TransportError(f"Invalid GA4 rowCount value: {raw_row_count!r}.") from exc

    metadata = _as_str_dict(data.get("metadata")) or {}

    sampling_metadatas: list[dict[str, object]] = [
        cast(dict[str, object], dict(entry))
        for entry in _as_dict_list(metadata.get("samplingMetadatas"))
    ]

    empty_reason = metadata.get("emptyReason")
    currency_code = metadata.get("currencyCode")
    time_zone = metadata.get("timeZone")

    return Ga4ReportPage(
        rows=tuple(parsed_rows),
        row_count=row_count,
        is_sampled=bool(sampling_metadatas),
        sampling_metadatas=tuple(sampling_metadatas),
        data_loss_from_other_row=bool(metadata.get("dataLossFromOtherRow", False)),
        empty_reason=str(empty_reason) if empty_reason else None,
        metadata_currency_code=str(currency_code) if currency_code else None,
        metadata_time_zone=str(time_zone) if time_zone else None,
    )
