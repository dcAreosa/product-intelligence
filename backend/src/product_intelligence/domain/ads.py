"""Pure domain contracts, identity normalization, and reconciliation rules for Google Ads."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Protocol

from product_intelligence.domain.products import (
    IngestionStatus,
    SkuNormalizationPolicy,
    normalize_sku_with_policy,
)
from product_intelligence.domain.sync import SyncExecutionFence

GOOGLE_ADS_API_VERSION: str = "v26"
ADS_READONLY_SCOPE: str = "https://www.googleapis.com/auth/adwords"
ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION: str = "daily_campaign_performance_v1"
ACTIVE_ADS_PRODUCT_REPORT_DEFINITION: str = "daily_shopping_performance_v1"
MICRO_CURRENCY_SCALE: Decimal = Decimal("1000000")

AdsLifecycleStatus = Literal["active", "legacy"]
AdsItemIdStrategy = Literal["sku"]
AdsSourceKind = Literal["google_ads_api", "synthetic"]
AdsReportType = Literal["campaign", "product", "all"]
AdsMatchStatus = Literal["matched", "unmatched", "ambiguous", "blank"]

_LANGUAGE_CONSTANT_MAP: dict[str, str] = {
    "languageconstants/1003": "es",
    "languageconstants/1002": "fr",
    "languageconstants/1014": "pt",
}


class AdsValidationError(ValueError):
    """Raised when a Google Ads account, parameter, or report payload fails validation."""


class AdsNotFoundError(LookupError):
    """Raised when a requested Google Ads account does not exist."""


class AdsConfigurationError(RuntimeError):
    """Raised when Google Ads service-account credentials or settings are invalid."""


class AdsTransportError(RuntimeError):
    """Raised when Google Ads REST API calls fail or hit rate/quota limits."""


def normalize_customer_id(raw: str) -> str:
    """Validate and normalize a Google Ads customer ID into a bare digit string."""
    cleaned = raw.strip().replace("-", "")
    if not cleaned or not cleaned.isdigit() or not (6 <= len(cleaned) <= 12):
        raise AdsValidationError(f"Invalid Google Ads customer ID: {raw!r}.")
    return cleaned


def micros_to_currency_decimal(cost_micros: int) -> Decimal:
    """Convert integer Google Ads cost_micros to exact 6-decimal monetary Decimal."""
    return (Decimal(cost_micros) / MICRO_CURRENCY_SCALE).quantize(Decimal("0.000001"))


def normalize_ads_sku(
    raw: str | None,
    *,
    policy: SkuNormalizationPolicy = "upper_trimmed",
) -> str | None:
    """Normalize a Merchant Center product_item_id under explicit policy or None if blank."""
    return normalize_sku_with_policy(raw, policy)


def normalize_ads_product_language(raw: str | None) -> tuple[str | None, str]:
    """Return (raw_clean, normalized_language) preserving unknown constants verbatim."""
    if raw is None:
        return None, ""
    cleaned = raw.strip()
    if not cleaned:
        return None, ""
    mapped = _LANGUAGE_CONSTANT_MAP.get(cleaned.lower())
    if mapped is not None:
        return cleaned, mapped
    return cleaned, cleaned


def normalize_ads_feed_label(raw: str | None) -> tuple[str | None, str]:
    """Return (raw_clean, normalized_feed_label) as lowercase market code or blank."""
    if raw is None:
        return None, ""
    cleaned = raw.strip()
    if not cleaned:
        return None, ""
    return cleaned, cleaned.lower()


def compute_ctr(clicks: int, impressions: int) -> float | None:
    """Compute CTR from aggregated counts, returning None when impressions <= 0."""
    if impressions <= 0:
        return None
    return round(clicks / impressions, 6)


def compute_cpc_decimal(cost_micros: int, clicks: int) -> float | None:
    """Compute average CPC in currency units from aggregated micros and clicks."""
    if clicks <= 0:
        return None
    cost = micros_to_currency_decimal(cost_micros)
    return float((cost / Decimal(clicks)).quantize(Decimal("0.0001")))


def compute_roas(conversions_value: Decimal, cost_micros: int) -> float | None:
    """Compute ROAS as conversions_value / cost when cost_micros > 0."""
    if cost_micros <= 0:
        return None
    cost = micros_to_currency_decimal(cost_micros)
    if cost <= Decimal("0"):
        return None
    return float((conversions_value / cost).quantize(Decimal("0.0001")))


def compute_ads_campaign_content_hash(
    *,
    report_date: date,
    campaign_id: str,
    campaign_name: str,
    campaign_status: str,
    advertising_channel_type: str,
    currency_code: str,
    impressions: int,
    clicks: int,
    cost_micros: int,
    conversions: Decimal,
    conversions_value: Decimal,
) -> str:
    """Compute deterministic SHA-256 hash over a normalized campaign daily fact."""
    payload = {
        "report_date": report_date.isoformat(),
        "campaign_id": campaign_id,
        "campaign_name": campaign_name,
        "campaign_status": campaign_status,
        "advertising_channel_type": advertising_channel_type,
        "currency_code": currency_code,
        "impressions": impressions,
        "clicks": clicks,
        "cost_micros": cost_micros,
        "conversions": f"{conversions:.6f}",
        "conversions_value": f"{conversions_value:.6f}",
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def compute_ads_product_content_hash(
    *,
    report_date: date,
    campaign_id: str,
    campaign_name: str,
    advertising_channel_type: str,
    merchant_id: str,
    product_item_id: str,
    product_language: str,
    product_feed_label: str,
    currency_code: str,
    impressions: int,
    clicks: int,
    cost_micros: int,
    conversions: Decimal,
    conversions_value: Decimal,
) -> str:
    """Compute deterministic SHA-256 hash over a normalized product daily fact."""
    payload = {
        "report_date": report_date.isoformat(),
        "campaign_id": campaign_id,
        "campaign_name": campaign_name,
        "advertising_channel_type": advertising_channel_type,
        "merchant_id": merchant_id,
        "product_item_id": product_item_id,
        "product_language": product_language,
        "product_feed_label": product_feed_label,
        "currency_code": currency_code,
        "impressions": impressions,
        "clicks": clicks,
        "cost_micros": cost_micros,
        "conversions": f"{conversions:.6f}",
        "conversions_value": f"{conversions_value:.6f}",
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True, slots=True)
class AdsAccountConfig:
    """Domain representation of a configured Google Ads account."""

    account_code: str
    customer_id: str
    display_name: str
    currency_code: str
    time_zone: str
    eligible_source_codes: tuple[str, ...]
    merchant_ids: tuple[str, ...]
    item_id_strategy: AdsItemIdStrategy = "sku"
    source_kind: AdsSourceKind = "google_ads_api"
    lifecycle_status: AdsLifecycleStatus = "active"
    is_preferred: bool = True
    config_version: int = 1
    login_customer_id: str | None = None
    sku_normalization_policy: SkuNormalizationPolicy = "upper_trimmed"


@dataclass(frozen=True, slots=True)
class AdsAccountView:
    """Configured Google Ads account summary with import provenance and counts."""

    account_code: str
    customer_id: str
    display_name: str
    currency_code: str
    time_zone: str
    eligible_source_codes: tuple[str, ...]
    merchant_ids: tuple[str, ...]
    item_id_strategy: AdsItemIdStrategy
    source_kind: AdsSourceKind
    lifecycle_status: AdsLifecycleStatus
    is_preferred: bool
    config_version: int
    last_import_status: IngestionStatus | None
    last_import_at: datetime | None
    campaign_fact_rows: int
    product_fact_rows: int


@dataclass(frozen=True, slots=True)
class AdsCustomerMetadata:
    """Live Google Ads customer metadata returned by `FROM customer`."""

    customer_id: str
    descriptive_name: str
    currency_code: str
    time_zone: str
    is_manager: bool
    status: str


@dataclass(frozen=True, slots=True)
class AdsConversionActionMetadata:
    """Conversion action semantic metadata retrieved from `FROM conversion_action`."""

    conversion_action_id: str
    name: str
    category: str
    action_type: str
    status: str
    primary_for_goal: bool | None
    include_in_conversions_metric: bool
    counting_type: str | None
    attribution_model: str | None
    default_currency_code: str | None
    default_value: Decimal | None
    always_use_default_value: bool | None


@dataclass(frozen=True, slots=True)
class AdsAccountDailyRow:
    """Account-level daily baseline observation from `FROM customer`."""

    report_date: date
    impressions: int
    clicks: int
    cost_micros: int
    conversions: Decimal
    conversions_value: Decimal


@dataclass(frozen=True, slots=True)
class AdsCampaignReportRow:
    """Raw campaign daily observation returned by Google Ads GAQL."""

    report_date: date
    campaign_id: str
    campaign_name: str
    campaign_status: str
    advertising_channel_type: str
    impressions: int
    clicks: int
    cost_micros: int
    conversions: Decimal
    conversions_value: Decimal


@dataclass(frozen=True, slots=True)
class AdsProductReportRow:
    """Raw shopping_performance_view daily observation returned by Google Ads GAQL."""

    report_date: date
    campaign_id: str
    campaign_name: str
    advertising_channel_type: str
    merchant_id: str
    raw_product_item_id: str | None
    raw_product_language: str | None
    raw_feed_label: str | None
    impressions: int
    clicks: int
    cost_micros: int
    conversions: Decimal
    conversions_value: Decimal


@dataclass(frozen=True, slots=True)
class AdsAccountReportResult:
    """Paginated result of a customer daily totals query."""

    rows: tuple[AdsAccountDailyRow, ...]
    pages_fetched: int
    pagination_complete: bool


@dataclass(frozen=True, slots=True)
class AdsCampaignReportResult:
    """Paginated result of a campaign daily query."""

    rows: tuple[AdsCampaignReportRow, ...]
    pages_fetched: int
    pagination_complete: bool


@dataclass(frozen=True, slots=True)
class AdsProductReportResult:
    """Paginated result of a shopping_performance_view daily query."""

    rows: tuple[AdsProductReportRow, ...]
    pages_fetched: int
    pagination_complete: bool


@dataclass(frozen=True, slots=True)
class NormalizedAdsCampaignFactInput:
    """Validated and hashed campaign daily fact ready for persistence."""

    report_date: date
    campaign_id: str
    campaign_name: str
    campaign_status: str
    advertising_channel_type: str
    currency_code: str
    impressions: int
    clicks: int
    cost_micros: int
    conversions: Decimal
    conversions_value: Decimal
    content_hash: str


@dataclass(frozen=True, slots=True)
class NormalizedAdsProductFactInput:
    """Validated and hashed shopping product daily fact ready for persistence."""

    report_date: date
    campaign_id: str
    campaign_name: str
    advertising_channel_type: str
    merchant_id: str
    product_item_id: str
    raw_product_item_id: str | None
    normalized_sku: str | None
    product_language: str
    raw_product_language: str | None
    product_feed_label: str
    raw_feed_label: str | None
    currency_code: str
    impressions: int
    clicks: int
    cost_micros: int
    conversions: Decimal
    conversions_value: Decimal
    content_hash: str


@dataclass(frozen=True, slots=True)
class AdsCampaignFactRecord:
    """Persisted campaign daily observation."""

    id: int
    account_code: str
    report_definition: str
    report_date: date
    campaign_id: str
    campaign_name: str
    campaign_status: str
    advertising_channel_type: str
    currency_code: str
    impressions: int
    clicks: int
    cost_micros: int
    conversions: Decimal
    conversions_value: Decimal
    imported_at: datetime


@dataclass(frozen=True, slots=True)
class AdsProductFactRecord:
    """Persisted product daily observation."""

    id: int
    account_code: str
    report_definition: str
    report_date: date
    campaign_id: str
    campaign_name: str
    advertising_channel_type: str
    merchant_id: str
    product_item_id: str
    raw_product_item_id: str | None
    normalized_sku: str | None
    product_language: str
    raw_product_language: str | None
    product_feed_label: str
    raw_feed_label: str | None
    currency_code: str
    impressions: int
    clicks: int
    cost_micros: int
    conversions: Decimal
    conversions_value: Decimal
    imported_at: datetime


@dataclass(frozen=True, slots=True)
class AdsCampaignChannelAggregate:
    """SQL-grouped campaign metrics summed per advertising_channel_type."""

    advertising_channel_type: str
    observation_rows: int
    impressions: int
    clicks: int
    cost_micros: int
    conversions: Decimal
    conversions_value: Decimal


@dataclass(frozen=True, slots=True)
class AdsProductFeedAggregate:
    """SQL-grouped shopping product metrics keyed by merchant, item, language, and feed."""

    merchant_id: str
    product_item_id: str
    raw_product_item_id: str | None
    normalized_sku: str | None
    product_language: str
    raw_product_language: str | None
    product_feed_label: str
    raw_feed_label: str | None
    observation_rows: int
    impressions: int
    clicks: int
    cost_micros: int
    conversions: Decimal
    conversions_value: Decimal


@dataclass(frozen=True, slots=True)
class AdsSummaryInputs:
    """Single-session summary bundle returned by PostgreSQL for AdsQueryService.get_summary."""

    account: AdsAccountConfig
    available_campaign_date_min: date | None
    available_campaign_date_max: date | None
    available_product_date_min: date | None
    available_product_date_max: date | None
    channel_aggregates: tuple[AdsCampaignChannelAggregate, ...]
    product_aggregates: tuple[AdsProductFeedAggregate, ...]
    catalog_candidates: tuple[AdsCatalogCandidate, ...]


@dataclass(frozen=True, slots=True)
class AdsImportSummary:
    """Result summary of a single campaign or product import snapshot."""

    run_id: int | None
    account_code: str
    report_type: AdsReportType
    report_definition: str
    status: IngestionStatus
    records_total: int
    records_created: int
    records_updated: int
    records_unchanged: int
    records_removed: int
    dry_run: bool = False
    error_summary: str | None = None


@dataclass(frozen=True, slots=True)
class AdsImportRunView:
    """Persisted Google Ads import run audit row."""

    id: int
    account_code: str
    display_name: str
    report_type: AdsReportType
    report_definition: str
    date_start: date
    date_end: date
    currency_code: str
    status: IngestionStatus
    records_total: int
    records_created: int
    records_updated: int
    records_unchanged: int
    records_removed: int
    quality_metadata: dict[str, object]
    error_summary: str | None
    started_at: datetime
    finished_at: datetime | None


@dataclass(frozen=True, slots=True)
class AdsCatalogCandidate:
    """Eligible WooCommerce source product candidate for SKU-based Ads matching."""

    source_product_id: int
    canonical_product_id: int
    canonical_title: str
    source_code: str
    external_id: str
    sku: str | None
    is_active: bool = True


@dataclass(frozen=True, slots=True)
class AdsSkuResolution:
    """Deterministic match outcome for a Merchant product_item_id against eligible catalog."""

    match_status: AdsMatchStatus
    raw_product_item_id: str
    normalized_sku: str | None
    source_product_id: int | None
    canonical_product_id: int | None
    canonical_title: str | None
    matched_source_code: str | None
    identity_provenance: str | None
    candidate_canonical_ids: tuple[int, ...] = ()
    explanation: str = ""


def build_ads_sku_index(
    candidates: Sequence[AdsCatalogCandidate],
    eligible_source_codes: Sequence[str],
    *,
    sku_normalization_policy: SkuNormalizationPolicy = "upper_trimmed",
) -> dict[str, list[AdsCatalogCandidate]]:
    """Build policy-normalized exact-SKU lookup scoped strictly to eligible sources."""
    eligible = set(eligible_source_codes)
    index: dict[str, list[AdsCatalogCandidate]] = defaultdict(list)
    seen: set[tuple[str, int]] = set()
    for candidate in candidates:
        if candidate.source_code not in eligible:
            continue
        norm_sku = normalize_ads_sku(candidate.sku, policy=sku_normalization_policy)
        if norm_sku is None:
            continue
        dedup_key = (norm_sku, candidate.source_product_id)
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        index[norm_sku].append(candidate)
    return dict(index)


def resolve_ads_product_sku(
    raw_product_item_id: str | None,
    sku_index: dict[str, list[AdsCatalogCandidate]],
    *,
    sku_normalization_policy: SkuNormalizationPolicy = "upper_trimmed",
) -> AdsSkuResolution:
    """Resolve one Merchant item ID deterministically without fuzzy matching."""
    cleaned_raw = raw_product_item_id.strip() if raw_product_item_id is not None else ""
    norm_sku = normalize_ads_sku(cleaned_raw, policy=sku_normalization_policy)
    if norm_sku is None:
        return AdsSkuResolution(
            match_status="blank",
            raw_product_item_id="",
            normalized_sku=None,
            source_product_id=None,
            canonical_product_id=None,
            canonical_title=None,
            matched_source_code=None,
            identity_provenance=None,
            candidate_canonical_ids=(),
            explanation="Blank Merchant product_item_id; never attributed to catalog products.",
        )

    hits = sku_index.get(norm_sku, [])
    if not hits:
        return AdsSkuResolution(
            match_status="unmatched",
            raw_product_item_id=cleaned_raw,
            normalized_sku=norm_sku,
            source_product_id=None,
            canonical_product_id=None,
            canonical_title=None,
            matched_source_code=None,
            identity_provenance=None,
            candidate_canonical_ids=(),
            explanation=(
                f"No exact case-insensitive SKU match for '{norm_sku}' in eligible catalog."
            ),
        )

    canonical_ids = tuple(sorted({h.canonical_product_id for h in hits}))
    same_source_collision = any(
        len({h.source_product_id for h in hits if h.source_code == src}) > 1
        for src in {h.source_code for h in hits}
    )
    if len(canonical_ids) > 1 or same_source_collision:
        return AdsSkuResolution(
            match_status="ambiguous",
            raw_product_item_id=cleaned_raw,
            normalized_sku=norm_sku,
            source_product_id=None,
            canonical_product_id=None,
            canonical_title=None,
            matched_source_code=None,
            identity_provenance=None,
            candidate_canonical_ids=canonical_ids,
            explanation=(
                f"Ambiguous SKU '{norm_sku}' maps to {len(canonical_ids)} canonical products "
                f"{list(canonical_ids)} or multiple source products; left unattributed."
            ),
        )

    chosen = min(hits, key=lambda h: (not h.is_active, h.source_product_id))
    return AdsSkuResolution(
        match_status="matched",
        raw_product_item_id=cleaned_raw,
        normalized_sku=norm_sku,
        source_product_id=chosen.source_product_id,
        canonical_product_id=chosen.canonical_product_id,
        canonical_title=chosen.canonical_title,
        matched_source_code=chosen.source_code,
        identity_provenance=f"{chosen.source_code}:sku:{chosen.external_id}",
        candidate_canonical_ids=canonical_ids,
        explanation=f"Exact case-insensitive SKU '{norm_sku}' matched {chosen.source_code}.",
    )


class AdsAccessTokenProvider(Protocol):
    """Protocol providing read-only OAuth2 access tokens for Google Ads API."""

    def get_access_token(self) -> str: ...


class GoogleAdsApiClient(Protocol):
    """Protocol for read-only Google Ads REST reporting operations."""

    async def fetch_customer_metadata(
        self,
        *,
        customer_id: str,
        login_customer_id: str | None = None,
    ) -> AdsCustomerMetadata: ...

    async def fetch_conversion_actions(
        self,
        *,
        customer_id: str,
        login_customer_id: str | None = None,
    ) -> tuple[AdsConversionActionMetadata, ...]: ...

    async def fetch_account_daily_totals(
        self,
        *,
        customer_id: str,
        date_start: date,
        date_end: date,
        login_customer_id: str | None = None,
        max_pages: int = 20,
    ) -> AdsAccountReportResult: ...

    async def fetch_campaign_daily_report(
        self,
        *,
        customer_id: str,
        date_start: date,
        date_end: date,
        login_customer_id: str | None = None,
        max_pages: int = 50,
    ) -> AdsCampaignReportResult: ...

    async def fetch_shopping_product_daily_report(
        self,
        *,
        customer_id: str,
        date_start: date,
        date_end: date,
        login_customer_id: str | None = None,
        max_pages: int = 100,
    ) -> AdsProductReportResult: ...


class AdsIngestionRepository(Protocol):
    """Persistence boundary for Google Ads accounts, import audit runs, and daily facts."""

    async def upsert_account(self, config: AdsAccountConfig) -> AdsAccountConfig: ...

    async def get_account(self, account_code: str) -> AdsAccountConfig | None: ...

    async def list_eligible_catalog_candidates(
        self,
        eligible_source_codes: Sequence[str],
    ) -> Sequence[AdsCatalogCandidate]: ...

    async def preview_campaign_snapshot(
        self,
        *,
        account_code: str,
        report_definition: str,
        date_start: date,
        date_end: date,
        facts: Sequence[NormalizedAdsCampaignFactInput],
    ) -> AdsImportSummary: ...

    async def preview_product_snapshot(
        self,
        *,
        account_code: str,
        report_definition: str,
        date_start: date,
        date_end: date,
        facts: Sequence[NormalizedAdsProductFactInput],
    ) -> AdsImportSummary: ...

    async def import_campaign_snapshot(
        self,
        *,
        account_code: str,
        report_definition: str,
        currency_code: str,
        date_start: date,
        date_end: date,
        quality_metadata: dict[str, object],
        facts: Sequence[NormalizedAdsCampaignFactInput],
        fence: SyncExecutionFence | None = None,
    ) -> AdsImportSummary: ...

    async def import_product_snapshot(
        self,
        *,
        account_code: str,
        report_definition: str,
        currency_code: str,
        date_start: date,
        date_end: date,
        quality_metadata: dict[str, object],
        facts: Sequence[NormalizedAdsProductFactInput],
        fence: SyncExecutionFence | None = None,
    ) -> AdsImportSummary: ...

    async def import_combined_snapshot(
        self,
        *,
        account_code: str,
        campaign_report_definition: str,
        product_report_definition: str,
        currency_code: str,
        date_start: date,
        date_end: date,
        campaign_quality_metadata: dict[str, object],
        product_quality_metadata: dict[str, object],
        campaign_facts: Sequence[NormalizedAdsCampaignFactInput],
        product_facts: Sequence[NormalizedAdsProductFactInput],
        fence: SyncExecutionFence | None = None,
    ) -> tuple[AdsImportSummary, AdsImportSummary]: ...

    async def record_failed_import(
        self,
        *,
        account_code: str,
        report_type: AdsReportType,
        report_definition: str,
        currency_code: str,
        date_start: date,
        date_end: date,
        total_records: int,
        quality_metadata: dict[str, object],
        error_summary: str,
    ) -> int: ...


class AdsQueryRepository(Protocol):
    """Read-only query boundary for Google Ads reporting metadata and persisted facts."""

    async def list_accounts(self) -> Sequence[AdsAccountView]: ...

    async def get_account_view(self, account_code: str) -> AdsAccountView | None: ...

    async def get_account_config(self, account_code: str) -> AdsAccountConfig | None: ...

    async def list_import_runs(
        self,
        *,
        account_code: str | None = None,
        limit: int = 20,
    ) -> Sequence[AdsImportRunView]: ...

    async def get_date_bounds(
        self,
        *,
        account_code: str,
    ) -> tuple[date | None, date | None, date | None, date | None]: ...

    async def list_campaign_facts(
        self,
        *,
        account_code: str,
        report_definition: str,
        date_from: date,
        date_to: date,
    ) -> Sequence[AdsCampaignFactRecord]: ...

    async def list_product_facts(
        self,
        *,
        account_code: str,
        report_definition: str,
        date_from: date,
        date_to: date,
    ) -> Sequence[AdsProductFactRecord]: ...

    async def list_product_feed_aggregates(
        self,
        *,
        account_code: str,
        report_definition: str,
        date_from: date,
        date_to: date,
        product_language: str | None = None,
        product_feed_label: str | None = None,
    ) -> Sequence[AdsProductFeedAggregate]: ...

    async def get_summary_inputs(
        self,
        *,
        account_code: str,
        campaign_report_definition: str,
        product_report_definition: str,
        date_from: date,
        date_to: date,
    ) -> AdsSummaryInputs: ...

    async def list_eligible_catalog_candidates(
        self,
        eligible_source_codes: Sequence[str],
    ) -> Sequence[AdsCatalogCandidate]: ...
