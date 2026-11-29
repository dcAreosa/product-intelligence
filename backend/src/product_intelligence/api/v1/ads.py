"""Read-only HTTP API endpoints for Google Ads ingestion verification and inspection."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel

from product_intelligence.api.dependencies import AdsQueryServiceDep
from product_intelligence.application.ads_queries import (
    AdsProductSortField,
    AdsSortDirection,
)
from product_intelligence.domain.ads import (
    AdsItemIdStrategy,
    AdsLifecycleStatus,
    AdsMatchStatus,
    AdsNotFoundError,
    AdsReportType,
    AdsSourceKind,
    AdsValidationError,
)
from product_intelligence.domain.products import IngestionStatus

router = APIRouter(prefix="/ads", tags=["ads"])


class AdsAccountResponse(BaseModel):
    """Configured Google Ads account overview."""

    account_code: str
    customer_id: str
    display_name: str
    currency_code: str
    time_zone: str
    eligible_source_codes: list[str]
    merchant_ids: list[str]
    item_id_strategy: AdsItemIdStrategy
    source_kind: AdsSourceKind
    lifecycle_status: AdsLifecycleStatus
    is_preferred: bool
    config_version: int
    last_import_status: IngestionStatus | None
    last_import_at: datetime | None
    campaign_fact_rows: int
    product_fact_rows: int


class AdsImportRunResponse(BaseModel):
    """Google Ads import run provenance, reconciliation, and quality metadata."""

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


class AdsChannelTotalsResponse(BaseModel):
    """Aggregated campaign metrics per advertising channel type."""

    advertising_channel_type: str
    observation_rows: int
    impressions: int
    clicks: int
    cost_micros: int
    cost_eur: Decimal
    ctr: float | None
    cpc_eur: float | None
    conversions: Decimal
    conversions_value: Decimal
    roas: float | None


class AdsMarketCoverageResponse(BaseModel):
    """Identity coverage slice grouped by normalized product language and market label."""

    product_language: str
    product_feed_label: str
    observation_rows: int
    clicks: int
    matched_clicks: int
    matched_click_share: float | None
    cost_eur: Decimal
    matched_cost_eur: Decimal
    matched_cost_share: float | None
    conversions_value: Decimal
    matched_conversions_value: Decimal
    matched_conversions_value_share: float | None


class AdsIdentityCoverageResponse(BaseModel):
    """Catalog SKU attribution quality metrics."""

    distinct_product_item_ids: int
    exact_matched_ids: int
    ambiguous_ids: int
    ambiguous_skus: list[str]
    unmatched_ids: int
    blank_identifier_rows: int
    total_clicks: int
    matched_clicks: int
    matched_click_share: float | None
    total_cost_micros: int
    total_cost_eur: Decimal
    matched_cost_micros: int
    matched_cost_eur: Decimal
    matched_cost_share: float | None
    total_conversions_value: Decimal
    matched_conversions_value: Decimal
    matched_conversions_value_share: float | None
    by_language_market: list[AdsMarketCoverageResponse]


class AdsSummaryResponse(BaseModel):
    """Read-only Google Ads summary combining campaign totals, product totals, and quality."""

    account_code: str
    customer_id: str
    display_name: str
    currency_code: str
    date_from: date
    date_to: date
    available_campaign_date_min: date | None
    available_campaign_date_max: date | None
    available_product_date_min: date | None
    available_product_date_max: date | None
    campaign_rows: int
    campaign_impressions: int
    campaign_clicks: int
    campaign_cost_micros: int
    campaign_cost_eur: Decimal
    campaign_ctr: float | None
    campaign_cpc_eur: float | None
    campaign_conversions: Decimal
    campaign_conversions_value: Decimal
    campaign_roas: float | None
    channel_breakdown: list[AdsChannelTotalsResponse]
    product_rows: int
    product_impressions: int
    product_clicks: int
    product_cost_micros: int
    product_cost_eur: Decimal
    product_conversions: Decimal
    product_conversions_value: Decimal
    non_search_campaign_cost_eur: Decimal
    product_cost_share_of_non_search: float | None
    residual_campaign_cost_eur: Decimal
    identity_coverage: AdsIdentityCoverageResponse
    limitations: list[str]


class AdsCampaignPerformanceRowResponse(BaseModel):
    """Campaign performance totals within the queried date range."""

    campaign_id: str
    campaign_name: str
    campaign_status: str
    advertising_channel_type: str
    observation_rows: int
    impressions: int
    clicks: int
    cost_micros: int
    cost_eur: Decimal
    ctr: float | None
    cpc_eur: float | None
    conversions: Decimal
    conversions_value: Decimal
    roas: float | None


class AdsProductObservationRowResponse(BaseModel):
    """Aggregated product-level Google Ads observation with deterministic SKU match status."""

    merchant_id: str
    product_item_id: str
    raw_product_item_id: str | None
    normalized_sku: str | None
    product_language: str
    raw_product_language: str | None
    product_feed_label: str
    raw_feed_label: str | None
    match_status: AdsMatchStatus
    matched_source_code: str | None
    source_product_id: int | None
    canonical_product_id: int | None
    canonical_title: str | None
    identity_provenance: str | None
    explanation: str
    observation_rows: int
    impressions: int
    clicks: int
    cost_micros: int
    cost_eur: Decimal
    ctr: float | None
    cpc_eur: float | None
    conversions: Decimal
    conversions_value: Decimal
    roas: float | None


class AdsProductObservationPageResponse(BaseModel):
    """Paginated product-level Google Ads observations."""

    items: list[AdsProductObservationRowResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


@router.get("/accounts", response_model=list[AdsAccountResponse])
async def list_ads_accounts(service: AdsQueryServiceDep) -> list[AdsAccountResponse]:
    """List registered Google Ads accounts and latest import status."""
    accounts = await service.list_accounts()
    return [
        AdsAccountResponse(
            account_code=a.account_code,
            customer_id=a.customer_id,
            display_name=a.display_name,
            currency_code=a.currency_code,
            time_zone=a.time_zone,
            eligible_source_codes=list(a.eligible_source_codes),
            merchant_ids=list(a.merchant_ids),
            item_id_strategy=a.item_id_strategy,
            source_kind=a.source_kind,
            lifecycle_status=a.lifecycle_status,
            is_preferred=a.is_preferred,
            config_version=a.config_version,
            last_import_status=a.last_import_status,
            last_import_at=a.last_import_at,
            campaign_fact_rows=a.campaign_fact_rows,
            product_fact_rows=a.product_fact_rows,
        )
        for a in accounts
    ]


@router.get("/imports", response_model=list[AdsImportRunResponse])
async def list_ads_imports(
    service: AdsQueryServiceDep,
    account_code: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[AdsImportRunResponse]:
    """List Google Ads import run history and quality metadata."""
    try:
        runs = await service.list_import_runs(account_code=account_code, limit=limit)
    except AdsValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    return [
        AdsImportRunResponse(
            id=r.id,
            account_code=r.account_code,
            display_name=r.display_name,
            report_type=r.report_type,
            report_definition=r.report_definition,
            date_start=r.date_start,
            date_end=r.date_end,
            currency_code=r.currency_code,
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


@router.get("/summary", response_model=AdsSummaryResponse)
async def get_ads_summary(
    service: AdsQueryServiceDep,
    account_code: Annotated[str, Query(min_length=1, max_length=64)],
    date_from: Annotated[date, Query()],
    date_to: Annotated[date, Query()],
) -> AdsSummaryResponse:
    """Inspect Google Ads campaign totals, product totals, date ranges, and identity coverage."""
    try:
        summary = await service.get_summary(
            account_code=account_code,
            date_from=date_from,
            date_to=date_to,
        )
    except AdsNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except AdsValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc

    cov = summary.identity_coverage
    return AdsSummaryResponse(
        account_code=summary.account_code,
        customer_id=summary.customer_id,
        display_name=summary.display_name,
        currency_code=summary.currency_code,
        date_from=summary.date_from,
        date_to=summary.date_to,
        available_campaign_date_min=summary.available_campaign_date_min,
        available_campaign_date_max=summary.available_campaign_date_max,
        available_product_date_min=summary.available_product_date_min,
        available_product_date_max=summary.available_product_date_max,
        campaign_rows=summary.campaign_rows,
        campaign_impressions=summary.campaign_impressions,
        campaign_clicks=summary.campaign_clicks,
        campaign_cost_micros=summary.campaign_cost_micros,
        campaign_cost_eur=summary.campaign_cost_eur,
        campaign_ctr=summary.campaign_ctr,
        campaign_cpc_eur=summary.campaign_cpc_eur,
        campaign_conversions=summary.campaign_conversions,
        campaign_conversions_value=summary.campaign_conversions_value,
        campaign_roas=summary.campaign_roas,
        channel_breakdown=[
            AdsChannelTotalsResponse(
                advertising_channel_type=c.advertising_channel_type,
                observation_rows=c.observation_rows,
                impressions=c.impressions,
                clicks=c.clicks,
                cost_micros=c.cost_micros,
                cost_eur=c.cost_eur,
                ctr=c.ctr,
                cpc_eur=c.cpc_eur,
                conversions=c.conversions,
                conversions_value=c.conversions_value,
                roas=c.roas,
            )
            for c in summary.channel_breakdown
        ],
        product_rows=summary.product_rows,
        product_impressions=summary.product_impressions,
        product_clicks=summary.product_clicks,
        product_cost_micros=summary.product_cost_micros,
        product_cost_eur=summary.product_cost_eur,
        product_conversions=summary.product_conversions,
        product_conversions_value=summary.product_conversions_value,
        non_search_campaign_cost_eur=summary.non_search_campaign_cost_eur,
        product_cost_share_of_non_search=summary.product_cost_share_of_non_search,
        residual_campaign_cost_eur=max(
            Decimal("0.000000"), summary.campaign_cost_eur - summary.product_cost_eur
        ),
        identity_coverage=AdsIdentityCoverageResponse(
            distinct_product_item_ids=cov.distinct_product_item_ids,
            exact_matched_ids=cov.exact_matched_ids,
            ambiguous_ids=cov.ambiguous_ids,
            ambiguous_skus=list(cov.ambiguous_skus),
            unmatched_ids=cov.unmatched_ids,
            blank_identifier_rows=cov.blank_identifier_rows,
            total_clicks=cov.total_clicks,
            matched_clicks=cov.matched_clicks,
            matched_click_share=cov.matched_click_share,
            total_cost_micros=cov.total_cost_micros,
            total_cost_eur=cov.total_cost_eur,
            matched_cost_micros=cov.matched_cost_micros,
            matched_cost_eur=cov.matched_cost_eur,
            matched_cost_share=cov.matched_cost_share,
            total_conversions_value=cov.total_conversions_value,
            matched_conversions_value=cov.matched_conversions_value,
            matched_conversions_value_share=cov.matched_conversions_value_share,
            by_language_market=[
                AdsMarketCoverageResponse(
                    product_language=m.product_language,
                    product_feed_label=m.product_feed_label,
                    observation_rows=m.observation_rows,
                    clicks=m.clicks,
                    matched_clicks=m.matched_clicks,
                    matched_click_share=m.matched_click_share,
                    cost_eur=m.cost_eur,
                    matched_cost_eur=m.matched_cost_eur,
                    matched_cost_share=m.matched_cost_share,
                    conversions_value=m.conversions_value,
                    matched_conversions_value=m.matched_conversions_value,
                    matched_conversions_value_share=m.matched_conversions_value_share,
                )
                for m in cov.by_language_market
            ],
        ),
        limitations=list(summary.limitations),
    )


@router.get("/campaigns", response_model=list[AdsCampaignPerformanceRowResponse])
async def list_ads_campaigns(
    service: AdsQueryServiceDep,
    account_code: Annotated[str, Query(min_length=1, max_length=64)],
    date_from: Annotated[date, Query()],
    date_to: Annotated[date, Query()],
) -> list[AdsCampaignPerformanceRowResponse]:
    """List campaign-level Google Ads totals for the queried window."""
    try:
        rows = await service.list_campaigns(
            account_code=account_code,
            date_from=date_from,
            date_to=date_to,
        )
    except AdsNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except AdsValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc

    return [
        AdsCampaignPerformanceRowResponse(
            campaign_id=r.campaign_id,
            campaign_name=r.campaign_name,
            campaign_status=r.campaign_status,
            advertising_channel_type=r.advertising_channel_type,
            observation_rows=r.observation_rows,
            impressions=r.impressions,
            clicks=r.clicks,
            cost_micros=r.cost_micros,
            cost_eur=r.cost_eur,
            ctr=r.ctr,
            cpc_eur=r.cpc_eur,
            conversions=r.conversions,
            conversions_value=r.conversions_value,
            roas=r.roas,
        )
        for r in rows
    ]


@router.get("/products", response_model=AdsProductObservationPageResponse)
async def list_ads_products(
    service: AdsQueryServiceDep,
    account_code: Annotated[str, Query(min_length=1, max_length=64)],
    date_from: Annotated[date, Query()],
    date_to: Annotated[date, Query()],
    match_status: Annotated[AdsMatchStatus | None, Query()] = None,
    product_language: Annotated[str | None, Query(max_length=128)] = None,
    product_feed_label: Annotated[str | None, Query(max_length=64)] = None,
    q: Annotated[str | None, Query(max_length=128)] = None,
    sort_by: Annotated[AdsProductSortField, Query()] = "cost",
    sort_dir: Annotated[AdsSortDirection, Query()] = "desc",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> AdsProductObservationPageResponse:
    """List paginated product-level Google Ads observations with SKU identity resolution."""
    try:
        result = await service.list_products(
            account_code=account_code,
            date_from=date_from,
            date_to=date_to,
            match_status=match_status,
            product_language=product_language,
            product_feed_label=product_feed_label,
            q=q,
            sort_by=sort_by,
            sort_dir=sort_dir,
            page=page,
            page_size=page_size,
        )
    except AdsNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except AdsValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc

    return AdsProductObservationPageResponse(
        items=[
            AdsProductObservationRowResponse(
                merchant_id=item.merchant_id,
                product_item_id=item.product_item_id,
                raw_product_item_id=item.raw_product_item_id,
                normalized_sku=item.normalized_sku,
                product_language=item.product_language,
                raw_product_language=item.raw_product_language,
                product_feed_label=item.product_feed_label,
                raw_feed_label=item.raw_feed_label,
                match_status=item.match_status,
                matched_source_code=item.matched_source_code,
                source_product_id=item.source_product_id,
                canonical_product_id=item.canonical_product_id,
                canonical_title=item.canonical_title,
                identity_provenance=item.identity_provenance,
                explanation=item.explanation,
                observation_rows=item.observation_rows,
                impressions=item.impressions,
                clicks=item.clicks,
                cost_micros=item.cost_micros,
                cost_eur=item.cost_eur,
                ctr=item.ctr,
                cpc_eur=item.cpc_eur,
                conversions=item.conversions,
                conversions_value=item.conversions_value,
                roas=item.roas,
            )
            for item in result.items
        ],
        total=result.total,
        page=result.page,
        page_size=result.page_size,
        total_pages=result.total_pages,
    )
