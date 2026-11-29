"""Read-only HTTP and service-account client for Google Ads REST API v26."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, cast

import httpx
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2 import service_account

from product_intelligence.domain.ads import (
    ADS_READONLY_SCOPE,
    GOOGLE_ADS_API_VERSION,
    AdsAccessTokenProvider,
    AdsAccountDailyRow,
    AdsAccountReportResult,
    AdsCampaignReportResult,
    AdsCampaignReportRow,
    AdsConfigurationError,
    AdsConversionActionMetadata,
    AdsCustomerMetadata,
    AdsProductReportResult,
    AdsProductReportRow,
    AdsTransportError,
    GoogleAdsApiClient,
    normalize_customer_id,
)

_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
_DEFAULT_ADS_BASE_URL = f"https://googleads.googleapis.com/{GOOGLE_ADS_API_VERSION}"

logger = logging.getLogger(__name__)


def _as_dict(value: object) -> dict[str, Any]:
    if isinstance(value, dict):
        return cast(dict[str, Any], value)
    return {}


def _as_dict_list(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [
        cast(dict[str, Any], item) for item in cast(list[object], value) if isinstance(item, dict)
    ]


def _parse_retry_after(header_value: str | None, attempt: int) -> float:
    if header_value:
        try:
            parsed = float(header_value.strip())
            if parsed > 0:
                return min(parsed, 30.0)
        except ValueError:
            pass
    return min(2.0**attempt, 8.0)


def _extract_ads_error_detail(response: httpx.Response) -> str:
    """Extract concise non-secret Google Ads structured error context from HTTP errors."""
    try:
        payload: object = response.json()
    except ValueError:
        text = response.text.strip()
        return text[:300] if text else f"HTTP {response.status_code}"

    root = _as_dict(payload)
    err = _as_dict(root.get("error"))
    if not err:
        return f"HTTP {response.status_code}"

    status = str(err.get("status") or "").strip()
    message = str(err.get("message") or "").strip()
    codes: list[str] = []
    request_id = ""
    for detail in _as_dict_list(err.get("details")):
        if not request_id and isinstance(detail.get("requestId"), str):
            request_id = str(detail["requestId"])
        for inner in _as_dict_list(detail.get("errors")):
            code_map = _as_dict(inner.get("errorCode"))
            for k, v in code_map.items():
                codes.append(f"{k}={v}")
            inner_msg = str(inner.get("message") or "").strip()
            if inner_msg and inner_msg not in message:
                message = f"{message} ({inner_msg})" if message else inner_msg

    parts: list[str] = []
    if status:
        parts.append(status)
    if codes:
        parts.append(",".join(codes[:3]))
    if message:
        parts.append(message[:240])
    if request_id:
        parts.append(f"requestId={request_id}")
    return " | ".join(parts) if parts else f"HTTP {response.status_code}"


def _parse_nonneg_int(value: object, *, field_name: str) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    if isinstance(value, (int, float, str)):
        try:
            parsed = int(value)
        except ValueError as exc:
            raise AdsTransportError(f"Google Ads field '{field_name}' must be an integer.") from exc
        if parsed < 0:
            raise AdsTransportError(f"Google Ads field '{field_name}' must be >= 0.")
        return parsed
    raise AdsTransportError(f"Google Ads field '{field_name}' has invalid type.")


def _parse_nonneg_decimal(value: object, *, field_name: str) -> Decimal:
    if isinstance(value, bool) or value is None:
        return Decimal("0.000000")
    if isinstance(value, (int, float, str)):
        try:
            parsed = Decimal(str(value)).quantize(Decimal("0.000001"))
        except InvalidOperation as exc:
            raise AdsTransportError(f"Google Ads field '{field_name}' must be decimal.") from exc
        if parsed < Decimal("0"):
            raise AdsTransportError(f"Google Ads field '{field_name}' must be >= 0.")
        return parsed
    raise AdsTransportError(f"Google Ads field '{field_name}' has invalid type.")


def _parse_optional_decimal(value: object) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, str)):
        try:
            return Decimal(str(value)).quantize(Decimal("0.000001"))
        except InvalidOperation:
            return None
    return None


def _parse_iso_date(value: object, *, context: str) -> date:
    if not isinstance(value, str) or not value.strip():
        raise AdsTransportError(f"Missing segments.date in Google Ads {context} row.")
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise AdsTransportError(
            f"Invalid segments.date {value!r} in Google Ads {context} row."
        ) from exc


class ServiceAccountAdsTokenProvider(AdsAccessTokenProvider):
    """Obtain read-only OAuth2 bearer tokens for Google Ads using a service account."""

    def __init__(
        self,
        *,
        credentials_path: str | None = None,
        credentials_json: str | None = None,
        request_factory: Callable[[], Any] = GoogleAuthRequest,
    ) -> None:
        self._credentials_path = credentials_path.strip() if credentials_path else None
        self._credentials_json = credentials_json.strip() if credentials_json else None
        self._request_factory = request_factory
        self._credentials: Any | None = None

    def _load_credentials(self) -> Any:
        creds_cls = cast(Any, service_account.Credentials)
        if self._credentials_json:
            try:
                info: object = json.loads(self._credentials_json)
            except json.JSONDecodeError as exc:
                raise AdsConfigurationError(
                    "Google Ads service account JSON is not valid JSON."
                ) from exc
            if not isinstance(info, dict):
                raise AdsConfigurationError("Google Ads service account JSON must be an object.")
            try:
                return creds_cls.from_service_account_info(
                    info,
                    scopes=[ADS_READONLY_SCOPE],
                )
            except (ValueError, GoogleAuthError) as exc:
                raise AdsConfigurationError(
                    "Google Ads service account JSON is missing required credential fields."
                ) from exc

        if self._credentials_path:
            path = Path(self._credentials_path)
            if not path.is_file():
                raise AdsConfigurationError(
                    f"Google Ads service account credentials file does not exist: {path.name}."
                )
            try:
                return creds_cls.from_service_account_file(
                    str(path),
                    scopes=[ADS_READONLY_SCOPE],
                )
            except (OSError, ValueError, GoogleAuthError) as exc:
                raise AdsConfigurationError(
                    f"Failed to load Google Ads service account credentials file {path.name}."
                ) from exc

        raise AdsConfigurationError(
            "Google Ads credentials are not configured. Provide GOOGLE_ADS_CREDENTIALS_PATH "
            "or GOOGLE_ADS_CREDENTIALS_JSON (or GA4 service-account fallback)."
        )

    def get_access_token(self) -> str:
        """Return a fresh or cached OAuth2 access token with adwords scope."""
        creds = self._credentials
        if creds is None:
            creds = self._load_credentials()
            self._credentials = creds

        if not creds.valid or not creds.token:
            try:
                creds.refresh(self._request_factory())
            except GoogleAuthError as exc:
                raise AdsTransportError(
                    f"Failed to refresh Google Ads OAuth2 token: {type(exc).__name__}."
                ) from exc

        token = creds.token
        if not isinstance(token, str) or not token:
            raise AdsTransportError("Google Ads OAuth2 token refresh returned an empty token.")
        return token


class HttpxGoogleAdsClient(GoogleAdsApiClient):
    """Async read-only Google Ads API v26 REST client with bounded retries and full pagination."""

    def __init__(
        self,
        *,
        token_provider: AdsAccessTokenProvider,
        base_url: str = _DEFAULT_ADS_BASE_URL,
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

    def _build_headers(self, *, login_customer_id: str | None) -> dict[str, str]:
        token = self._token_provider.get_access_token()
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }
        if login_customer_id and login_customer_id.strip():
            headers["login-customer-id"] = normalize_customer_id(login_customer_id)
        return headers

    async def _post_search_page(
        self,
        *,
        client: httpx.AsyncClient,
        customer_id: str,
        query: str,
        page_token: str | None,
        login_customer_id: str | None,
        query_label: str,
    ) -> dict[str, Any]:
        norm_cid = normalize_customer_id(customer_id)
        url = f"{self._base_url}/customers/{norm_cid}/googleAds:search"
        payload: dict[str, object] = {"query": query}
        if page_token:
            payload["pageToken"] = page_token

        last_error = "unknown error"
        for attempt in range(self._max_retries + 1):
            headers = self._build_headers(login_customer_id=login_customer_id)
            try:
                response = await client.post(url, json=payload, headers=headers)
            except httpx.TimeoutException as exc:
                last_error = f"request timed out after {self._timeout_seconds}s"
                if attempt < self._max_retries:
                    await self._sleep_fn(min(2.0**attempt, 8.0))
                    continue
                raise AdsTransportError(f"Google Ads {query_label} failed ({last_error}).") from exc
            except httpx.RequestError as exc:
                last_error = f"network transport error ({type(exc).__name__})"
                if attempt < self._max_retries:
                    await self._sleep_fn(min(2.0**attempt, 8.0))
                    continue
                raise AdsTransportError(f"Google Ads {query_label} failed ({last_error}).") from exc

            if response.status_code in _RETRYABLE_STATUS_CODES:
                detail = _extract_ads_error_detail(response)
                last_error = f"HTTP {response.status_code}: {detail}"
                logger.warning(
                    "Google Ads retryable error customer_id=%s query=%s status=%s attempt=%d/%d",
                    norm_cid,
                    query_label,
                    response.status_code,
                    attempt + 1,
                    self._max_retries + 1,
                )
                if attempt < self._max_retries:
                    delay = _parse_retry_after(response.headers.get("Retry-After"), attempt)
                    await self._sleep_fn(delay)
                    continue
                raise AdsTransportError(
                    f"Google Ads {query_label} exhausted retries ({last_error})."
                )

            if response.status_code >= 400:
                detail = _extract_ads_error_detail(response)
                logger.error(
                    "Google Ads API rejected request customer_id=%s query=%s status=%s detail=%s",
                    norm_cid,
                    query_label,
                    response.status_code,
                    detail,
                )
                raise AdsTransportError(
                    f"Google Ads {query_label} returned HTTP {response.status_code}: {detail}"
                )

            try:
                parsed: object = response.json()
            except ValueError as exc:
                raise AdsTransportError(f"Google Ads {query_label} returned invalid JSON.") from exc
            if not isinstance(parsed, dict):
                raise AdsTransportError(
                    f"Google Ads {query_label} response root must be a JSON object."
                )
            return cast(dict[str, Any], parsed)

        raise AdsTransportError(f"Google Ads {query_label} failed ({last_error}).")

    async def _search_all_pages(
        self,
        *,
        customer_id: str,
        query: str,
        login_customer_id: str | None,
        max_pages: int,
        query_label: str,
    ) -> tuple[list[dict[str, Any]], int, bool]:
        if max_pages < 1:
            raise AdsTransportError("max_pages must be >= 1.")

        all_results: list[dict[str, Any]] = []
        pages_fetched = 0
        page_token: str | None = None
        pagination_complete = False

        async with httpx.AsyncClient(
            timeout=httpx.Timeout(self._timeout_seconds),
            transport=self._transport,
        ) as client:
            while pages_fetched < max_pages:
                data = await self._post_search_page(
                    client=client,
                    customer_id=customer_id,
                    query=query,
                    page_token=page_token,
                    login_customer_id=login_customer_id,
                    query_label=query_label,
                )
                pages_fetched += 1
                all_results.extend(_as_dict_list(data.get("results")))
                raw_next = data.get("nextPageToken")
                next_token = str(raw_next).strip() if isinstance(raw_next, str) else ""
                if not next_token:
                    pagination_complete = True
                    break
                page_token = next_token

        if not pagination_complete:
            raise AdsTransportError(
                f"Incomplete Google Ads pagination for {query_label}: reached "
                f"max_pages={max_pages} with remaining nextPageToken."
            )

        logger.info(
            "Google Ads GAQL completed customer_id=%s query=%s pages=%d rows=%d",
            customer_id,
            query_label,
            pages_fetched,
            len(all_results),
        )
        return all_results, pages_fetched, pagination_complete

    async def fetch_customer_metadata(
        self,
        *,
        customer_id: str,
        login_customer_id: str | None = None,
    ) -> AdsCustomerMetadata:
        query = (
            "SELECT customer.id, customer.descriptive_name, customer.currency_code, "
            "customer.time_zone, customer.manager, customer.status FROM customer"
        )
        rows, _, _ = await self._search_all_pages(
            customer_id=customer_id,
            query=query,
            login_customer_id=login_customer_id,
            max_pages=2,
            query_label="customer_metadata",
        )
        if not rows:
            raise AdsTransportError(f"No customer metadata returned for customer_id={customer_id}.")
        c = _as_dict(rows[0].get("customer"))
        return AdsCustomerMetadata(
            customer_id=str(c.get("id") or customer_id),
            descriptive_name=str(c.get("descriptiveName") or ""),
            currency_code=str(c.get("currencyCode") or "").upper(),
            time_zone=str(c.get("timeZone") or ""),
            is_manager=bool(c.get("manager", False)),
            status=str(c.get("status") or ""),
        )

    async def fetch_conversion_actions(
        self,
        *,
        customer_id: str,
        login_customer_id: str | None = None,
    ) -> tuple[AdsConversionActionMetadata, ...]:
        query = (
            "SELECT conversion_action.id, conversion_action.name, "
            "conversion_action.category, conversion_action.type, "
            "conversion_action.status, conversion_action.primary_for_goal, "
            "conversion_action.include_in_conversions_metric, "
            "conversion_action.counting_type, "
            "conversion_action.attribution_model_settings.attribution_model, "
            "conversion_action.value_settings.default_currency_code, "
            "conversion_action.value_settings.default_value, "
            "conversion_action.value_settings.always_use_default_value "
            "FROM conversion_action ORDER BY conversion_action.id"
        )
        rows, _, _ = await self._search_all_pages(
            customer_id=customer_id,
            query=query,
            login_customer_id=login_customer_id,
            max_pages=10,
            query_label="conversion_actions",
        )
        actions: list[AdsConversionActionMetadata] = []
        for r in rows:
            ca = _as_dict(r.get("conversionAction"))
            attr = _as_dict(ca.get("attributionModelSettings"))
            val = _as_dict(ca.get("valueSettings"))
            actions.append(
                AdsConversionActionMetadata(
                    conversion_action_id=str(ca.get("id") or ""),
                    name=str(ca.get("name") or ""),
                    category=str(ca.get("category") or ""),
                    action_type=str(ca.get("type") or ""),
                    status=str(ca.get("status") or ""),
                    primary_for_goal=(
                        bool(ca["primaryForGoal"])
                        if "primaryForGoal" in ca and ca["primaryForGoal"] is not None
                        else None
                    ),
                    include_in_conversions_metric=bool(ca.get("includeInConversionsMetric", False)),
                    counting_type=(
                        str(ca["countingType"]) if ca.get("countingType") is not None else None
                    ),
                    attribution_model=(
                        str(attr["attributionModel"])
                        if attr.get("attributionModel") is not None
                        else None
                    ),
                    default_currency_code=(
                        str(val["defaultCurrencyCode"])
                        if val.get("defaultCurrencyCode") is not None
                        else None
                    ),
                    default_value=_parse_optional_decimal(val.get("defaultValue")),
                    always_use_default_value=(
                        bool(val["alwaysUseDefaultValue"])
                        if "alwaysUseDefaultValue" in val
                        and val["alwaysUseDefaultValue"] is not None
                        else None
                    ),
                )
            )
        return tuple(actions)

    async def fetch_account_daily_totals(
        self,
        *,
        customer_id: str,
        date_start: date,
        date_end: date,
        login_customer_id: str | None = None,
        max_pages: int = 20,
    ) -> AdsAccountReportResult:
        query = (
            "SELECT segments.date, metrics.impressions, metrics.clicks, "
            "metrics.cost_micros, metrics.conversions, metrics.conversions_value "
            f"FROM customer WHERE segments.date BETWEEN '{date_start.isoformat()}' "
            f"AND '{date_end.isoformat()}' ORDER BY segments.date ASC"
        )
        rows, pages, complete = await self._search_all_pages(
            customer_id=customer_id,
            query=query,
            login_customer_id=login_customer_id,
            max_pages=max_pages,
            query_label="account_daily_totals",
        )
        parsed: list[AdsAccountDailyRow] = []
        for r in rows:
            seg = _as_dict(r.get("segments"))
            met = _as_dict(r.get("metrics"))
            parsed.append(
                AdsAccountDailyRow(
                    report_date=_parse_iso_date(seg.get("date"), context="customer"),
                    impressions=_parse_nonneg_int(met.get("impressions"), field_name="impressions"),
                    clicks=_parse_nonneg_int(met.get("clicks"), field_name="clicks"),
                    cost_micros=_parse_nonneg_int(met.get("costMicros"), field_name="costMicros"),
                    conversions=_parse_nonneg_decimal(
                        met.get("conversions"), field_name="conversions"
                    ),
                    conversions_value=_parse_nonneg_decimal(
                        met.get("conversionsValue"), field_name="conversionsValue"
                    ),
                )
            )
        return AdsAccountReportResult(
            rows=tuple(parsed), pages_fetched=pages, pagination_complete=complete
        )

    async def fetch_campaign_daily_report(
        self,
        *,
        customer_id: str,
        date_start: date,
        date_end: date,
        login_customer_id: str | None = None,
        max_pages: int = 50,
    ) -> AdsCampaignReportResult:
        query = (
            "SELECT segments.date, campaign.id, campaign.name, campaign.status, "
            "campaign.advertising_channel_type, metrics.impressions, metrics.clicks, "
            "metrics.cost_micros, metrics.conversions, metrics.conversions_value "
            f"FROM campaign WHERE segments.date BETWEEN '{date_start.isoformat()}' "
            f"AND '{date_end.isoformat()}' "
            "ORDER BY segments.date ASC, campaign.id ASC"
        )
        rows, pages, complete = await self._search_all_pages(
            customer_id=customer_id,
            query=query,
            login_customer_id=login_customer_id,
            max_pages=max_pages,
            query_label="campaign_daily_report",
        )
        parsed: list[AdsCampaignReportRow] = []
        for r in rows:
            seg = _as_dict(r.get("segments"))
            camp = _as_dict(r.get("campaign"))
            met = _as_dict(r.get("metrics"))
            parsed.append(
                AdsCampaignReportRow(
                    report_date=_parse_iso_date(seg.get("date"), context="campaign"),
                    campaign_id=str(camp.get("id") or "").strip(),
                    campaign_name=str(camp.get("name") or "").strip(),
                    campaign_status=str(camp.get("status") or "").strip(),
                    advertising_channel_type=str(camp.get("advertisingChannelType") or "").strip(),
                    impressions=_parse_nonneg_int(met.get("impressions"), field_name="impressions"),
                    clicks=_parse_nonneg_int(met.get("clicks"), field_name="clicks"),
                    cost_micros=_parse_nonneg_int(met.get("costMicros"), field_name="costMicros"),
                    conversions=_parse_nonneg_decimal(
                        met.get("conversions"), field_name="conversions"
                    ),
                    conversions_value=_parse_nonneg_decimal(
                        met.get("conversionsValue"), field_name="conversionsValue"
                    ),
                )
            )
        return AdsCampaignReportResult(
            rows=tuple(parsed), pages_fetched=pages, pagination_complete=complete
        )

    async def fetch_shopping_product_daily_report(
        self,
        *,
        customer_id: str,
        date_start: date,
        date_end: date,
        login_customer_id: str | None = None,
        max_pages: int = 100,
    ) -> AdsProductReportResult:
        query = (
            "SELECT segments.date, campaign.id, campaign.name, "
            "campaign.advertising_channel_type, segments.product_merchant_id, "
            "segments.product_item_id, segments.product_language, "
            "segments.product_feed_label, metrics.impressions, metrics.clicks, "
            "metrics.cost_micros, metrics.conversions, metrics.conversions_value "
            "FROM shopping_performance_view "
            f"WHERE segments.date BETWEEN '{date_start.isoformat()}' AND '{date_end.isoformat()}'"
        )
        rows, pages, complete = await self._search_all_pages(
            customer_id=customer_id,
            query=query,
            login_customer_id=login_customer_id,
            max_pages=max_pages,
            query_label="shopping_performance_view",
        )
        parsed: list[AdsProductReportRow] = []
        for r in rows:
            seg = _as_dict(r.get("segments"))
            camp = _as_dict(r.get("campaign"))
            met = _as_dict(r.get("metrics"))
            raw_pid = seg.get("productItemId")
            raw_lang = seg.get("productLanguage")
            raw_lbl = seg.get("productFeedLabel")
            parsed.append(
                AdsProductReportRow(
                    report_date=_parse_iso_date(
                        seg.get("date"), context="shopping_performance_view"
                    ),
                    campaign_id=str(camp.get("id") or "").strip(),
                    campaign_name=str(camp.get("name") or "").strip(),
                    advertising_channel_type=str(camp.get("advertisingChannelType") or "").strip(),
                    merchant_id=str(seg.get("productMerchantId") or "").strip(),
                    raw_product_item_id=str(raw_pid) if raw_pid is not None else None,
                    raw_product_language=str(raw_lang) if raw_lang is not None else None,
                    raw_feed_label=str(raw_lbl) if raw_lbl is not None else None,
                    impressions=_parse_nonneg_int(met.get("impressions"), field_name="impressions"),
                    clicks=_parse_nonneg_int(met.get("clicks"), field_name="clicks"),
                    cost_micros=_parse_nonneg_int(met.get("costMicros"), field_name="costMicros"),
                    conversions=_parse_nonneg_decimal(
                        met.get("conversions"), field_name="conversions"
                    ),
                    conversions_value=_parse_nonneg_decimal(
                        met.get("conversionsValue"), field_name="conversionsValue"
                    ),
                )
            )
        return AdsProductReportResult(
            rows=tuple(parsed), pages_fetched=pages, pagination_complete=complete
        )
