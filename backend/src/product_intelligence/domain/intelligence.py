"""Pure domain contracts for the Unified Product Intelligence Workspace."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Protocol

from product_intelligence.domain.categories import (
    CategoryHierarchyStatus,
    PriceTaxBasis,
)
from product_intelligence.domain.comparison import (
    ComparisonDelta,
    MetricDistributionStats,
    MetricRegistryEntry,
    WindowCoverageReport,
)
from product_intelligence.domain.explorer_filters import (
    AssortmentScope,
    ExplorerMetricFilter,
)
from product_intelligence.domain.gsc import GscMatchKind
from product_intelligence.domain.quality import AnalyticalQualityMetadata
from product_intelligence.domain.sync import DateInterval

SourceAvailabilityState = Literal[
    "not_configured",
    "never_imported",
    "import_failed_or_incomplete",
    "no_observations_in_window",
    "observations_unmatched",
    "matched_available",
]

ProductScopeKind = Literal["source_product", "canonical_group"]


@dataclass(frozen=True, slots=True)
class SourceAvailabilityStatus:
    """Explicit availability, provenance, and freshness state for a data source."""

    state: SourceAvailabilityState
    source_kind: str | None
    property_code: str | None
    last_import_at: datetime | None
    last_import_status: str | None
    latest_data_date: date | None
    note: str
    external_property_id: str | None = None
    lifecycle_status: str | None = None
    is_preferred: bool | None = None


@dataclass(frozen=True, slots=True)
class IntelligenceSourceOption:
    """Selectable WooCommerce/catalog source system."""

    code: str
    name: str
    source_type: str
    product_count: int
    last_import_at: datetime | None
    price_tax_basis: PriceTaxBasis = "unspecified"
    price_tax_basis_provenance: str | None = None
    price_tax_basis_verified_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class IntelligencePropertyOption:
    """Selectable GSC, GA4, or Google Ads property/account compatible with a source system."""

    property_code: str
    display_name: str
    source_kind: str
    eligible_source_codes: tuple[str, ...]
    currency_code: str | None = None
    site_url: str | None = None
    ga4_property_id: str | None = None
    lifecycle_status: str | None = None
    is_preferred: bool = False
    reporting_timezone: str | None = None
    coverage_start_date: date | None = None
    coverage_end_date: date | None = None
    coverage_intervals: tuple[DateInterval, ...] = ()
    max_observed_fact_date: date | None = None
    last_succeeded_import_at: datetime | None = None


CategoryMembershipRule = Literal["exact_assigned"]


@dataclass(frozen=True, slots=True)
class CategoryOption:
    """Source-scoped normalized product category identity with optional display metadata."""

    external_category_id: str
    name: str
    slug: str | None = None
    product_count: int | None = None
    is_authoritative_id: bool = True
    parent_external_category_id: str | None = None
    hierarchy_path: str | None = None
    hierarchy_status: CategoryHierarchyStatus = "unknown"
    depth: int | None = None


@dataclass(frozen=True, slots=True)
class IntelligenceContext:
    """Available sources, compatible analytics properties, and categories."""

    sources: tuple[IntelligenceSourceOption, ...]
    gsc_properties: tuple[IntelligencePropertyOption, ...]
    ga4_properties: tuple[IntelligencePropertyOption, ...]
    categories: tuple[str, ...]
    category_options: tuple[CategoryOption, ...] = ()
    ads_accounts: tuple[IntelligencePropertyOption, ...] = ()


@dataclass(frozen=True, slots=True)
class UnifiedProductListItem:
    """Unified product row combining commercial context, GSC, GA4, and Google Ads metrics."""

    canonical_product_id: int
    canonical_title: str
    canonical_slug: str
    confirmed_member_count: int
    source_product_id: int
    source_code: str
    source_name: str
    external_id: str
    sku: str | None
    category_name: str | None
    status: str
    stock_status: str
    stock_quantity: int | None
    price_amount: Decimal | None
    currency: str
    permalink: str | None
    last_seen_at: datetime
    source_modified_at: datetime | None
    gsc_clicks: int | None
    gsc_impressions: int | None
    gsc_ctr: float | None
    gsc_avg_position: float | None
    gsc_availability: SourceAvailabilityState
    ga4_items_viewed: int | None
    ga4_items_purchased: int | None
    ga4_item_revenue: Decimal | None
    ga4_source_kind: str | None
    ga4_availability: SourceAvailabilityState
    ads_impressions: int | None = None
    ads_clicks: int | None = None
    ads_cost: Decimal | None = None
    ads_conversions: Decimal | None = None
    ads_conversion_value: Decimal | None = None
    ads_ctr: float | None = None
    ads_cpc: float | None = None
    ads_roas: float | None = None
    ads_availability: SourceAvailabilityState = "not_configured"
    primary_image_url: str | None = None
    primary_thumbnail_url: str | None = None
    primary_image_alt: str | None = None
    primary_image_external_id: str | None = None
    ga4_items_added_to_cart: int | None = None


@dataclass(frozen=True, slots=True)
class UnifiedProductListPage:
    """Paginated unified product explorer response."""

    items: tuple[UnifiedProductListItem, ...]
    total: int
    page: int
    page_size: int
    total_pages: int
    source_code: str
    gsc_availability: SourceAvailabilityStatus
    ga4_availability: SourceAvailabilityStatus
    quality: AnalyticalQualityMetadata | None = None
    ads_availability: SourceAvailabilityStatus | None = None


@dataclass(frozen=True, slots=True)
class SourceProductCommercialMember:
    """Confirmed source-product member within a canonical product group."""

    source_product_id: int
    source_code: str
    source_name: str
    external_id: str
    sku: str | None
    title: str
    category_name: str | None
    status: str
    stock_status: str
    stock_quantity: int | None
    price_amount: Decimal | None
    regular_price_amount: Decimal | None
    sale_price_amount: Decimal | None
    currency: str
    language_code: str | None
    permalink: str | None
    is_active: bool
    last_seen_at: datetime
    source_modified_at: datetime | None
    primary_image_url: str | None = None
    primary_thumbnail_url: str | None = None
    primary_image_alt: str | None = None
    primary_image_external_id: str | None = None
    price_tax_basis: PriceTaxBasis = "unspecified"
    price_tax_basis_provenance: str | None = None
    price_tax_basis_verified_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class LocalizedProductUrl:
    """Verified localized URL identity for a source product."""

    source_product_id: int
    language_code: str
    normalized_path: str
    reference_url: str
    match_kind: GscMatchKind
    verification_method: str
    provenance: str
    is_active: bool


@dataclass(frozen=True, slots=True)
class UnifiedProductDetail:
    """Cross-system product identity and imported commercial attributes."""

    canonical_product_id: int
    canonical_title: str
    canonical_slug: str
    selected_source_code: str
    selected_member: SourceProductCommercialMember
    confirmed_members: tuple[SourceProductCommercialMember, ...]
    localized_urls: tuple[LocalizedProductUrl, ...]
    catalog_last_import_at: datetime | None
    catalog_freshness_note: str
    categories: tuple[str, ...] = ()
    category_options: tuple[CategoryOption, ...] = ()


@dataclass(frozen=True, slots=True)
class ProductGscDailyPoint:
    """Daily GSC metrics for a single product scope."""

    report_date: date
    clicks: int
    impressions: int
    ctr: float | None
    avg_position: float | None


@dataclass(frozen=True, slots=True)
class ProductGscLanguageRow:
    """Per-language GSC metrics distinguishing genuine translations from fallbacks."""

    language_code: str
    is_fallback_only: bool
    has_genuine_translation: bool
    has_display_fallback: bool
    clicks: int
    impressions: int
    ctr: float | None
    avg_position: float | None
    url_count: int


@dataclass(frozen=True, slots=True)
class ProductGscUrlRow:
    """Individual observed GSC URL attributed to the product."""

    raw_page_url: str
    normalized_path: str
    language_code: str | None
    match_kind: GscMatchKind
    rule: str
    provenance: str | None
    clicks: int
    impressions: int
    ctr: float | None
    avg_position: float | None


@dataclass(frozen=True, slots=True)
class ProductGscPerformance:
    """Multilingual GSC organic search performance for a product."""

    availability: SourceAvailabilityStatus
    clicks: int | None
    impressions: int | None
    ctr: float | None
    avg_position: float | None
    daily_trend: tuple[ProductGscDailyPoint, ...]
    language_breakdown: tuple[ProductGscLanguageRow, ...]
    observed_urls: tuple[ProductGscUrlRow, ...]


@dataclass(frozen=True, slots=True)
class ProductGa4DailyPoint:
    """Daily GA4 behavioral metrics for a single product scope."""

    report_date: date
    items_viewed: int
    items_added_to_cart: int
    items_purchased: int | None
    item_revenue: Decimal | None


@dataclass(frozen=True, slots=True)
class ProductGa4Performance:
    """Compatible GA4 item behavioral performance (explicitly marking synthetic data)."""

    availability: SourceAvailabilityStatus
    is_synthetic: bool
    currency_code: str | None
    items_viewed: int | None
    items_added_to_cart: int | None
    items_purchased: int | None
    item_revenue: Decimal | None
    daily_trend: tuple[ProductGa4DailyPoint, ...]


@dataclass(frozen=True, slots=True)
class ProductAdsDailyPoint:
    """Daily Google Ads Shopping product metrics for a single product scope."""

    report_date: date
    impressions: int
    clicks: int
    cost: Decimal | None
    conversions: Decimal
    conversion_value: Decimal | None


@dataclass(frozen=True, slots=True)
class ProductAdsFeedRow:
    """Per-feed Google Ads Shopping slice aggregated for a matched product SKU."""

    merchant_id: str
    product_language: str
    product_feed_label: str
    impressions: int
    clicks: int
    cost: Decimal | None
    conversions: Decimal
    conversion_value: Decimal | None
    ctr: float | None
    cpc: float | None
    roas: float | None


@dataclass(frozen=True, slots=True)
class ProductAdsPerformance:
    """Product-level Google Ads Shopping performance isolated from organic and GA4."""

    availability: SourceAvailabilityStatus
    currency_code: str | None
    time_zone: str | None
    impressions: int | None
    clicks: int | None
    cost: Decimal | None
    conversions: Decimal | None
    conversion_value: Decimal | None
    ctr: float | None
    cpc: float | None
    roas: float | None
    daily_trend: tuple[ProductAdsDailyPoint, ...]
    feed_breakdown: tuple[ProductAdsFeedRow, ...]
    matched_skus: tuple[str, ...]
    ambiguous_skus: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class UnifiedProductPerformance:
    """Combined GSC, compatible GA4, and Google Ads Shopping performance for a product scope."""

    canonical_product_id: int
    source_code: str
    source_product_id: int | None
    scope_kind: ProductScopeKind
    date_from: date
    date_to: date
    gsc: ProductGscPerformance
    ga4: ProductGa4Performance
    quality: AnalyticalQualityMetadata | None = None
    ads: ProductAdsPerformance | None = None


@dataclass(frozen=True, slots=True)
class ComparisonProductTarget:
    """User-selected product and explicit scope for cross-product or period comparisons."""

    canonical_product_id: int
    source_product_id: int | None = None


@dataclass(frozen=True, slots=True)
class ComparisonPeriodSliceMetrics:
    """Source-attributed metrics and trends for one product within a single period window."""

    date_from: date
    date_to: date
    metrics: dict[str, Decimal | float | int | str | None]
    gsc_availability: SourceAvailabilityStatus
    ga4_availability: SourceAvailabilityStatus
    gsc_daily_trend: tuple[ProductGscDailyPoint, ...]
    ga4_daily_trend: tuple[ProductGa4DailyPoint, ...]
    ambiguous_sku_withheld: bool
    ambiguous_note: str | None
    insufficient_evidence_reasons: tuple[str, ...]
    ads_availability: SourceAvailabilityStatus | None = None
    ads_daily_trend: tuple[ProductAdsDailyPoint, ...] = ()
    ads_ambiguous_sku_withheld: bool = False
    ads_ambiguous_note: str | None = None


@dataclass(frozen=True, slots=True)
class ComparedProductEntry:
    """One verified product row within a side-by-side product comparison."""

    canonical_product_id: int
    canonical_title: str
    canonical_slug: str
    confirmed_member_count: int
    source_product_id: int | None
    source_code: str
    source_name: str
    scope_kind: ProductScopeKind
    external_id: str
    sku: str | None
    category_name: str | None
    status: str
    stock_status: str
    stock_quantity: int | None
    price_amount: Decimal | None
    regular_price_amount: Decimal | None
    sale_price_amount: Decimal | None
    currency: str
    permalink: str | None
    source_modified_at: datetime | None
    last_seen_at: datetime
    localized_url_count: int
    genuine_translation_languages: tuple[str, ...]
    fallback_only_languages: tuple[str, ...]
    current: ComparisonPeriodSliceMetrics
    previous: ComparisonPeriodSliceMetrics | None = None
    period_deltas: tuple[ComparisonDelta, ...] = ()
    reference_deltas: tuple[ComparisonDelta, ...] = ()
    primary_image_url: str | None = None
    primary_thumbnail_url: str | None = None
    primary_image_alt: str | None = None
    primary_image_external_id: str | None = None


@dataclass(frozen=True, slots=True)
class ProductComparisonResult:
    """Response contract for user-directed 2-5 product comparisons."""

    source_code: str
    gsc_property_code: str | None
    ga4_property_code: str | None
    date_from: date
    date_to: date
    previous_date_from: date | None
    previous_date_to: date | None
    selected_metric_ids: tuple[str, ...]
    metric_definitions: tuple[MetricRegistryEntry, ...]
    window_coverage: WindowCoverageReport
    previous_window_coverage: WindowCoverageReport | None
    products: tuple[ComparedProductEntry, ...]
    quality: AnalyticalQualityMetadata
    previous_quality: AnalyticalQualityMetadata | None = None
    ads_account_code: str | None = None


@dataclass(frozen=True, slots=True)
class PeriodComparedProductEntry:
    """One product compared between a selected period and its equal-length prior period."""

    canonical_product_id: int
    canonical_title: str
    canonical_slug: str
    confirmed_member_count: int
    source_product_id: int | None
    source_code: str
    source_name: str
    scope_kind: ProductScopeKind
    external_id: str
    sku: str | None
    category_name: str | None
    status: str
    stock_status: str
    stock_quantity: int | None
    price_amount: Decimal | None
    currency: str
    permalink: str | None
    source_modified_at: datetime | None
    last_seen_at: datetime
    genuine_translation_languages: tuple[str, ...]
    fallback_only_languages: tuple[str, ...]
    current: ComparisonPeriodSliceMetrics
    previous: ComparisonPeriodSliceMetrics
    deltas: tuple[ComparisonDelta, ...]


@dataclass(frozen=True, slots=True)
class PeriodComparisonResult:
    """Response contract for current vs equal-length previous period comparisons."""

    source_code: str
    gsc_property_code: str | None
    ga4_property_code: str | None
    current_date_from: date
    current_date_to: date
    previous_date_from: date
    previous_date_to: date
    period_days: int
    selected_metric_ids: tuple[str, ...]
    metric_definitions: tuple[MetricRegistryEntry, ...]
    current_window_coverage: WindowCoverageReport
    previous_window_coverage: WindowCoverageReport
    products: tuple[PeriodComparedProductEntry, ...]
    current_quality: AnalyticalQualityMetadata
    previous_quality: AnalyticalQualityMetadata
    ads_account_code: str | None = None


CohortKind = Literal["same_category", "explicit_products", "filtered_catalog"]


@dataclass(frozen=True, slots=True)
class CohortFilterCriteria:
    """Optional commercial attribute filters for peer cohort construction."""

    category_name: str | None = None
    external_category_id: str | None = None
    status: str | None = None
    stock_status: str | None = None
    product_type: str | None = None
    min_price: Decimal | None = None
    max_price: Decimal | None = None
    is_active: bool | None = True
    search: str | None = None


@dataclass(frozen=True, slots=True)
class CohortSelectionSummary:
    """Explicit disclosure of cohort criteria and deduplicated canonical membership counts."""

    cohort_type: CohortKind
    selected_category: str | None
    target_available_categories: tuple[str, ...]
    applied_filters: CohortFilterCriteria
    exclude_target: bool
    target_excluded: bool
    eligible_before_exclusion_count: int
    eligible_cohort_size: int
    canonical_deduplicated_members_removed: int
    currency: str
    selected_external_category_id: str | None = None
    selected_category_slug: str | None = None
    selected_category_is_authoritative_id: bool | None = None
    target_available_category_options: tuple[CategoryOption, ...] = ()
    category_membership_rule: CategoryMembershipRule = "exact_assigned"
    category_membership_note: str | None = None


@dataclass(frozen=True, slots=True)
class CohortAggregateSummary:
    """Cohort-wide valid aggregates (ratios computed from sums; prices never summed)."""

    gsc_clicks: int | None
    gsc_impressions: int | None
    gsc_ctr: float | None
    gsc_avg_position: float | None
    gsc_observed_products: int
    ga4_items_viewed: int | None
    ga4_items_added_to_cart: int | None
    ga4_items_purchased: int | None
    ga4_item_revenue: Decimal | None
    ga4_currency_code: str | None
    ga4_observed_products: int
    ga4_ambiguous_withheld_products: int
    stock_status_counts: dict[str, int]
    ads_impressions: int | None = None
    ads_clicks: int | None = None
    ads_cost: Decimal | None = None
    ads_conversions: Decimal | None = None
    ads_conversion_value: Decimal | None = None
    ads_ctr: float | None = None
    ads_cpc: float | None = None
    ads_roas: float | None = None
    ads_currency_code: str | None = None
    ads_observed_products: int = 0
    ads_ambiguous_withheld_products: int = 0


@dataclass(frozen=True, slots=True)
class CohortComparisonResult:
    """Response contract for product-to-cohort benchmarks and distributions."""

    source_code: str
    gsc_property_code: str | None
    ga4_property_code: str | None
    date_from: date
    date_to: date
    selected_metric_ids: tuple[str, ...]
    metric_definitions: tuple[MetricRegistryEntry, ...]
    target: ComparedProductEntry
    cohort_selection: CohortSelectionSummary
    cohort_aggregates: CohortAggregateSummary
    distributions: tuple[MetricDistributionStats, ...]
    gsc_availability: SourceAvailabilityStatus
    ga4_availability: SourceAvailabilityStatus
    window_coverage: WindowCoverageReport
    quality: AnalyticalQualityMetadata
    insufficient_evidence_reasons: tuple[str, ...]
    percentile_convention_note: str
    ads_account_code: str | None = None
    ads_availability: SourceAvailabilityStatus | None = None


class IntelligenceQueryRepository(Protocol):
    """Read-only repository port for Unified Product Intelligence queries."""

    async def get_context(self, *, source_code: str | None = None) -> IntelligenceContext:
        """Return available sources, compatible GSC/GA4/Ads accounts, and categories."""
        ...

    async def list_products(
        self,
        *,
        source_code: str,
        gsc_property_code: str | None,
        ga4_property_code: str | None,
        date_from: date,
        date_to: date,
        q: str | None,
        category: str | None,
        external_category_id: str | None = None,
        status: str | None,
        stock_status: str | None,
        sort_by: str,
        sort_dir: str,
        page: int,
        page_size: int,
        ads_account_code: str | None = None,
        assortment_scope: AssortmentScope = "all_catalogue",
        metric_filters: tuple[ExplorerMetricFilter, ...] = (),
    ) -> UnifiedProductListPage:
        """Return paginated unified product explorer rows."""
        ...

    async def get_product_detail(
        self,
        *,
        canonical_product_id: int,
        source_code: str,
    ) -> UnifiedProductDetail:
        """Return verified canonical/source product identity, attributes, and localized URLs."""
        ...

    async def get_product_performance(
        self,
        *,
        canonical_product_id: int,
        source_code: str,
        source_product_id: int | None,
        gsc_property_code: str | None,
        ga4_property_code: str | None,
        date_from: date,
        date_to: date,
        ads_account_code: str | None = None,
    ) -> UnifiedProductPerformance:
        """Return GSC, compatible GA4, and Ads performance for the selected product scope."""
        ...

    async def compare_products(
        self,
        *,
        source_code: str,
        targets: tuple[ComparisonProductTarget, ...],
        gsc_property_code: str | None,
        ga4_property_code: str | None,
        date_from: date,
        date_to: date,
        metric_ids: tuple[str, ...],
        include_previous_period: bool,
        ads_account_code: str | None = None,
    ) -> ProductComparisonResult:
        """Return neutral side-by-side comparison metrics and trends for 2-5 products."""
        ...

    async def compare_periods(
        self,
        *,
        source_code: str,
        targets: tuple[ComparisonProductTarget, ...],
        gsc_property_code: str | None,
        ga4_property_code: str | None,
        date_from: date,
        date_to: date,
        metric_ids: tuple[str, ...],
        ads_account_code: str | None = None,
    ) -> PeriodComparisonResult:
        """Return current vs equal-length previous period comparison for 1-5 products."""
        ...

    async def compare_cohort(
        self,
        *,
        source_code: str,
        target: ComparisonProductTarget,
        cohort_type: CohortKind,
        cohort_targets: tuple[ComparisonProductTarget, ...],
        filters: CohortFilterCriteria,
        exclude_target: bool,
        gsc_property_code: str | None,
        ga4_property_code: str | None,
        date_from: date,
        date_to: date,
        metric_ids: tuple[str, ...],
        ads_account_code: str | None = None,
    ) -> CohortComparisonResult:
        """Return target vs deduplicated cohort aggregate benchmarks and metric distributions."""
        ...
