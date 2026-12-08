from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel

from product_intelligence.api.dependencies import AnalyticsQueryServiceDep
from product_intelligence.application.analytics_queries import (
    ProductSortField,
    SortDirection,
)
from product_intelligence.domain.analytics import (
    AnalyticsNotFoundError,
    AnalyticsValidationError,
    AttributionStatus,
    Ga4ItemClassificationKind,
    Ga4ParentResolutionStatus,
    ItemIdStrategy,
    PropertyLifecycleStatus,
    PropertySourceKind,
)
from product_intelligence.domain.products import IngestionStatus

router = APIRouter(prefix="/analytics", tags=["analytics"])


class AnalyticsPropertyResponse(BaseModel):
    """Configured GA4 property overview."""

    property_code: str
    display_name: str
    time_zone: str
    currency_code: str
    eligible_source_codes: list[str]
    item_id_strategy: ItemIdStrategy
    source_kind: PropertySourceKind
    config_version: int
    last_import_status: IngestionStatus | None
    last_import_at: datetime | None
    total_fact_rows: int
    ga4_property_id: str | None = None
    lifecycle_status: PropertyLifecycleStatus = "active"
    is_preferred: bool = False


class MetricTotalsResponse(BaseModel):
    """Aggregated GA4 item metrics."""

    items_viewed: int
    items_added_to_cart: int
    items_purchased: int
    item_revenue: Decimal


class QualityWarningsResponse(BaseModel):
    """GA4 response quality flags across overlapping import runs."""

    data_loss_from_other_row: bool
    subject_to_thresholding: bool
    has_sampling: bool
    data_truncation_reasons: list[str]
    zero_purchases_in_window: bool = False
    measurement_notices: list[str] = []


class SupplementaryClassificationSummaryResponse(BaseModel):
    """Property-scoped supplementary item totals independent of catalog attribution."""

    configured_rules_count: int
    distinct_item_ids: int
    fact_rows: int
    totals: MetricTotalsResponse
    unclassified_unmatched_distinct_item_ids: int
    unclassified_unmatched_fact_rows: int
    unclassified_unmatched_totals: MetricTotalsResponse


class AnalyticsSummaryResponse(BaseModel):
    """Summary KPIs, attribution coverage, and quality warnings for a property/window."""

    property_code: str
    display_name: str
    currency_code: str
    time_zone: str
    date_from: date
    date_to: date
    reported_totals: MetricTotalsResponse
    attributed_totals: MetricTotalsResponse
    unattributed_totals: MetricTotalsResponse
    total_fact_rows: int
    matched_fact_rows: int
    unmatched_fact_rows: int
    ambiguous_fact_rows: int
    invalid_fact_rows: int
    attributed_observation_coverage: float | None
    attributed_view_coverage: float | None
    quality_warnings: QualityWarningsResponse
    ga4_property_id: str | None = None
    lifecycle_status: PropertyLifecycleStatus = "active"
    is_preferred: bool = False
    exact_sku_matched_rows: int = 0
    distinct_item_ids: int = 0
    matched_distinct_item_ids: int = 0
    unmatched_distinct_item_ids: int = 0
    ambiguous_distinct_item_ids: int = 0
    attributed_cart_coverage: float | None = None
    attributed_purchase_coverage: float | None = None
    attributed_revenue_coverage: float | None = None
    supplementary_classification: SupplementaryClassificationSummaryResponse | None = None


class ProductPerformanceRowResponse(BaseModel):
    """Canonical-product aggregated GA4 performance row."""

    canonical_product_id: int
    canonical_title: str
    matched_sources: list[str]
    matched_skus: list[str]
    items_viewed: int
    items_added_to_cart: int
    items_purchased: int
    item_revenue: Decimal
    fact_row_count: int


class ProductPerformancePageResponse(BaseModel):
    """Paginated canonical product performance response."""

    items: list[ProductPerformanceRowResponse]
    total: int
    page: int
    page_size: int
    total_pages: int
    currency_code: str


class AttributedItemResponse(BaseModel):
    """Individual GA4 daily fact paired with its deterministic attribution result."""

    id: int
    report_date: date
    item_id: str
    item_variant: str | None
    normalized_item_variant: str
    currency_code: str
    items_viewed: int
    items_added_to_cart: int
    items_purchased: int
    item_revenue: Decimal
    attribution_status: AttributionStatus
    source_product_id: int | None
    canonical_product_id: int | None
    canonical_title: str | None
    source_code: str | None
    external_id: str | None
    sku: str | None
    attribution_rule: str
    attribution_explanation: str
    item_classification: Ga4ItemClassificationKind = "unclassified"
    classification_rule_name: str | None = None
    classification_label: str | None = None
    classification_provenance: str | None = None
    observed_parent_sku: str | None = None
    parent_resolution_status: Ga4ParentResolutionStatus | None = None
    resolved_parent_canonical_id: int | None = None
    resolved_parent_title: str | None = None


class AttributedItemPageResponse(BaseModel):
    """Paginated attributed GA4 item observations."""

    items: list[AttributedItemResponse]
    total: int
    page: int
    page_size: int
    total_pages: int
    currency_code: str


class DailyTrendPointResponse(BaseModel):
    """Daily aggregated reported vs attributed metrics."""

    report_date: date
    reported: MetricTotalsResponse
    attributed: MetricTotalsResponse


class DailyTrendResponse(BaseModel):
    """Daily trend series for a single property and currency."""

    property_code: str
    currency_code: str
    date_from: date
    date_to: date
    points: list[DailyTrendPointResponse]


class AnalyticsImportRunResponse(BaseModel):
    """Audit and quality-metadata record for a GA4 report import run."""

    id: int
    property_code: str
    display_name: str
    report_definition: str
    fixture_name: str
    currency_code: str
    date_start: date
    date_end: date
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


class AnalyticsImportRunsPageResponse(BaseModel):
    """Paginated analytics import runs."""

    items: list[AnalyticsImportRunResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


def _handle_analytics_error(exc: Exception) -> HTTPException:
    if isinstance(exc, AnalyticsNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, AnalyticsValidationError):
        return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc))
    raise exc


@router.get("/properties", response_model=list[AnalyticsPropertyResponse])
async def list_analytics_properties(
    service: AnalyticsQueryServiceDep,
) -> list[AnalyticsPropertyResponse]:
    """List configured GA4 properties with latest import metadata."""
    props = await service.list_properties()
    return [
        AnalyticsPropertyResponse(
            property_code=p.property_code,
            display_name=p.display_name,
            time_zone=p.time_zone,
            currency_code=p.currency_code,
            eligible_source_codes=list(p.eligible_source_codes),
            item_id_strategy=p.item_id_strategy,
            source_kind=p.source_kind,
            config_version=p.config_version,
            last_import_status=p.last_import_status,
            last_import_at=p.last_import_at,
            total_fact_rows=p.total_fact_rows,
            ga4_property_id=p.ga4_property_id,
            lifecycle_status=p.lifecycle_status,
            is_preferred=p.is_preferred,
        )
        for p in props
    ]


@router.get("/summary", response_model=AnalyticsSummaryResponse)
async def get_analytics_summary(
    service: AnalyticsQueryServiceDep,
    property_code: Annotated[str, Query(min_length=1, max_length=64)],
    date_from: Annotated[date, Query()],
    date_to: Annotated[date, Query()],
) -> AnalyticsSummaryResponse:
    """Return KPIs, attribution coverage, and quality warnings for one property and window."""
    try:
        summary = await service.get_summary(
            property_code=property_code,
            date_from=date_from,
            date_to=date_to,
        )
    except (AnalyticsNotFoundError, AnalyticsValidationError) as exc:
        raise _handle_analytics_error(exc) from exc

    return AnalyticsSummaryResponse(
        property_code=summary.property_code,
        display_name=summary.display_name,
        currency_code=summary.currency_code,
        time_zone=summary.time_zone,
        date_from=summary.date_from,
        date_to=summary.date_to,
        reported_totals=MetricTotalsResponse(
            items_viewed=summary.reported_totals.items_viewed,
            items_added_to_cart=summary.reported_totals.items_added_to_cart,
            items_purchased=summary.reported_totals.items_purchased,
            item_revenue=summary.reported_totals.item_revenue,
        ),
        attributed_totals=MetricTotalsResponse(
            items_viewed=summary.attributed_totals.items_viewed,
            items_added_to_cart=summary.attributed_totals.items_added_to_cart,
            items_purchased=summary.attributed_totals.items_purchased,
            item_revenue=summary.attributed_totals.item_revenue,
        ),
        unattributed_totals=MetricTotalsResponse(
            items_viewed=summary.unattributed_totals.items_viewed,
            items_added_to_cart=summary.unattributed_totals.items_added_to_cart,
            items_purchased=summary.unattributed_totals.items_purchased,
            item_revenue=summary.unattributed_totals.item_revenue,
        ),
        total_fact_rows=summary.total_fact_rows,
        matched_fact_rows=summary.matched_fact_rows,
        unmatched_fact_rows=summary.unmatched_fact_rows,
        ambiguous_fact_rows=summary.ambiguous_fact_rows,
        invalid_fact_rows=summary.invalid_fact_rows,
        attributed_observation_coverage=summary.attributed_observation_coverage,
        attributed_view_coverage=summary.attributed_view_coverage,
        quality_warnings=QualityWarningsResponse(
            data_loss_from_other_row=summary.quality_warnings.data_loss_from_other_row,
            subject_to_thresholding=summary.quality_warnings.subject_to_thresholding,
            has_sampling=summary.quality_warnings.has_sampling,
            data_truncation_reasons=list(summary.quality_warnings.data_truncation_reasons),
            zero_purchases_in_window=summary.quality_warnings.zero_purchases_in_window,
            measurement_notices=list(summary.quality_warnings.measurement_notices),
        ),
        ga4_property_id=summary.ga4_property_id,
        lifecycle_status=summary.lifecycle_status,
        is_preferred=summary.is_preferred,
        exact_sku_matched_rows=summary.exact_sku_matched_rows,
        distinct_item_ids=summary.distinct_item_ids,
        matched_distinct_item_ids=summary.matched_distinct_item_ids,
        unmatched_distinct_item_ids=summary.unmatched_distinct_item_ids,
        ambiguous_distinct_item_ids=summary.ambiguous_distinct_item_ids,
        attributed_cart_coverage=summary.attributed_cart_coverage,
        attributed_purchase_coverage=summary.attributed_purchase_coverage,
        attributed_revenue_coverage=summary.attributed_revenue_coverage,
        supplementary_classification=(
            SupplementaryClassificationSummaryResponse(
                configured_rules_count=summary.supplementary_classification.configured_rules_count,
                distinct_item_ids=summary.supplementary_classification.distinct_item_ids,
                fact_rows=summary.supplementary_classification.fact_rows,
                totals=MetricTotalsResponse(
                    items_viewed=summary.supplementary_classification.totals.items_viewed,
                    items_added_to_cart=summary.supplementary_classification.totals.items_added_to_cart,
                    items_purchased=summary.supplementary_classification.totals.items_purchased,
                    item_revenue=summary.supplementary_classification.totals.item_revenue,
                ),
                unclassified_unmatched_distinct_item_ids=(
                    summary.supplementary_classification.unclassified_unmatched_distinct_item_ids
                ),
                unclassified_unmatched_fact_rows=(
                    summary.supplementary_classification.unclassified_unmatched_fact_rows
                ),
                unclassified_unmatched_totals=MetricTotalsResponse(
                    items_viewed=(
                        summary.supplementary_classification.unclassified_unmatched_totals.items_viewed
                    ),
                    items_added_to_cart=(
                        summary.supplementary_classification.unclassified_unmatched_totals.items_added_to_cart
                    ),
                    items_purchased=(
                        summary.supplementary_classification.unclassified_unmatched_totals.items_purchased
                    ),
                    item_revenue=(
                        summary.supplementary_classification.unclassified_unmatched_totals.item_revenue
                    ),
                ),
            )
            if summary.supplementary_classification is not None
            else None
        ),
    )


@router.get("/products", response_model=ProductPerformancePageResponse)
async def list_analytics_products(
    service: AnalyticsQueryServiceDep,
    property_code: Annotated[str, Query(min_length=1, max_length=64)],
    date_from: Annotated[date, Query()],
    date_to: Annotated[date, Query()],
    q: Annotated[str | None, Query(max_length=200)] = None,
    sort_by: Annotated[ProductSortField, Query()] = "item_revenue",
    sort_dir: Annotated[SortDirection, Query()] = "desc",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ProductPerformancePageResponse:
    """List canonical-product aggregated GA4 performance metrics."""
    try:
        result = await service.list_products(
            property_code=property_code,
            date_from=date_from,
            date_to=date_to,
            q=q,
            sort_by=sort_by,
            sort_dir=sort_dir,
            page=page,
            page_size=page_size,
        )
    except (AnalyticsNotFoundError, AnalyticsValidationError) as exc:
        raise _handle_analytics_error(exc) from exc

    return ProductPerformancePageResponse(
        items=[
            ProductPerformanceRowResponse(
                canonical_product_id=row.canonical_product_id,
                canonical_title=row.canonical_title,
                matched_sources=list(row.matched_sources),
                matched_skus=list(row.matched_skus),
                items_viewed=row.items_viewed,
                items_added_to_cart=row.items_added_to_cart,
                items_purchased=row.items_purchased,
                item_revenue=row.item_revenue,
                fact_row_count=row.fact_row_count,
            )
            for row in result.items
        ],
        total=result.total,
        page=result.page,
        page_size=result.page_size,
        total_pages=result.total_pages,
        currency_code=result.currency_code,
    )


@router.get("/items", response_model=AttributedItemPageResponse)
async def list_analytics_items(
    service: AnalyticsQueryServiceDep,
    property_code: Annotated[str, Query(min_length=1, max_length=64)],
    date_from: Annotated[date, Query()],
    date_to: Annotated[date, Query()],
    attribution_status: Annotated[AttributionStatus | None, Query(alias="status")] = None,
    classification: Annotated[Ga4ItemClassificationKind | None, Query()] = None,
    item_id: Annotated[str | None, Query(max_length=255)] = None,
    report_date: Annotated[date | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> AttributedItemPageResponse:
    """List individual GA4 daily item facts with runtime attribution explanations."""
    try:
        result = await service.list_items(
            property_code=property_code,
            date_from=date_from,
            date_to=date_to,
            status=attribution_status,
            classification=classification,
            item_id=item_id,
            report_date=report_date,
            page=page,
            page_size=page_size,
        )
    except (AnalyticsNotFoundError, AnalyticsValidationError) as exc:
        raise _handle_analytics_error(exc) from exc

    return AttributedItemPageResponse(
        items=[
            AttributedItemResponse(
                id=row.fact.id,
                report_date=row.fact.report_date,
                item_id=row.fact.item_id,
                item_variant=row.fact.item_variant,
                normalized_item_variant=row.fact.normalized_item_variant,
                currency_code=row.fact.currency_code,
                items_viewed=row.fact.items_viewed,
                items_added_to_cart=row.fact.items_added_to_cart,
                items_purchased=row.fact.items_purchased,
                item_revenue=row.fact.item_revenue,
                attribution_status=row.attribution.status,
                source_product_id=row.attribution.source_product_id,
                canonical_product_id=row.attribution.canonical_product_id,
                canonical_title=row.attribution.canonical_title,
                source_code=row.attribution.source_code,
                external_id=row.attribution.external_id,
                sku=row.attribution.sku,
                attribution_rule=row.attribution.rule,
                attribution_explanation=row.attribution.explanation,
                item_classification=row.classification.classification,
                classification_rule_name=row.classification.rule_name,
                classification_label=row.classification.label,
                classification_provenance=row.classification.provenance,
                observed_parent_sku=(
                    row.classification.parent_sku_evidence.observed_parent_sku
                    if row.classification.parent_sku_evidence is not None
                    else None
                ),
                parent_resolution_status=(
                    row.classification.parent_sku_evidence.resolution_status
                    if row.classification.parent_sku_evidence is not None
                    else None
                ),
                resolved_parent_canonical_id=(
                    row.classification.parent_sku_evidence.canonical_product_id
                    if row.classification.parent_sku_evidence is not None
                    else None
                ),
                resolved_parent_title=(
                    row.classification.parent_sku_evidence.canonical_title
                    if row.classification.parent_sku_evidence is not None
                    else None
                ),
            )
            for row in result.items
        ],
        total=result.total,
        page=result.page,
        page_size=result.page_size,
        total_pages=result.total_pages,
        currency_code=result.currency_code,
    )


@router.get("/daily", response_model=DailyTrendResponse)
async def list_analytics_daily(
    service: AnalyticsQueryServiceDep,
    property_code: Annotated[str, Query(min_length=1, max_length=64)],
    date_from: Annotated[date, Query()],
    date_to: Annotated[date, Query()],
) -> DailyTrendResponse:
    """Return daily reported vs attributed metrics for a property and window."""
    try:
        currency_code, points = await service.list_daily(
            property_code=property_code,
            date_from=date_from,
            date_to=date_to,
        )
    except (AnalyticsNotFoundError, AnalyticsValidationError) as exc:
        raise _handle_analytics_error(exc) from exc

    return DailyTrendResponse(
        property_code=property_code,
        currency_code=currency_code,
        date_from=date_from,
        date_to=date_to,
        points=[
            DailyTrendPointResponse(
                report_date=pt.report_date,
                reported=MetricTotalsResponse(
                    items_viewed=pt.reported.items_viewed,
                    items_added_to_cart=pt.reported.items_added_to_cart,
                    items_purchased=pt.reported.items_purchased,
                    item_revenue=pt.reported.item_revenue,
                ),
                attributed=MetricTotalsResponse(
                    items_viewed=pt.attributed.items_viewed,
                    items_added_to_cart=pt.attributed.items_added_to_cart,
                    items_purchased=pt.attributed.items_purchased,
                    item_revenue=pt.attributed.item_revenue,
                ),
            )
            for pt in points
        ],
    )


@router.get("/imports", response_model=AnalyticsImportRunsPageResponse)
async def list_analytics_imports(
    service: AnalyticsQueryServiceDep,
    property_code: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> AnalyticsImportRunsPageResponse:
    """List paginated GA4 report import runs."""
    result = await service.list_imports(
        property_code=property_code,
        page=page,
        page_size=page_size,
    )
    return AnalyticsImportRunsPageResponse(
        items=[
            AnalyticsImportRunResponse(
                id=run.id,
                property_code=run.property_code,
                display_name=run.display_name,
                report_definition=run.report_definition,
                fixture_name=run.fixture_name,
                currency_code=run.currency_code,
                date_start=run.date_start,
                date_end=run.date_end,
                status=run.status,
                records_total=run.records_total,
                records_created=run.records_created,
                records_updated=run.records_updated,
                records_unchanged=run.records_unchanged,
                records_removed=run.records_removed,
                quality_metadata=run.quality_metadata,
                error_summary=run.error_summary,
                started_at=run.started_at,
                finished_at=run.finished_at,
            )
            for run in result.items
        ],
        total=result.total,
        page=result.page,
        page_size=result.page_size,
        total_pages=result.total_pages,
    )
