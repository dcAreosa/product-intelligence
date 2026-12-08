"""Read-only HTTP API endpoints for Unified Product Intelligence."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field

from product_intelligence.api.dependencies import UnifiedIntelligenceServiceDep
from product_intelligence.application.intelligence_service import (
    IntelligenceSortField,
    SortDirection,
)
from product_intelligence.domain.categories import (
    CategoryHierarchyStatus,
    PriceTaxBasis,
)
from product_intelligence.domain.comparison import (
    MetricAggregationKind,
    MetricSourceSystem,
    WindowCoverageReport,
)
from product_intelligence.domain.explorer_filters import AssortmentScope
from product_intelligence.domain.gsc import GscMatchKind, GscNotFoundError, GscValidationError
from product_intelligence.domain.intelligence import (
    CategoryMembershipRule,
    CategoryOption,
    CohortFilterCriteria,
    CohortKind,
    ComparedProductEntry,
    ComparisonPeriodSliceMetrics,
    ComparisonProductTarget,
    IntelligencePropertyOption,
    ProductScopeKind,
    SourceAvailabilityState,
    SourceAvailabilityStatus,
)
from product_intelligence.domain.quality import AnalyticalQualityMetadata

router = APIRouter(prefix="/intelligence", tags=["intelligence"])


class SourceAvailabilityResponse(BaseModel):
    """Explicit availability, provenance, and freshness state."""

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


def _to_availability_response(avail: SourceAvailabilityStatus) -> SourceAvailabilityResponse:
    return SourceAvailabilityResponse(
        state=avail.state,
        source_kind=avail.source_kind,
        property_code=avail.property_code,
        last_import_at=avail.last_import_at,
        last_import_status=avail.last_import_status,
        latest_data_date=avail.latest_data_date,
        note=avail.note,
        external_property_id=avail.external_property_id,
        lifecycle_status=avail.lifecycle_status,
        is_preferred=avail.is_preferred,
    )


class IntelligenceSourceOptionResponse(BaseModel):
    """Selectable catalog source system."""

    code: str
    name: str
    source_type: str
    product_count: int
    last_import_at: datetime | None
    price_tax_basis: PriceTaxBasis = "unspecified"
    price_tax_basis_provenance: str | None = None
    price_tax_basis_verified_at: datetime | None = None


class CoverageDateIntervalResponse(BaseModel):
    """Inclusive YYYY-MM-DD interval of succeeded analytical ingestion coverage."""

    start: date
    end: date


def _empty_coverage_intervals() -> list[CoverageDateIntervalResponse]:
    return []


class IntelligencePropertyOptionResponse(BaseModel):
    """Selectable GSC, GA4, or Google Ads property/account with processed coverage metadata."""

    property_code: str
    display_name: str
    source_kind: str
    eligible_source_codes: list[str]
    currency_code: str | None = None
    site_url: str | None = None
    ga4_property_id: str | None = None
    lifecycle_status: str | None = None
    is_preferred: bool = False
    reporting_timezone: str | None = None
    coverage_start_date: date | None = None
    coverage_end_date: date | None = None
    coverage_intervals: list[CoverageDateIntervalResponse] = Field(
        default_factory=_empty_coverage_intervals
    )
    max_observed_fact_date: date | None = None
    last_succeeded_import_at: datetime | None = None


class CategoryOptionResponse(BaseModel):
    """Normalized source-scoped category option with authoritative external ID."""

    external_category_id: str
    name: str
    slug: str | None = None
    product_count: int | None = None
    is_authoritative_id: bool = True
    parent_external_category_id: str | None = None
    hierarchy_path: str | None = None
    hierarchy_status: CategoryHierarchyStatus = "unknown"
    depth: int | None = None


def _to_category_option_response(opt: CategoryOption) -> CategoryOptionResponse:
    return CategoryOptionResponse(
        external_category_id=opt.external_category_id,
        name=opt.name,
        slug=opt.slug,
        product_count=opt.product_count,
        is_authoritative_id=opt.is_authoritative_id,
        parent_external_category_id=opt.parent_external_category_id,
        hierarchy_path=opt.hierarchy_path,
        hierarchy_status=opt.hierarchy_status,
        depth=opt.depth,
    )


class IntelligenceContextResponse(BaseModel):
    """Available sources, compatible analytics properties, and categories."""

    sources: list[IntelligenceSourceOptionResponse]
    gsc_properties: list[IntelligencePropertyOptionResponse]
    ga4_properties: list[IntelligencePropertyOptionResponse]
    categories: list[str]
    category_options: list[CategoryOptionResponse] = []
    ads_accounts: list[IntelligencePropertyOptionResponse] = []


class UnifiedProductListItemResponse(BaseModel):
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
    ga4_items_added_to_cart: int | None = None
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


class SourceFreshnessResponse(BaseModel):
    """Freshness and historical-vs-current context across source systems."""

    catalog_last_import_at: datetime | None
    catalog_latest_source_modified_at: datetime | None
    catalog_last_run_mode: str | None
    localization_snapshot_id: str | None
    localization_snapshot_mode: str | None
    localization_last_sync_at: datetime | None
    gsc_last_import_at: datetime | None
    gsc_latest_data_date: date | None
    ga4_last_import_at: datetime | None
    ga4_latest_data_date: date | None
    is_historical_commercial_context: bool
    freshness_note: str
    ads_last_import_at: datetime | None = None
    ads_latest_data_date: date | None = None


class ImportCompletenessResponse(BaseModel):
    """Completeness and truncation flags across source imports."""

    catalog_complete_scan: bool | None
    localization_primary_validated: int | None
    gsc_pagination_complete: bool | None
    gsc_data_state: str | None
    ga4_data_loss_from_other_row: bool
    ga4_subject_to_thresholding: bool
    ga4_has_sampling: bool
    ga4_truncation_reasons: list[str]
    ads_import_status: str | None = None
    ads_campaign_vs_product_cost_note: str | None = None


class IdentityCoverageResponse(BaseModel):
    """Explicit attribution coverage and ambiguity counts for GSC, GA4, and Google Ads."""

    gsc_matched_click_share: float | None
    gsc_matched_impression_share: float | None
    gsc_ambiguous_url_count: int
    gsc_unmatched_product_url_count: int
    gsc_fallback_only_language_count: int
    ga4_view_coverage: float | None
    ga4_cart_coverage: float | None
    ga4_purchase_coverage: float | None
    ga4_revenue_coverage: float | None
    ga4_ambiguous_item_count: int
    ga4_unmatched_item_count: int
    ads_matched_click_share: float | None = None
    ads_matched_cost_share: float | None = None
    ads_matched_conv_value_share: float | None = None
    ads_distinct_item_count: int = 0
    ads_matched_item_count: int = 0
    ads_ambiguous_item_count: int = 0
    ads_unmatched_item_count: int = 0
    ads_blank_row_count: int = 0


class AnalyticalQualityResponse(BaseModel):
    """Multi-dimensional analytical quality contract (no universal confidence score)."""

    freshness: SourceFreshnessResponse
    completeness: ImportCompletenessResponse
    identity_coverage: IdentityCoverageResponse
    ambiguous_identities_present: bool
    ambiguous_identity_notes: list[str]
    ga4_purchase_tracking_observed: bool | None
    ga4_property_id: str | None
    ga4_lifecycle_status: str | None
    currency_compatible: bool
    catalog_currency: str
    ga4_currency: str | None
    grain_limitations: list[str]
    insufficient_evidence_reasons: list[str]
    warnings: list[str]
    ads_account_code: str | None = None
    ads_customer_id: str | None = None
    ads_currency: str | None = None
    ads_currency_compatible: bool = True
    ads_time_zone: str | None = None


def _to_quality_response(q: AnalyticalQualityMetadata | None) -> AnalyticalQualityResponse | None:
    if q is None:
        return None
    return AnalyticalQualityResponse(
        freshness=SourceFreshnessResponse(
            catalog_last_import_at=q.freshness.catalog_last_import_at,
            catalog_latest_source_modified_at=q.freshness.catalog_latest_source_modified_at,
            catalog_last_run_mode=q.freshness.catalog_last_run_mode,
            localization_snapshot_id=q.freshness.localization_snapshot_id,
            localization_snapshot_mode=q.freshness.localization_snapshot_mode,
            localization_last_sync_at=q.freshness.localization_last_sync_at,
            gsc_last_import_at=q.freshness.gsc_last_import_at,
            gsc_latest_data_date=q.freshness.gsc_latest_data_date,
            ga4_last_import_at=q.freshness.ga4_last_import_at,
            ga4_latest_data_date=q.freshness.ga4_latest_data_date,
            is_historical_commercial_context=q.freshness.is_historical_commercial_context,
            freshness_note=q.freshness.freshness_note,
            ads_last_import_at=q.freshness.ads_last_import_at,
            ads_latest_data_date=q.freshness.ads_latest_data_date,
        ),
        completeness=ImportCompletenessResponse(
            catalog_complete_scan=q.completeness.catalog_complete_scan,
            localization_primary_validated=q.completeness.localization_primary_validated,
            gsc_pagination_complete=q.completeness.gsc_pagination_complete,
            gsc_data_state=q.completeness.gsc_data_state,
            ga4_data_loss_from_other_row=q.completeness.ga4_data_loss_from_other_row,
            ga4_subject_to_thresholding=q.completeness.ga4_subject_to_thresholding,
            ga4_has_sampling=q.completeness.ga4_has_sampling,
            ga4_truncation_reasons=list(q.completeness.ga4_truncation_reasons),
            ads_import_status=q.completeness.ads_import_status,
            ads_campaign_vs_product_cost_note=q.completeness.ads_campaign_vs_product_cost_note,
        ),
        identity_coverage=IdentityCoverageResponse(
            gsc_matched_click_share=q.identity_coverage.gsc_matched_click_share,
            gsc_matched_impression_share=q.identity_coverage.gsc_matched_impression_share,
            gsc_ambiguous_url_count=q.identity_coverage.gsc_ambiguous_url_count,
            gsc_unmatched_product_url_count=q.identity_coverage.gsc_unmatched_product_url_count,
            gsc_fallback_only_language_count=q.identity_coverage.gsc_fallback_only_language_count,
            ga4_view_coverage=q.identity_coverage.ga4_view_coverage,
            ga4_cart_coverage=q.identity_coverage.ga4_cart_coverage,
            ga4_purchase_coverage=q.identity_coverage.ga4_purchase_coverage,
            ga4_revenue_coverage=q.identity_coverage.ga4_revenue_coverage,
            ga4_ambiguous_item_count=q.identity_coverage.ga4_ambiguous_item_count,
            ga4_unmatched_item_count=q.identity_coverage.ga4_unmatched_item_count,
            ads_matched_click_share=q.identity_coverage.ads_matched_click_share,
            ads_matched_cost_share=q.identity_coverage.ads_matched_cost_share,
            ads_matched_conv_value_share=q.identity_coverage.ads_matched_conv_value_share,
            ads_distinct_item_count=q.identity_coverage.ads_distinct_item_count,
            ads_matched_item_count=q.identity_coverage.ads_matched_item_count,
            ads_ambiguous_item_count=q.identity_coverage.ads_ambiguous_item_count,
            ads_unmatched_item_count=q.identity_coverage.ads_unmatched_item_count,
            ads_blank_row_count=q.identity_coverage.ads_blank_row_count,
        ),
        ambiguous_identities_present=q.ambiguous_identities_present,
        ambiguous_identity_notes=list(q.ambiguous_identity_notes),
        ga4_purchase_tracking_observed=q.ga4_purchase_tracking_observed,
        ga4_property_id=q.ga4_property_id,
        ga4_lifecycle_status=q.ga4_lifecycle_status,
        currency_compatible=q.currency_compatible,
        catalog_currency=q.catalog_currency,
        ga4_currency=q.ga4_currency,
        grain_limitations=list(q.grain_limitations),
        insufficient_evidence_reasons=list(q.insufficient_evidence_reasons),
        warnings=list(q.warnings),
        ads_account_code=q.ads_account_code,
        ads_customer_id=q.ads_customer_id,
        ads_currency=q.ads_currency,
        ads_currency_compatible=q.ads_currency_compatible,
        ads_time_zone=q.ads_time_zone,
    )


class UnifiedProductListPageResponse(BaseModel):
    """Paginated unified product explorer response."""

    items: list[UnifiedProductListItemResponse]
    total: int
    page: int
    page_size: int
    total_pages: int
    source_code: str
    gsc_availability: SourceAvailabilityResponse
    ga4_availability: SourceAvailabilityResponse
    quality: AnalyticalQualityResponse | None = None
    ads_availability: SourceAvailabilityResponse | None = None


class SourceProductMemberResponse(BaseModel):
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


class LocalizedProductUrlResponse(BaseModel):
    """Verified localized URL identity for a source product."""

    source_product_id: int
    language_code: str
    normalized_path: str
    reference_url: str
    match_kind: GscMatchKind
    verification_method: str
    provenance: str
    is_active: bool


class UnifiedProductDetailResponse(BaseModel):
    """Cross-system product identity and imported commercial attributes."""

    canonical_product_id: int
    canonical_title: str
    canonical_slug: str
    selected_source_code: str
    selected_member: SourceProductMemberResponse
    confirmed_members: list[SourceProductMemberResponse]
    localized_urls: list[LocalizedProductUrlResponse]
    catalog_last_import_at: datetime | None
    catalog_freshness_note: str
    categories: list[str] = []
    category_options: list[CategoryOptionResponse] = []


class ProductGscDailyPointResponse(BaseModel):
    """Daily GSC metrics for a product."""

    report_date: date
    clicks: int
    impressions: int
    ctr: float | None
    avg_position: float | None


class ProductGscLanguageRowResponse(BaseModel):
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


class ProductGscUrlRowResponse(BaseModel):
    """Observed GSC URL attributed to the product."""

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


class ProductGscPerformanceResponse(BaseModel):
    """Multilingual GSC organic search performance for a product."""

    availability: SourceAvailabilityResponse
    clicks: int | None
    impressions: int | None
    ctr: float | None
    avg_position: float | None
    daily_trend: list[ProductGscDailyPointResponse]
    language_breakdown: list[ProductGscLanguageRowResponse]
    observed_urls: list[ProductGscUrlRowResponse]


class ProductGa4DailyPointResponse(BaseModel):
    """Daily GA4 behavioral metrics for a product."""

    report_date: date
    items_viewed: int
    items_added_to_cart: int
    items_purchased: int | None
    item_revenue: Decimal | None


class ProductGa4PerformanceResponse(BaseModel):
    """Compatible GA4 item behavioral performance."""

    availability: SourceAvailabilityResponse
    is_synthetic: bool
    currency_code: str | None
    items_viewed: int | None
    items_added_to_cart: int | None
    items_purchased: int | None
    item_revenue: Decimal | None
    daily_trend: list[ProductGa4DailyPointResponse]


class ProductAdsDailyPointResponse(BaseModel):
    """Daily Google Ads Shopping metrics for a product."""

    report_date: date
    impressions: int
    clicks: int
    cost: Decimal | None
    conversions: Decimal
    conversion_value: Decimal | None


class ProductAdsFeedRowResponse(BaseModel):
    """Per-feed Google Ads Shopping slice aggregated for a matched SKU."""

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


class ProductAdsPerformanceResponse(BaseModel):
    """Product-level Google Ads Shopping performance isolated from organic and GA4."""

    availability: SourceAvailabilityResponse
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
    daily_trend: list[ProductAdsDailyPointResponse]
    feed_breakdown: list[ProductAdsFeedRowResponse]
    matched_skus: list[str]
    ambiguous_skus: list[str] = []


class UnifiedProductPerformanceResponse(BaseModel):
    """Combined GSC, compatible GA4, and Google Ads Shopping performance for a product scope."""

    canonical_product_id: int
    source_code: str
    source_product_id: int | None
    scope_kind: ProductScopeKind
    date_from: date
    date_to: date
    gsc: ProductGscPerformanceResponse
    ga4: ProductGa4PerformanceResponse
    quality: AnalyticalQualityResponse | None = None
    ads: ProductAdsPerformanceResponse | None = None


def _to_property_option_response(
    p: IntelligencePropertyOption,
) -> IntelligencePropertyOptionResponse:
    return IntelligencePropertyOptionResponse(
        property_code=p.property_code,
        display_name=p.display_name,
        source_kind=p.source_kind,
        eligible_source_codes=list(p.eligible_source_codes),
        currency_code=p.currency_code,
        site_url=p.site_url,
        ga4_property_id=p.ga4_property_id,
        lifecycle_status=p.lifecycle_status,
        is_preferred=p.is_preferred,
        reporting_timezone=p.reporting_timezone,
        coverage_start_date=p.coverage_start_date,
        coverage_end_date=p.coverage_end_date,
        coverage_intervals=[
            CoverageDateIntervalResponse(start=iv.start, end=iv.end) for iv in p.coverage_intervals
        ],
        max_observed_fact_date=p.max_observed_fact_date,
        last_succeeded_import_at=p.last_succeeded_import_at,
    )


@router.get("/context", response_model=IntelligenceContextResponse)
async def get_intelligence_context(
    service: UnifiedIntelligenceServiceDep,
    source_code: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
) -> IntelligenceContextResponse:
    """Return available sources, compatible analytics properties, and categories."""
    ctx = await service.get_context(source_code=source_code)
    return IntelligenceContextResponse(
        sources=[
            IntelligenceSourceOptionResponse(
                code=s.code,
                name=s.name,
                source_type=s.source_type,
                product_count=s.product_count,
                last_import_at=s.last_import_at,
                price_tax_basis=s.price_tax_basis,
                price_tax_basis_provenance=s.price_tax_basis_provenance,
                price_tax_basis_verified_at=s.price_tax_basis_verified_at,
            )
            for s in ctx.sources
        ],
        gsc_properties=[_to_property_option_response(p) for p in ctx.gsc_properties],
        ga4_properties=[_to_property_option_response(p) for p in ctx.ga4_properties],
        categories=list(ctx.categories),
        category_options=[_to_category_option_response(c) for c in ctx.category_options],
        ads_accounts=[_to_property_option_response(p) for p in ctx.ads_accounts],
    )


@router.get("/products", response_model=UnifiedProductListPageResponse)
async def list_unified_products(
    service: UnifiedIntelligenceServiceDep,
    source_code: Annotated[str, Query(min_length=1, max_length=64)],
    date_from: Annotated[date, Query()],
    date_to: Annotated[date, Query()],
    gsc_property_code: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    ga4_property_code: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    ads_account_code: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    q: Annotated[str | None, Query(max_length=128)] = None,
    category: Annotated[str | None, Query(max_length=128)] = None,
    external_category_id: Annotated[str | None, Query(max_length=128)] = None,
    product_status: Annotated[str | None, Query(alias="status", max_length=32)] = None,
    stock_status: Annotated[str | None, Query(max_length=32)] = None,
    assortment_scope: Annotated[AssortmentScope, Query()] = "all_catalogue",
    metric_filter: Annotated[
        list[str] | None,
        Query(
            description=(
                "Repeatable typed metric filter conditions combined with AND: "
                "'<metric_id>:<gte|lte>:<number>' or '<metric_id>:<has_value|no_value>'."
            )
        ),
    ] = None,
    sort_by: Annotated[IntelligenceSortField, Query()] = "gsc_clicks",
    sort_dir: Annotated[SortDirection, Query()] = "desc",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> UnifiedProductListPageResponse:
    """List unified products for an explicit source store and date range."""
    try:
        res = await service.list_products(
            source_code=source_code,
            gsc_property_code=gsc_property_code,
            ga4_property_code=ga4_property_code,
            ads_account_code=ads_account_code,
            date_from=date_from,
            date_to=date_to,
            q=q,
            category=category,
            external_category_id=external_category_id,
            status=product_status,
            stock_status=stock_status,
            assortment_scope=assortment_scope,
            metric_filters=metric_filter,
            sort_by=sort_by,
            sort_dir=sort_dir,
            page=page,
            page_size=page_size,
        )
    except GscNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except GscValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc

    return UnifiedProductListPageResponse(
        items=[
            UnifiedProductListItemResponse(
                canonical_product_id=i.canonical_product_id,
                canonical_title=i.canonical_title,
                canonical_slug=i.canonical_slug,
                confirmed_member_count=i.confirmed_member_count,
                source_product_id=i.source_product_id,
                source_code=i.source_code,
                source_name=i.source_name,
                external_id=i.external_id,
                sku=i.sku,
                category_name=i.category_name,
                status=i.status,
                stock_status=i.stock_status,
                stock_quantity=i.stock_quantity,
                price_amount=i.price_amount,
                currency=i.currency,
                permalink=i.permalink,
                last_seen_at=i.last_seen_at,
                source_modified_at=i.source_modified_at,
                gsc_clicks=i.gsc_clicks,
                gsc_impressions=i.gsc_impressions,
                gsc_ctr=i.gsc_ctr,
                gsc_avg_position=i.gsc_avg_position,
                gsc_availability=i.gsc_availability,
                ga4_items_viewed=i.ga4_items_viewed,
                ga4_items_added_to_cart=i.ga4_items_added_to_cart,
                ga4_items_purchased=i.ga4_items_purchased,
                ga4_item_revenue=i.ga4_item_revenue,
                ga4_source_kind=i.ga4_source_kind,
                ga4_availability=i.ga4_availability,
                ads_impressions=i.ads_impressions,
                ads_clicks=i.ads_clicks,
                ads_cost=i.ads_cost,
                ads_conversions=i.ads_conversions,
                ads_conversion_value=i.ads_conversion_value,
                ads_ctr=i.ads_ctr,
                ads_cpc=i.ads_cpc,
                ads_roas=i.ads_roas,
                ads_availability=i.ads_availability,
                primary_image_url=i.primary_image_url,
                primary_thumbnail_url=i.primary_thumbnail_url,
                primary_image_alt=i.primary_image_alt,
                primary_image_external_id=i.primary_image_external_id,
            )
            for i in res.items
        ],
        total=res.total,
        page=res.page,
        page_size=res.page_size,
        total_pages=res.total_pages,
        source_code=res.source_code,
        gsc_availability=_to_availability_response(res.gsc_availability),
        ga4_availability=_to_availability_response(res.ga4_availability),
        quality=_to_quality_response(res.quality),
        ads_availability=(
            _to_availability_response(res.ads_availability)
            if res.ads_availability is not None
            else None
        ),
    )


@router.get("/products/{canonical_product_id}", response_model=UnifiedProductDetailResponse)
async def get_unified_product_detail(
    service: UnifiedIntelligenceServiceDep,
    canonical_product_id: int,
    source_code: Annotated[str, Query(min_length=1, max_length=64)],
) -> UnifiedProductDetailResponse:
    """Return verified canonical/source identity, commercial attributes, and localized URLs."""
    try:
        detail = await service.get_product_detail(
            canonical_product_id=canonical_product_id,
            source_code=source_code,
        )
    except GscNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    def _member(m: object) -> SourceProductMemberResponse:
        from product_intelligence.domain.intelligence import SourceProductCommercialMember

        assert isinstance(m, SourceProductCommercialMember)
        return SourceProductMemberResponse(
            source_product_id=m.source_product_id,
            source_code=m.source_code,
            source_name=m.source_name,
            external_id=m.external_id,
            sku=m.sku,
            title=m.title,
            category_name=m.category_name,
            status=m.status,
            stock_status=m.stock_status,
            stock_quantity=m.stock_quantity,
            price_amount=m.price_amount,
            regular_price_amount=m.regular_price_amount,
            sale_price_amount=m.sale_price_amount,
            currency=m.currency,
            language_code=m.language_code,
            permalink=m.permalink,
            is_active=m.is_active,
            last_seen_at=m.last_seen_at,
            source_modified_at=m.source_modified_at,
            primary_image_url=m.primary_image_url,
            primary_thumbnail_url=m.primary_thumbnail_url,
            primary_image_alt=m.primary_image_alt,
            primary_image_external_id=m.primary_image_external_id,
            price_tax_basis=m.price_tax_basis,
            price_tax_basis_provenance=m.price_tax_basis_provenance,
            price_tax_basis_verified_at=m.price_tax_basis_verified_at,
        )

    return UnifiedProductDetailResponse(
        canonical_product_id=detail.canonical_product_id,
        canonical_title=detail.canonical_title,
        canonical_slug=detail.canonical_slug,
        selected_source_code=detail.selected_source_code,
        selected_member=_member(detail.selected_member),
        confirmed_members=[_member(m) for m in detail.confirmed_members],
        localized_urls=[
            LocalizedProductUrlResponse(
                source_product_id=u.source_product_id,
                language_code=u.language_code,
                normalized_path=u.normalized_path,
                reference_url=u.reference_url,
                match_kind=u.match_kind,
                verification_method=u.verification_method,
                provenance=u.provenance,
                is_active=u.is_active,
            )
            for u in detail.localized_urls
        ],
        catalog_last_import_at=detail.catalog_last_import_at,
        catalog_freshness_note=detail.catalog_freshness_note,
        categories=list(detail.categories),
        category_options=[_to_category_option_response(c) for c in detail.category_options],
    )


@router.get(
    "/products/{canonical_product_id}/performance",
    response_model=UnifiedProductPerformanceResponse,
)
async def get_unified_product_performance(
    service: UnifiedIntelligenceServiceDep,
    canonical_product_id: int,
    source_code: Annotated[str, Query(min_length=1, max_length=64)],
    date_from: Annotated[date, Query()],
    date_to: Annotated[date, Query()],
    source_product_id: Annotated[int | None, Query(ge=1)] = None,
    gsc_property_code: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    ga4_property_code: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    ads_account_code: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
) -> UnifiedProductPerformanceResponse:
    """Return GSC, compatible GA4, and Ads Shopping performance for the selected product scope."""
    try:
        perf = await service.get_product_performance(
            canonical_product_id=canonical_product_id,
            source_code=source_code,
            source_product_id=source_product_id,
            gsc_property_code=gsc_property_code,
            ga4_property_code=ga4_property_code,
            ads_account_code=ads_account_code,
            date_from=date_from,
            date_to=date_to,
        )
    except GscNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except GscValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc

    return UnifiedProductPerformanceResponse(
        canonical_product_id=perf.canonical_product_id,
        source_code=perf.source_code,
        source_product_id=perf.source_product_id,
        scope_kind=perf.scope_kind,
        date_from=perf.date_from,
        date_to=perf.date_to,
        gsc=ProductGscPerformanceResponse(
            availability=_to_availability_response(perf.gsc.availability),
            clicks=perf.gsc.clicks,
            impressions=perf.gsc.impressions,
            ctr=perf.gsc.ctr,
            avg_position=perf.gsc.avg_position,
            daily_trend=[
                ProductGscDailyPointResponse(
                    report_date=d.report_date,
                    clicks=d.clicks,
                    impressions=d.impressions,
                    ctr=d.ctr,
                    avg_position=d.avg_position,
                )
                for d in perf.gsc.daily_trend
            ],
            language_breakdown=[
                ProductGscLanguageRowResponse(
                    language_code=lang.language_code,
                    is_fallback_only=lang.is_fallback_only,
                    has_genuine_translation=lang.has_genuine_translation,
                    has_display_fallback=lang.has_display_fallback,
                    clicks=lang.clicks,
                    impressions=lang.impressions,
                    ctr=lang.ctr,
                    avg_position=lang.avg_position,
                    url_count=lang.url_count,
                )
                for lang in perf.gsc.language_breakdown
            ],
            observed_urls=[
                ProductGscUrlRowResponse(
                    raw_page_url=u.raw_page_url,
                    normalized_path=u.normalized_path,
                    language_code=u.language_code,
                    match_kind=u.match_kind,
                    rule=u.rule,
                    provenance=u.provenance,
                    clicks=u.clicks,
                    impressions=u.impressions,
                    ctr=u.ctr,
                    avg_position=u.avg_position,
                )
                for u in perf.gsc.observed_urls
            ],
        ),
        ga4=ProductGa4PerformanceResponse(
            availability=_to_availability_response(perf.ga4.availability),
            is_synthetic=perf.ga4.is_synthetic,
            currency_code=perf.ga4.currency_code,
            items_viewed=perf.ga4.items_viewed,
            items_added_to_cart=perf.ga4.items_added_to_cart,
            items_purchased=perf.ga4.items_purchased,
            item_revenue=perf.ga4.item_revenue,
            daily_trend=[
                ProductGa4DailyPointResponse(
                    report_date=d.report_date,
                    items_viewed=d.items_viewed,
                    items_added_to_cart=d.items_added_to_cart,
                    items_purchased=d.items_purchased,
                    item_revenue=d.item_revenue,
                )
                for d in perf.ga4.daily_trend
            ],
        ),
        quality=_to_quality_response(perf.quality),
        ads=(
            ProductAdsPerformanceResponse(
                availability=_to_availability_response(perf.ads.availability),
                currency_code=perf.ads.currency_code,
                time_zone=perf.ads.time_zone,
                impressions=perf.ads.impressions,
                clicks=perf.ads.clicks,
                cost=perf.ads.cost,
                conversions=perf.ads.conversions,
                conversion_value=perf.ads.conversion_value,
                ctr=perf.ads.ctr,
                cpc=perf.ads.cpc,
                roas=perf.ads.roas,
                daily_trend=[
                    ProductAdsDailyPointResponse(
                        report_date=d.report_date,
                        impressions=d.impressions,
                        clicks=d.clicks,
                        cost=d.cost,
                        conversions=d.conversions,
                        conversion_value=d.conversion_value,
                    )
                    for d in perf.ads.daily_trend
                ],
                feed_breakdown=[
                    ProductAdsFeedRowResponse(
                        merchant_id=f.merchant_id,
                        product_language=f.product_language,
                        product_feed_label=f.product_feed_label,
                        impressions=f.impressions,
                        clicks=f.clicks,
                        cost=f.cost,
                        conversions=f.conversions,
                        conversion_value=f.conversion_value,
                        ctr=f.ctr,
                        cpc=f.cpc,
                        roas=f.roas,
                    )
                    for f in perf.ads.feed_breakdown
                ],
                matched_skus=list(perf.ads.matched_skus),
                ambiguous_skus=list(perf.ads.ambiguous_skus),
            )
            if perf.ads is not None
            else None
        ),
    )


class ComparisonProductTargetRequest(BaseModel):
    """Target product and optional source-product scope within the selected store."""

    canonical_product_id: int = Field(ge=1)
    source_product_id: int | None = Field(default=None, ge=1)


class ProductComparisonRequest(BaseModel):
    """Read-only request body for comparing 2-5 verified products."""

    source_code: str = Field(min_length=1, max_length=64)
    targets: list[ComparisonProductTargetRequest] = Field(min_length=2, max_length=5)
    date_from: date
    date_to: date
    gsc_property_code: str | None = Field(default=None, min_length=1, max_length=64)
    ga4_property_code: str | None = Field(default=None, min_length=1, max_length=64)
    ads_account_code: str | None = Field(default=None, min_length=1, max_length=64)
    metric_ids: list[str] | None = None
    include_previous_period: bool = False


class PeriodComparisonRequest(BaseModel):
    """Read-only request body for comparing current vs equal-length previous period."""

    source_code: str = Field(min_length=1, max_length=64)
    targets: list[ComparisonProductTargetRequest] = Field(min_length=1, max_length=5)
    date_from: date
    date_to: date
    gsc_property_code: str | None = Field(default=None, min_length=1, max_length=64)
    ga4_property_code: str | None = Field(default=None, min_length=1, max_length=64)
    ads_account_code: str | None = Field(default=None, min_length=1, max_length=64)
    metric_ids: list[str] | None = None


class MetricRegistryEntryResponse(BaseModel):
    """Formal semantics for a metric from METRIC_REGISTRY."""

    metric_id: str
    source_system: MetricSourceSystem
    display_name: str
    unit: str
    aggregation_kind: MetricAggregationKind
    zero_vs_missing_rule: str
    notes: str


class ComparisonDeltaResponse(BaseModel):
    """Absolute, relative, and percentage-point metric change without forced comparability."""

    metric_id: str
    baseline_value: Decimal | float | int | str | None
    target_value: Decimal | float | int | str | None
    absolute_change: Decimal | float | None
    relative_change: float | None
    percentage_point_change: float | None = None
    comparable: bool
    non_comparable_reason: str | None = None


class SourceCoverageWindowResponse(BaseModel):
    """Actual imported reporting coverage vs requested window for one source property."""

    source_system: str
    property_code: str | None
    time_zone: str
    requested_from: date
    requested_to: date
    requested_days: int
    imported_min_date: date | None
    imported_max_date: date | None
    covered_from: date | None
    covered_to: date | None
    covered_days: int
    uncovered_days: int
    warning: str | None = None


class WindowCoverageReportResponse(BaseModel):
    """Combined reporting-window overlap and timezone disclosure across analytical sources."""

    requested_from: date
    requested_to: date
    requested_days: int
    gsc: SourceCoverageWindowResponse
    ga4: SourceCoverageWindowResponse
    overlap_from: date | None
    overlap_to: date | None
    overlap_days: int
    timezone_notes: list[str]
    warnings: list[str]
    ads: SourceCoverageWindowResponse | None = None


class ComparisonPeriodSliceResponse(BaseModel):
    """Source-attributed metrics and daily trends for one product within one period."""

    date_from: date
    date_to: date
    metrics: dict[str, Decimal | float | int | str | None]
    gsc_availability: SourceAvailabilityResponse
    ga4_availability: SourceAvailabilityResponse
    gsc_daily_trend: list[ProductGscDailyPointResponse]
    ga4_daily_trend: list[ProductGa4DailyPointResponse]
    ambiguous_sku_withheld: bool
    ambiguous_note: str | None
    insufficient_evidence_reasons: list[str]
    ads_availability: SourceAvailabilityResponse | None = None
    ads_daily_trend: list[ProductAdsDailyPointResponse] = []
    ads_ambiguous_sku_withheld: bool = False
    ads_ambiguous_note: str | None = None


class ComparedProductEntryResponse(BaseModel):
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
    genuine_translation_languages: list[str]
    fallback_only_languages: list[str]
    current: ComparisonPeriodSliceResponse
    previous: ComparisonPeriodSliceResponse | None = None
    period_deltas: list[ComparisonDeltaResponse] = []
    reference_deltas: list[ComparisonDeltaResponse] = []
    primary_image_url: str | None = None
    primary_thumbnail_url: str | None = None
    primary_image_alt: str | None = None
    primary_image_external_id: str | None = None


class ProductComparisonResponse(BaseModel):
    """Response for comparing 2-5 user-selected verified products."""

    source_code: str
    gsc_property_code: str | None
    ga4_property_code: str | None
    date_from: date
    date_to: date
    previous_date_from: date | None
    previous_date_to: date | None
    selected_metric_ids: list[str]
    metric_definitions: list[MetricRegistryEntryResponse]
    window_coverage: WindowCoverageReportResponse
    previous_window_coverage: WindowCoverageReportResponse | None = None
    products: list[ComparedProductEntryResponse]
    quality: AnalyticalQualityResponse
    previous_quality: AnalyticalQualityResponse | None = None
    ads_account_code: str | None = None


class PeriodComparedProductResponse(BaseModel):
    """One product compared between current and equal-length previous periods."""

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
    genuine_translation_languages: list[str]
    fallback_only_languages: list[str]
    current: ComparisonPeriodSliceResponse
    previous: ComparisonPeriodSliceResponse
    deltas: list[ComparisonDeltaResponse]


class PeriodComparisonResponse(BaseModel):
    """Response for current vs equal-length previous period comparisons."""

    source_code: str
    gsc_property_code: str | None
    ga4_property_code: str | None
    current_date_from: date
    current_date_to: date
    previous_date_from: date
    previous_date_to: date
    period_days: int
    selected_metric_ids: list[str]
    metric_definitions: list[MetricRegistryEntryResponse]
    current_window_coverage: WindowCoverageReportResponse
    previous_window_coverage: WindowCoverageReportResponse
    products: list[PeriodComparedProductResponse]
    current_quality: AnalyticalQualityResponse
    previous_quality: AnalyticalQualityResponse
    ads_account_code: str | None = None


def _to_window_coverage_response(cov: WindowCoverageReport) -> WindowCoverageReportResponse:
    return WindowCoverageReportResponse(
        requested_from=cov.requested_from,
        requested_to=cov.requested_to,
        requested_days=cov.requested_days,
        gsc=SourceCoverageWindowResponse(
            source_system=cov.gsc.source_system,
            property_code=cov.gsc.property_code,
            time_zone=cov.gsc.time_zone,
            requested_from=cov.gsc.requested_from,
            requested_to=cov.gsc.requested_to,
            requested_days=cov.gsc.requested_days,
            imported_min_date=cov.gsc.imported_min_date,
            imported_max_date=cov.gsc.imported_max_date,
            covered_from=cov.gsc.covered_from,
            covered_to=cov.gsc.covered_to,
            covered_days=cov.gsc.covered_days,
            uncovered_days=cov.gsc.uncovered_days,
            warning=cov.gsc.warning,
        ),
        ga4=SourceCoverageWindowResponse(
            source_system=cov.ga4.source_system,
            property_code=cov.ga4.property_code,
            time_zone=cov.ga4.time_zone,
            requested_from=cov.ga4.requested_from,
            requested_to=cov.ga4.requested_to,
            requested_days=cov.ga4.requested_days,
            imported_min_date=cov.ga4.imported_min_date,
            imported_max_date=cov.ga4.imported_max_date,
            covered_from=cov.ga4.covered_from,
            covered_to=cov.ga4.covered_to,
            covered_days=cov.ga4.covered_days,
            uncovered_days=cov.ga4.uncovered_days,
            warning=cov.ga4.warning,
        ),
        overlap_from=cov.overlap_from,
        overlap_to=cov.overlap_to,
        overlap_days=cov.overlap_days,
        timezone_notes=list(cov.timezone_notes),
        warnings=list(cov.warnings),
        ads=(
            SourceCoverageWindowResponse(
                source_system=cov.ads.source_system,
                property_code=cov.ads.property_code,
                time_zone=cov.ads.time_zone,
                requested_from=cov.ads.requested_from,
                requested_to=cov.ads.requested_to,
                requested_days=cov.ads.requested_days,
                imported_min_date=cov.ads.imported_min_date,
                imported_max_date=cov.ads.imported_max_date,
                covered_from=cov.ads.covered_from,
                covered_to=cov.ads.covered_to,
                covered_days=cov.ads.covered_days,
                uncovered_days=cov.ads.uncovered_days,
                warning=cov.ads.warning,
            )
            if cov.ads is not None
            else None
        ),
    )


def _to_slice_response(s: ComparisonPeriodSliceMetrics) -> ComparisonPeriodSliceResponse:
    return ComparisonPeriodSliceResponse(
        date_from=s.date_from,
        date_to=s.date_to,
        metrics=dict(s.metrics),
        gsc_availability=_to_availability_response(s.gsc_availability),
        ga4_availability=_to_availability_response(s.ga4_availability),
        gsc_daily_trend=[
            ProductGscDailyPointResponse(
                report_date=d.report_date,
                clicks=d.clicks,
                impressions=d.impressions,
                ctr=d.ctr,
                avg_position=d.avg_position,
            )
            for d in s.gsc_daily_trend
        ],
        ga4_daily_trend=[
            ProductGa4DailyPointResponse(
                report_date=d.report_date,
                items_viewed=d.items_viewed,
                items_added_to_cart=d.items_added_to_cart,
                items_purchased=d.items_purchased,
                item_revenue=d.item_revenue,
            )
            for d in s.ga4_daily_trend
        ],
        ambiguous_sku_withheld=s.ambiguous_sku_withheld,
        ambiguous_note=s.ambiguous_note,
        insufficient_evidence_reasons=list(s.insufficient_evidence_reasons),
        ads_availability=(
            _to_availability_response(s.ads_availability)
            if s.ads_availability is not None
            else None
        ),
        ads_daily_trend=[
            ProductAdsDailyPointResponse(
                report_date=d.report_date,
                impressions=d.impressions,
                clicks=d.clicks,
                cost=d.cost,
                conversions=d.conversions,
                conversion_value=d.conversion_value,
            )
            for d in s.ads_daily_trend
        ],
        ads_ambiguous_sku_withheld=s.ads_ambiguous_sku_withheld,
        ads_ambiguous_note=s.ads_ambiguous_note,
    )


@router.post("/comparisons/products", response_model=ProductComparisonResponse)
async def compare_unified_products(
    service: UnifiedIntelligenceServiceDep,
    payload: ProductComparisonRequest,
) -> ProductComparisonResponse:
    """Compare 2-5 user-selected verified products within a store and date range."""
    try:
        res = await service.compare_products(
            source_code=payload.source_code,
            targets=tuple(
                ComparisonProductTarget(
                    canonical_product_id=t.canonical_product_id,
                    source_product_id=t.source_product_id,
                )
                for t in payload.targets
            ),
            gsc_property_code=payload.gsc_property_code,
            ga4_property_code=payload.ga4_property_code,
            ads_account_code=payload.ads_account_code,
            date_from=payload.date_from,
            date_to=payload.date_to,
            metric_ids=tuple(payload.metric_ids) if payload.metric_ids is not None else None,
            include_previous_period=payload.include_previous_period,
        )
    except GscNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except GscValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc

    return ProductComparisonResponse(
        source_code=res.source_code,
        gsc_property_code=res.gsc_property_code,
        ga4_property_code=res.ga4_property_code,
        date_from=res.date_from,
        date_to=res.date_to,
        previous_date_from=res.previous_date_from,
        previous_date_to=res.previous_date_to,
        selected_metric_ids=list(res.selected_metric_ids),
        metric_definitions=[
            MetricRegistryEntryResponse(
                metric_id=m.metric_id,
                source_system=m.source_system,
                display_name=m.display_name,
                unit=m.unit,
                aggregation_kind=m.aggregation_kind,
                zero_vs_missing_rule=m.zero_vs_missing_rule,
                notes=m.notes,
            )
            for m in res.metric_definitions
        ],
        window_coverage=_to_window_coverage_response(res.window_coverage),
        previous_window_coverage=(
            _to_window_coverage_response(res.previous_window_coverage)
            if res.previous_window_coverage is not None
            else None
        ),
        products=[
            ComparedProductEntryResponse(
                canonical_product_id=p.canonical_product_id,
                canonical_title=p.canonical_title,
                canonical_slug=p.canonical_slug,
                confirmed_member_count=p.confirmed_member_count,
                source_product_id=p.source_product_id,
                source_code=p.source_code,
                source_name=p.source_name,
                scope_kind=p.scope_kind,
                external_id=p.external_id,
                sku=p.sku,
                category_name=p.category_name,
                status=p.status,
                stock_status=p.stock_status,
                stock_quantity=p.stock_quantity,
                price_amount=p.price_amount,
                regular_price_amount=p.regular_price_amount,
                sale_price_amount=p.sale_price_amount,
                currency=p.currency,
                permalink=p.permalink,
                source_modified_at=p.source_modified_at,
                last_seen_at=p.last_seen_at,
                localized_url_count=p.localized_url_count,
                genuine_translation_languages=list(p.genuine_translation_languages),
                fallback_only_languages=list(p.fallback_only_languages),
                current=_to_slice_response(p.current),
                previous=_to_slice_response(p.previous) if p.previous is not None else None,
                period_deltas=[
                    ComparisonDeltaResponse(
                        metric_id=d.metric_id,
                        baseline_value=d.baseline_value,
                        target_value=d.target_value,
                        absolute_change=d.absolute_change,
                        relative_change=d.relative_change,
                        percentage_point_change=d.percentage_point_change,
                        comparable=d.comparable,
                        non_comparable_reason=d.non_comparable_reason,
                    )
                    for d in p.period_deltas
                ],
                reference_deltas=[
                    ComparisonDeltaResponse(
                        metric_id=d.metric_id,
                        baseline_value=d.baseline_value,
                        target_value=d.target_value,
                        absolute_change=d.absolute_change,
                        relative_change=d.relative_change,
                        percentage_point_change=d.percentage_point_change,
                        comparable=d.comparable,
                        non_comparable_reason=d.non_comparable_reason,
                    )
                    for d in p.reference_deltas
                ],
                primary_image_url=p.primary_image_url,
                primary_thumbnail_url=p.primary_thumbnail_url,
                primary_image_alt=p.primary_image_alt,
                primary_image_external_id=p.primary_image_external_id,
            )
            for p in res.products
        ],
        quality=_to_quality_response(res.quality) or AnalyticalQualityResponse.model_validate({}),
        previous_quality=_to_quality_response(res.previous_quality),
        ads_account_code=res.ads_account_code,
    )


@router.post("/comparisons/periods", response_model=PeriodComparisonResponse)
async def compare_unified_periods(
    service: UnifiedIntelligenceServiceDep,
    payload: PeriodComparisonRequest,
) -> PeriodComparisonResponse:
    """Compare selected period vs equal-length previous period for 1-5 products."""
    try:
        res = await service.compare_periods(
            source_code=payload.source_code,
            targets=tuple(
                ComparisonProductTarget(
                    canonical_product_id=t.canonical_product_id,
                    source_product_id=t.source_product_id,
                )
                for t in payload.targets
            ),
            gsc_property_code=payload.gsc_property_code,
            ga4_property_code=payload.ga4_property_code,
            ads_account_code=payload.ads_account_code,
            date_from=payload.date_from,
            date_to=payload.date_to,
            metric_ids=tuple(payload.metric_ids) if payload.metric_ids is not None else None,
        )
    except GscNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except GscValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc

    cur_q = _to_quality_response(res.current_quality)
    prev_q = _to_quality_response(res.previous_quality)
    assert cur_q is not None and prev_q is not None
    return PeriodComparisonResponse(
        source_code=res.source_code,
        gsc_property_code=res.gsc_property_code,
        ga4_property_code=res.ga4_property_code,
        current_date_from=res.current_date_from,
        current_date_to=res.current_date_to,
        previous_date_from=res.previous_date_from,
        previous_date_to=res.previous_date_to,
        period_days=res.period_days,
        selected_metric_ids=list(res.selected_metric_ids),
        metric_definitions=[
            MetricRegistryEntryResponse(
                metric_id=m.metric_id,
                source_system=m.source_system,
                display_name=m.display_name,
                unit=m.unit,
                aggregation_kind=m.aggregation_kind,
                zero_vs_missing_rule=m.zero_vs_missing_rule,
                notes=m.notes,
            )
            for m in res.metric_definitions
        ],
        current_window_coverage=_to_window_coverage_response(res.current_window_coverage),
        previous_window_coverage=_to_window_coverage_response(res.previous_window_coverage),
        products=[
            PeriodComparedProductResponse(
                canonical_product_id=p.canonical_product_id,
                canonical_title=p.canonical_title,
                canonical_slug=p.canonical_slug,
                confirmed_member_count=p.confirmed_member_count,
                source_product_id=p.source_product_id,
                source_code=p.source_code,
                source_name=p.source_name,
                scope_kind=p.scope_kind,
                external_id=p.external_id,
                sku=p.sku,
                category_name=p.category_name,
                status=p.status,
                stock_status=p.stock_status,
                stock_quantity=p.stock_quantity,
                price_amount=p.price_amount,
                currency=p.currency,
                permalink=p.permalink,
                source_modified_at=p.source_modified_at,
                last_seen_at=p.last_seen_at,
                genuine_translation_languages=list(p.genuine_translation_languages),
                fallback_only_languages=list(p.fallback_only_languages),
                current=_to_slice_response(p.current),
                previous=_to_slice_response(p.previous),
                deltas=[
                    ComparisonDeltaResponse(
                        metric_id=d.metric_id,
                        baseline_value=d.baseline_value,
                        target_value=d.target_value,
                        absolute_change=d.absolute_change,
                        relative_change=d.relative_change,
                        percentage_point_change=d.percentage_point_change,
                        comparable=d.comparable,
                        non_comparable_reason=d.non_comparable_reason,
                    )
                    for d in p.deltas
                ],
            )
            for p in res.products
        ],
        current_quality=cur_q,
        previous_quality=prev_q,
        ads_account_code=res.ads_account_code,
    )


class CohortFilterRequest(BaseModel):
    """Commercial filters defining a cohort peer population within a store."""

    category_name: str | None = Field(default=None, min_length=1, max_length=128)
    external_category_id: str | None = Field(default=None, min_length=1, max_length=128)
    status: str | None = Field(default=None, min_length=1, max_length=32)
    stock_status: str | None = Field(default=None, min_length=1, max_length=32)
    product_type: str | None = Field(default=None, min_length=1, max_length=32)
    min_price: Decimal | None = Field(default=None, ge=0)
    max_price: Decimal | None = Field(default=None, ge=0)
    is_active: bool | None = True
    search: str | None = Field(default=None, max_length=128)


class CohortComparisonRequest(BaseModel):
    """Read-only request body for comparing a product against a peer cohort."""

    source_code: str = Field(min_length=1, max_length=64)
    target: ComparisonProductTargetRequest
    cohort_type: CohortKind
    cohort_targets: Annotated[list[ComparisonProductTargetRequest], Field(max_length=100)] = []
    filters: CohortFilterRequest = Field(default_factory=CohortFilterRequest)
    exclude_target: bool = True
    date_from: date
    date_to: date
    gsc_property_code: str | None = Field(default=None, min_length=1, max_length=64)
    ga4_property_code: str | None = Field(default=None, min_length=1, max_length=64)
    ads_account_code: str | None = Field(default=None, min_length=1, max_length=64)
    metric_ids: list[str] | None = None


class CohortSelectionResponse(BaseModel):
    """Explicit disclosure of cohort criteria and deduplicated membership counts."""

    cohort_type: CohortKind
    selected_category: str | None
    selected_external_category_id: str | None = None
    selected_category_slug: str | None = None
    selected_category_is_authoritative_id: bool | None = None
    target_available_categories: list[str]
    target_available_category_options: list[CategoryOptionResponse] = []
    category_membership_rule: CategoryMembershipRule = "exact_assigned"
    category_membership_note: str | None = None
    applied_filters: CohortFilterRequest
    exclude_target: bool
    target_excluded: bool
    eligible_before_exclusion_count: int
    eligible_cohort_size: int
    canonical_deduplicated_members_removed: int
    currency: str


class CohortAggregateResponse(BaseModel):
    """Cohort-wide mathematically valid aggregates (no summed product prices)."""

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


class MetricDistributionResponse(BaseModel):
    """Product-level cohort distribution without zero-filling missing observations."""

    metric_id: str
    display_name: str
    source_system: MetricSourceSystem
    unit: str
    aggregation_kind: MetricAggregationKind
    eligible_count: int
    observed_count: int
    missing_or_unmatched_count: int
    ambiguous_withheld_count: int
    min_value: float | Decimal | None
    q25_value: float | Decimal | None
    median_value: float | Decimal | None
    q75_value: float | Decimal | None
    max_value: float | Decimal | None
    cohort_aggregate_value: float | Decimal | int | None
    target_value: Decimal | float | int | None
    target_percentile_rank: float | None
    difference_from_median: ComparisonDeltaResponse | None
    insufficient_evidence: bool
    insufficient_evidence_reason: str | None = None
    percentile_method: str


class CohortComparisonResponse(BaseModel):
    """Response for product-to-cohort comparisons and analytical distributions."""

    source_code: str
    gsc_property_code: str | None
    ga4_property_code: str | None
    date_from: date
    date_to: date
    selected_metric_ids: list[str]
    metric_definitions: list[MetricRegistryEntryResponse]
    target: ComparedProductEntryResponse
    cohort_selection: CohortSelectionResponse
    cohort_aggregates: CohortAggregateResponse
    distributions: list[MetricDistributionResponse]
    gsc_availability: SourceAvailabilityResponse
    ga4_availability: SourceAvailabilityResponse
    window_coverage: WindowCoverageReportResponse
    quality: AnalyticalQualityResponse
    insufficient_evidence_reasons: list[str]
    percentile_convention_note: str
    ads_account_code: str | None = None
    ads_availability: SourceAvailabilityResponse | None = None


def _to_compared_product_response(p: ComparedProductEntry) -> ComparedProductEntryResponse:
    return ComparedProductEntryResponse(
        canonical_product_id=p.canonical_product_id,
        canonical_title=p.canonical_title,
        canonical_slug=p.canonical_slug,
        confirmed_member_count=p.confirmed_member_count,
        source_product_id=p.source_product_id,
        source_code=p.source_code,
        source_name=p.source_name,
        scope_kind=p.scope_kind,
        external_id=p.external_id,
        sku=p.sku,
        category_name=p.category_name,
        status=p.status,
        stock_status=p.stock_status,
        stock_quantity=p.stock_quantity,
        price_amount=p.price_amount,
        regular_price_amount=p.regular_price_amount,
        sale_price_amount=p.sale_price_amount,
        currency=p.currency,
        permalink=p.permalink,
        source_modified_at=p.source_modified_at,
        last_seen_at=p.last_seen_at,
        localized_url_count=p.localized_url_count,
        genuine_translation_languages=list(p.genuine_translation_languages),
        fallback_only_languages=list(p.fallback_only_languages),
        current=_to_slice_response(p.current),
        previous=_to_slice_response(p.previous) if p.previous is not None else None,
        period_deltas=[
            ComparisonDeltaResponse(
                metric_id=d.metric_id,
                baseline_value=d.baseline_value,
                target_value=d.target_value,
                absolute_change=d.absolute_change,
                relative_change=d.relative_change,
                percentage_point_change=d.percentage_point_change,
                comparable=d.comparable,
                non_comparable_reason=d.non_comparable_reason,
            )
            for d in p.period_deltas
        ],
        reference_deltas=[
            ComparisonDeltaResponse(
                metric_id=d.metric_id,
                baseline_value=d.baseline_value,
                target_value=d.target_value,
                absolute_change=d.absolute_change,
                relative_change=d.relative_change,
                percentage_point_change=d.percentage_point_change,
                comparable=d.comparable,
                non_comparable_reason=d.non_comparable_reason,
            )
            for d in p.reference_deltas
        ],
        primary_image_url=p.primary_image_url,
        primary_thumbnail_url=p.primary_thumbnail_url,
        primary_image_alt=p.primary_image_alt,
        primary_image_external_id=p.primary_image_external_id,
    )


@router.post("/comparisons/cohort", response_model=CohortComparisonResponse)
async def compare_unified_cohort(
    service: UnifiedIntelligenceServiceDep,
    payload: CohortComparisonRequest,
) -> CohortComparisonResponse:
    """Compare one verified product against a deduplicated store peer cohort."""
    try:
        res = await service.compare_cohort(
            source_code=payload.source_code,
            target=ComparisonProductTarget(
                canonical_product_id=payload.target.canonical_product_id,
                source_product_id=payload.target.source_product_id,
            ),
            cohort_type=payload.cohort_type,
            cohort_targets=tuple(
                ComparisonProductTarget(
                    canonical_product_id=ct.canonical_product_id,
                    source_product_id=ct.source_product_id,
                )
                for ct in payload.cohort_targets
            ),
            filters=CohortFilterCriteria(
                category_name=payload.filters.category_name,
                external_category_id=payload.filters.external_category_id,
                status=payload.filters.status,
                stock_status=payload.filters.stock_status,
                product_type=payload.filters.product_type,
                min_price=payload.filters.min_price,
                max_price=payload.filters.max_price,
                is_active=payload.filters.is_active,
                search=payload.filters.search,
            ),
            exclude_target=payload.exclude_target,
            gsc_property_code=payload.gsc_property_code,
            ga4_property_code=payload.ga4_property_code,
            ads_account_code=payload.ads_account_code,
            date_from=payload.date_from,
            date_to=payload.date_to,
            metric_ids=tuple(payload.metric_ids) if payload.metric_ids is not None else None,
        )
    except GscNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except GscValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc

    quality_resp = _to_quality_response(res.quality)
    assert quality_resp is not None
    sel = res.cohort_selection
    agg = res.cohort_aggregates

    return CohortComparisonResponse(
        source_code=res.source_code,
        gsc_property_code=res.gsc_property_code,
        ga4_property_code=res.ga4_property_code,
        date_from=res.date_from,
        date_to=res.date_to,
        selected_metric_ids=list(res.selected_metric_ids),
        metric_definitions=[
            MetricRegistryEntryResponse(
                metric_id=m.metric_id,
                source_system=m.source_system,
                display_name=m.display_name,
                unit=m.unit,
                aggregation_kind=m.aggregation_kind,
                zero_vs_missing_rule=m.zero_vs_missing_rule,
                notes=m.notes,
            )
            for m in res.metric_definitions
        ],
        target=_to_compared_product_response(res.target),
        cohort_selection=CohortSelectionResponse(
            cohort_type=sel.cohort_type,
            selected_category=sel.selected_category,
            selected_external_category_id=sel.selected_external_category_id,
            selected_category_slug=sel.selected_category_slug,
            selected_category_is_authoritative_id=sel.selected_category_is_authoritative_id,
            target_available_categories=list(sel.target_available_categories),
            target_available_category_options=[
                _to_category_option_response(c) for c in sel.target_available_category_options
            ],
            category_membership_rule=sel.category_membership_rule,
            category_membership_note=sel.category_membership_note,
            applied_filters=CohortFilterRequest(
                category_name=sel.applied_filters.category_name,
                external_category_id=sel.applied_filters.external_category_id,
                status=sel.applied_filters.status,
                stock_status=sel.applied_filters.stock_status,
                product_type=sel.applied_filters.product_type,
                min_price=sel.applied_filters.min_price,
                max_price=sel.applied_filters.max_price,
                is_active=sel.applied_filters.is_active,
                search=sel.applied_filters.search,
            ),
            exclude_target=sel.exclude_target,
            target_excluded=sel.target_excluded,
            eligible_before_exclusion_count=sel.eligible_before_exclusion_count,
            eligible_cohort_size=sel.eligible_cohort_size,
            canonical_deduplicated_members_removed=sel.canonical_deduplicated_members_removed,
            currency=sel.currency,
        ),
        cohort_aggregates=CohortAggregateResponse(
            gsc_clicks=agg.gsc_clicks,
            gsc_impressions=agg.gsc_impressions,
            gsc_ctr=agg.gsc_ctr,
            gsc_avg_position=agg.gsc_avg_position,
            gsc_observed_products=agg.gsc_observed_products,
            ga4_items_viewed=agg.ga4_items_viewed,
            ga4_items_added_to_cart=agg.ga4_items_added_to_cart,
            ga4_items_purchased=agg.ga4_items_purchased,
            ga4_item_revenue=agg.ga4_item_revenue,
            ga4_currency_code=agg.ga4_currency_code,
            ga4_observed_products=agg.ga4_observed_products,
            ga4_ambiguous_withheld_products=agg.ga4_ambiguous_withheld_products,
            stock_status_counts=dict(agg.stock_status_counts),
            ads_impressions=agg.ads_impressions,
            ads_clicks=agg.ads_clicks,
            ads_cost=agg.ads_cost,
            ads_conversions=agg.ads_conversions,
            ads_conversion_value=agg.ads_conversion_value,
            ads_ctr=agg.ads_ctr,
            ads_cpc=agg.ads_cpc,
            ads_roas=agg.ads_roas,
            ads_currency_code=agg.ads_currency_code,
            ads_observed_products=agg.ads_observed_products,
            ads_ambiguous_withheld_products=agg.ads_ambiguous_withheld_products,
        ),
        distributions=[
            MetricDistributionResponse(
                metric_id=d.metric_id,
                display_name=d.display_name,
                source_system=d.source_system,
                unit=d.unit,
                aggregation_kind=d.aggregation_kind,
                eligible_count=d.eligible_count,
                observed_count=d.observed_count,
                missing_or_unmatched_count=d.missing_or_unmatched_count,
                ambiguous_withheld_count=d.ambiguous_withheld_count,
                min_value=d.min_value,
                q25_value=d.q25_value,
                median_value=d.median_value,
                q75_value=d.q75_value,
                max_value=d.max_value,
                cohort_aggregate_value=d.cohort_aggregate_value,
                target_value=d.target_value,
                target_percentile_rank=d.target_percentile_rank,
                difference_from_median=(
                    ComparisonDeltaResponse(
                        metric_id=d.difference_from_median.metric_id,
                        baseline_value=d.difference_from_median.baseline_value,
                        target_value=d.difference_from_median.target_value,
                        absolute_change=d.difference_from_median.absolute_change,
                        relative_change=d.difference_from_median.relative_change,
                        percentage_point_change=d.difference_from_median.percentage_point_change,
                        comparable=d.difference_from_median.comparable,
                        non_comparable_reason=d.difference_from_median.non_comparable_reason,
                    )
                    if d.difference_from_median is not None
                    else None
                ),
                insufficient_evidence=d.insufficient_evidence,
                insufficient_evidence_reason=d.insufficient_evidence_reason,
                percentile_method=d.percentile_method,
            )
            for d in res.distributions
        ],
        gsc_availability=_to_availability_response(res.gsc_availability),
        ga4_availability=_to_availability_response(res.ga4_availability),
        window_coverage=_to_window_coverage_response(res.window_coverage),
        quality=quality_resp,
        insufficient_evidence_reasons=list(res.insufficient_evidence_reasons),
        percentile_convention_note=res.percentile_convention_note,
        ads_account_code=res.ads_account_code,
        ads_availability=(
            _to_availability_response(res.ads_availability)
            if res.ads_availability is not None
            else None
        ),
    )
