"""Read-only HTTP API endpoints for Google Search Console organic search analytics."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel

from product_intelligence.api.dependencies import GscQueryServiceDep
from product_intelligence.application.gsc_queries import (
    GscPageSortField,
    GscProductSortField,
    SortDirection,
)
from product_intelligence.domain.gsc import (
    GscNotFoundError,
    GscPropertySourceKind,
    GscSearchType,
    GscUrlClassification,
    GscValidationError,
)
from product_intelligence.domain.products import IngestionStatus

router = APIRouter(prefix="/gsc", tags=["gsc"])


class GscPropertyResponse(BaseModel):
    """Configured GSC property overview."""

    property_code: str
    display_name: str
    site_url: str
    canonical_hosts: list[str]
    snapshot_hosts: list[str]
    eligible_source_codes: list[str]
    search_type: GscSearchType
    source_kind: GscPropertySourceKind
    last_import_status: IngestionStatus | None
    last_import_at: datetime | None
    total_fact_rows: int


class GscBucketTotalsResponse(BaseModel):
    """Exact counts and weighted metrics for a URL classification bucket."""

    classification: GscUrlClassification
    distinct_urls: int
    observation_rows: int
    clicks: int
    impressions: int
    ctr: float | None
    avg_position: float | None
    click_share: float | None
    impression_share: float | None


class GscDailyMetricPointResponse(BaseModel):
    """Daily organic search metric totals."""

    report_date: date
    observation_rows: int
    distinct_urls: int
    clicks: int
    impressions: int
    ctr: float | None
    avg_position: float | None


class GscQualitySummaryResponse(BaseModel):
    """Import freshness and completeness limitations."""

    last_import_at: datetime | None
    latest_data_date: date | None
    data_state: str
    pagination_complete: bool
    completeness_note: str


class GscSummaryResponse(BaseModel):
    """Property-level reported GSC row summary, coverage breakdown, and daily trend."""

    property_code: str
    display_name: str
    site_url: str
    search_type: str
    date_from: date
    date_to: date
    total_observation_rows: int
    distinct_raw_urls: int
    distinct_normalized_paths: int
    total_clicks: int
    total_impressions: int
    ctr: float | None
    avg_position: float | None
    matched_url_count: int
    matched_clicks: int
    matched_impressions: int
    matched_click_share: float | None
    matched_impression_share: float | None
    classification_breakdown: list[GscBucketTotalsResponse]
    daily_trend: list[GscDailyMetricPointResponse]
    quality: GscQualitySummaryResponse


class GscProductPerformanceRowResponse(BaseModel):
    """Canonical-product aggregated organic search performance."""

    canonical_product_id: int
    canonical_title: str
    matched_sources: list[str]
    matched_skus: list[str]
    matched_languages: list[str]
    translated_languages: list[str]
    fallback_languages: list[str]
    matched_urls: list[str]
    clicks: int
    impressions: int
    ctr: float | None
    avg_position: float | None
    observation_rows: int


class GscProductPerformancePageResponse(BaseModel):
    """Paginated canonical-product organic search performance."""

    items: list[GscProductPerformanceRowResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class GscPageObservationRowResponse(BaseModel):
    """Page-level GSC observation with deterministic URL attribution status."""

    raw_page_url: str
    normalized_path: str
    classification: GscUrlClassification
    match_kind: str | None
    source_product_id: int | None
    canonical_product_id: int | None
    canonical_title: str | None
    sku: str | None
    language_code: str | None
    provenance: str | None
    rule: str
    explanation: str
    clicks: int
    impressions: int
    ctr: float | None
    avg_position: float | None
    observation_rows: int


class GscPageObservationPageResponse(BaseModel):
    """Paginated page-level GSC observations."""

    items: list[GscPageObservationRowResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class GscImportRunResponse(BaseModel):
    """GSC import run provenance and quality metadata."""

    id: int
    property_code: str
    display_name: str
    report_definition: str
    fixture_name: str
    date_start: date
    date_end: date
    search_type: str
    data_state: str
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


@router.get("/properties", response_model=list[GscPropertyResponse])
async def list_gsc_properties(service: GscQueryServiceDep) -> list[GscPropertyResponse]:
    """List configured Search Console properties and latest import status."""
    props = await service.list_properties()
    return [
        GscPropertyResponse(
            property_code=p.property_code,
            display_name=p.display_name,
            site_url=p.site_url,
            canonical_hosts=list(p.canonical_hosts),
            snapshot_hosts=list(p.snapshot_hosts),
            eligible_source_codes=list(p.eligible_source_codes),
            search_type=p.search_type,
            source_kind=p.source_kind,
            last_import_status=p.last_import_status,
            last_import_at=p.last_import_at,
            total_fact_rows=p.total_fact_rows,
        )
        for p in props
    ]


@router.get("/summary", response_model=GscSummaryResponse)
async def get_gsc_summary(
    service: GscQueryServiceDep,
    property_code: Annotated[str, Query(min_length=1, max_length=64)],
    date_from: Annotated[date, Query()],
    date_to: Annotated[date, Query()],
) -> GscSummaryResponse:
    """Return reported GSC totals, URL attribution coverage, and daily trend."""
    try:
        summary = await service.get_summary(
            property_code=property_code,
            date_from=date_from,
            date_to=date_to,
        )
    except GscNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except GscValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc

    return GscSummaryResponse(
        property_code=summary.property_code,
        display_name=summary.display_name,
        site_url=summary.site_url,
        search_type=summary.search_type,
        date_from=summary.date_from,
        date_to=summary.date_to,
        total_observation_rows=summary.total_observation_rows,
        distinct_raw_urls=summary.distinct_raw_urls,
        distinct_normalized_paths=summary.distinct_normalized_paths,
        total_clicks=summary.total_clicks,
        total_impressions=summary.total_impressions,
        ctr=summary.ctr,
        avg_position=summary.avg_position,
        matched_url_count=summary.matched_url_count,
        matched_clicks=summary.matched_clicks,
        matched_impressions=summary.matched_impressions,
        matched_click_share=summary.matched_click_share,
        matched_impression_share=summary.matched_impression_share,
        classification_breakdown=[
            GscBucketTotalsResponse(
                classification=b.classification,
                distinct_urls=b.distinct_urls,
                observation_rows=b.observation_rows,
                clicks=b.clicks,
                impressions=b.impressions,
                ctr=b.ctr,
                avg_position=b.avg_position,
                click_share=b.click_share,
                impression_share=b.impression_share,
            )
            for b in summary.classification_breakdown
        ],
        daily_trend=[
            GscDailyMetricPointResponse(
                report_date=d.report_date,
                observation_rows=d.observation_rows,
                distinct_urls=d.distinct_urls,
                clicks=d.clicks,
                impressions=d.impressions,
                ctr=d.ctr,
                avg_position=d.avg_position,
            )
            for d in summary.daily_trend
        ],
        quality=GscQualitySummaryResponse(
            last_import_at=summary.quality.last_import_at,
            latest_data_date=summary.quality.latest_data_date,
            data_state=summary.quality.data_state,
            pagination_complete=summary.quality.pagination_complete,
            completeness_note=summary.quality.completeness_note,
        ),
    )


@router.get("/products", response_model=GscProductPerformancePageResponse)
async def list_gsc_products(
    service: GscQueryServiceDep,
    property_code: Annotated[str, Query(min_length=1, max_length=64)],
    date_from: Annotated[date, Query()],
    date_to: Annotated[date, Query()],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
    sort_by: Annotated[GscProductSortField, Query()] = "clicks",
    sort_dir: Annotated[SortDirection, Query()] = "desc",
    q: Annotated[str | None, Query(max_length=128)] = None,
) -> GscProductPerformancePageResponse:
    """List canonical products ranked by organic search performance."""
    try:
        result = await service.list_products(
            property_code=property_code,
            date_from=date_from,
            date_to=date_to,
            page=page,
            page_size=page_size,
            sort_by=sort_by,
            sort_dir=sort_dir,
            q=q,
        )
    except GscNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except GscValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc

    return GscProductPerformancePageResponse(
        items=[
            GscProductPerformanceRowResponse(
                canonical_product_id=item.canonical_product_id,
                canonical_title=item.canonical_title,
                matched_sources=list(item.matched_sources),
                matched_skus=list(item.matched_skus),
                matched_languages=list(item.matched_languages),
                translated_languages=list(item.translated_languages),
                fallback_languages=list(item.fallback_languages),
                matched_urls=list(item.matched_urls),
                clicks=item.clicks,
                impressions=item.impressions,
                ctr=item.ctr,
                avg_position=item.avg_position,
                observation_rows=item.observation_rows,
            )
            for item in result.items
        ],
        total=result.total,
        page=result.page,
        page_size=result.page_size,
        total_pages=result.total_pages,
    )


@router.get("/pages", response_model=GscPageObservationPageResponse)
async def list_gsc_pages(
    service: GscQueryServiceDep,
    property_code: Annotated[str, Query(min_length=1, max_length=64)],
    date_from: Annotated[date, Query()],
    date_to: Annotated[date, Query()],
    classification: Annotated[GscUrlClassification | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
    sort_by: Annotated[GscPageSortField, Query()] = "clicks",
    sort_dir: Annotated[SortDirection, Query()] = "desc",
    q: Annotated[str | None, Query(max_length=255)] = None,
) -> GscPageObservationPageResponse:
    """Inspect page-level GSC observations and URL attribution classification."""
    try:
        result = await service.list_pages(
            property_code=property_code,
            date_from=date_from,
            date_to=date_to,
            classification=classification,
            page=page,
            page_size=page_size,
            sort_by=sort_by,
            sort_dir=sort_dir,
            q=q,
        )
    except GscNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except GscValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc

    return GscPageObservationPageResponse(
        items=[
            GscPageObservationRowResponse(
                raw_page_url=item.raw_page_url,
                normalized_path=item.normalized_path,
                classification=item.classification,
                match_kind=item.match_kind,
                source_product_id=item.source_product_id,
                canonical_product_id=item.canonical_product_id,
                canonical_title=item.canonical_title,
                sku=item.sku,
                language_code=item.language_code,
                provenance=item.provenance,
                rule=item.rule,
                explanation=item.explanation,
                clicks=item.clicks,
                impressions=item.impressions,
                ctr=item.ctr,
                avg_position=item.avg_position,
                observation_rows=item.observation_rows,
            )
            for item in result.items
        ],
        total=result.total,
        page=result.page,
        page_size=result.page_size,
        total_pages=result.total_pages,
    )


@router.get("/imports", response_model=list[GscImportRunResponse])
async def list_gsc_imports(
    service: GscQueryServiceDep,
    property_code: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[GscImportRunResponse]:
    """List recent GSC import runs and quality metadata."""
    runs = await service.list_import_runs(property_code=property_code, limit=limit)
    return [
        GscImportRunResponse(
            id=r.id,
            property_code=r.property_code,
            display_name=r.display_name,
            report_definition=r.report_definition,
            fixture_name=r.fixture_name,
            date_start=r.date_start,
            date_end=r.date_end,
            search_type=r.search_type,
            data_state=r.data_state,
            status=r.status,
            records_total=r.records_total,
            records_created=r.records_created,
            records_updated=r.records_updated,
            records_unchanged=r.records_unchanged,
            records_removed=r.records_removed,
            quality_metadata=r.quality_metadata,
            error_summary=r.error_summary,
            started_at=r.started_at,
            finished_at=r.finished_at,
        )
        for r in runs
    ]
