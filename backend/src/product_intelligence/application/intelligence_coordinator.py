"""Application-layer cross-source coordinator for Unified Product Intelligence."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from product_intelligence.domain.ads import (
    compute_cpc_decimal,
    compute_roas,
    micros_to_currency_decimal,
)
from product_intelligence.domain.ads import (
    compute_ctr as compute_ads_ctr,
)
from product_intelligence.domain.comparison import (
    METRIC_REGISTRY_BY_ID,
    PERCENTILE_CONVENTION_NOTE,
    ComparisonDelta,
    WindowCoverageReport,
    build_window_coverage_report,
    compute_period_metric_deltas,
    compute_previous_period,
    compute_reference_metric_deltas,
)
from product_intelligence.domain.explorer_filters import (
    AssortmentScope,
    ExplorerMetricFilter,
    matches_assortment_scope,
    matches_explorer_filters,
)
from product_intelligence.domain.gsc import compute_ctr, compute_weighted_position
from product_intelligence.domain.intelligence import (
    CohortComparisonResult,
    CohortFilterCriteria,
    CohortKind,
    CohortSelectionSummary,
    ComparedProductEntry,
    ComparisonPeriodSliceMetrics,
    ComparisonProductTarget,
    IntelligenceContext,
    IntelligenceQueryRepository,
    PeriodComparedProductEntry,
    PeriodComparisonResult,
    ProductComparisonResult,
    SourceAvailabilityState,
    SourceAvailabilityStatus,
    UnifiedProductDetail,
    UnifiedProductListItem,
    UnifiedProductListPage,
    UnifiedProductPerformance,
)
from product_intelligence.domain.intelligence_calculations import (
    AdsSpAgg,
    Ga4SpAgg,
    GscSpAgg,
    TargetCommercialInput,
    assemble_target_period_slice,
    build_analytical_quality_metadata,
    compute_cohort_analysis,
)
from product_intelligence.domain.intelligence_ports import (
    AdsIntelligenceReader,
    AnalyticalReadContext,
    AnalyticalReadScopeProvider,
    CatalogIntelligenceReader,
    ExplorerCatalogProduct,
    Ga4IntelligenceReader,
    GscIntelligenceReader,
    ResolvedComparisonTarget,
    SourceSystemInfo,
)
from product_intelligence.domain.quality import (
    AdsQualityStats,
    AnalyticalQualityMetadata,
    Ga4QualityStats,
    SourceFreshnessInput,
)


@dataclass(slots=True)
class _ComparisonSliceOutput:
    gsc_property_code: str | None
    ga4_property_code: str | None
    window_coverage: WindowCoverageReport
    per_target_slices: list[ComparisonPeriodSliceMetrics]
    quality: AnalyticalQualityMetadata
    gsc_prop_status: SourceAvailabilityStatus
    ga4_prop_status: SourceAvailabilityStatus
    property_has_purchase_inst: bool
    source_gsc_by_sp: dict[int, GscSpAgg] | None = None
    source_gsc_ambiguous_sp_ids: set[int] | None = None
    source_ga4_by_sp: dict[int, Ga4SpAgg] | None = None
    source_ga4_ambiguous_sp_ids: set[int] | None = None
    ga4_currency_code: str | None = None
    ads_account_code: str | None = None
    ads_prop_status: SourceAvailabilityStatus | None = None
    source_ads_by_sp: dict[int, AdsSpAgg] | None = None
    source_ads_ambiguous_sp_ids: set[int] | None = None
    ads_currency_code: str | None = None


def _extract_explorer_row_metrics(
    *,
    row: ExplorerCatalogProduct,
    gsc_m: GscSpAgg | None,
    ga4_m: Ga4SpAgg | None,
    ga4_is_ambig: bool,
    ga4_qstats: Ga4QualityStats,
    ads_m: AdsSpAgg | None,
    ads_is_ambig: bool,
    ads_qstats: AdsQualityStats,
) -> dict[str, Decimal | int | float | None]:
    """Compute canonical numeric metric values for one product row, preserving withholding."""
    g_clicks = gsc_m.clicks if gsc_m is not None else None
    g_impr = gsc_m.impressions if gsc_m is not None else None
    g_ctr = compute_ctr(g_clicks, g_impr) if g_clicks is not None and g_impr is not None else None
    g_pos = (
        compute_weighted_position(gsc_m.pos_sum, g_impr)
        if gsc_m is not None and g_impr is not None
        else None
    )

    row_ga4_currency_ok = (
        ga4_qstats.currency_code is None or ga4_qstats.currency_code.upper() == row.currency.upper()
    )
    if ga4_is_ambig or ga4_m is None:
        ga4_viewed: int | None = None
        ga4_atc: int | None = None
        ga4_purchased: int | None = None
        ga4_revenue: Decimal | None = None
    else:
        ga4_viewed = ga4_m.viewed
        ga4_atc = ga4_m.atc
        ga4_purchased = ga4_m.purchased if ga4_qstats.has_purchase_inst else None
        ga4_revenue = (
            ga4_m.revenue if (ga4_qstats.has_purchase_inst and row_ga4_currency_ok) else None
        )

    row_ads_currency_ok = (
        ads_qstats.currency_code is None or ads_qstats.currency_code.upper() == row.currency.upper()
    )
    if ads_is_ambig or ads_m is None:
        ad_impr: int | None = None
        ad_clicks: int | None = None
        ad_cost: Decimal | None = None
        ad_conv: Decimal | None = None
        ad_conv_val: Decimal | None = None
        ad_ctr: float | None = None
        ad_cpc: float | None = None
        ad_roas: float | None = None
    else:
        ad_impr = ads_m.impressions
        ad_clicks = ads_m.clicks
        ad_conv = ads_m.conversions
        ad_ctr = compute_ads_ctr(ads_m.clicks, ads_m.impressions)
        if row_ads_currency_ok:
            ad_cost = micros_to_currency_decimal(ads_m.cost_micros)
            ad_conv_val = ads_m.conversion_value
            ad_cpc = compute_cpc_decimal(ads_m.cost_micros, ads_m.clicks)
            ad_roas = compute_roas(ads_m.conversion_value, ads_m.cost_micros)
        else:
            ad_cost = None
            ad_conv_val = None
            ad_cpc = None
            ad_roas = None

    return {
        "woo_price": row.price_amount,
        "woo_stock_quantity": row.stock_quantity,
        "gsc_clicks": g_clicks,
        "gsc_impressions": g_impr,
        "gsc_ctr": g_ctr,
        "gsc_avg_position": g_pos,
        "ga4_items_viewed": ga4_viewed,
        "ga4_items_added_to_cart": ga4_atc,
        "ga4_items_purchased": ga4_purchased,
        "ga4_item_revenue": ga4_revenue,
        "ads_impressions": ad_impr,
        "ads_clicks": ad_clicks,
        "ads_cost": ad_cost,
        "ads_conversions": ad_conv,
        "ads_conversion_value": ad_conv_val,
        "ads_ctr": ad_ctr,
        "ads_cpc": ad_cpc,
        "ads_roas": ad_roas,
    }


_SORT_FIELD_TO_METRIC_ID: dict[str, str] = {
    "price": "woo_price",
    "stock_quantity": "woo_stock_quantity",
    "gsc_clicks": "gsc_clicks",
    "gsc_impressions": "gsc_impressions",
    "gsc_ctr": "gsc_ctr",
    "gsc_position": "gsc_avg_position",
    "ga4_items_viewed": "ga4_items_viewed",
    "ga4_items_added_to_cart": "ga4_items_added_to_cart",
    "ga4_items_purchased": "ga4_items_purchased",
    "ga4_item_revenue": "ga4_item_revenue",
    "ads_impressions": "ads_impressions",
    "ads_cost": "ads_cost",
    "ads_clicks": "ads_clicks",
    "ads_conversions": "ads_conversions",
    "ads_conversion_value": "ads_conversion_value",
    "ads_roas": "ads_roas",
    "ads_cpc": "ads_cpc",
    "ads_ctr": "ads_ctr",
}


def _sort_explorer_candidates(
    *,
    candidates: list[tuple[ExplorerCatalogProduct, dict[str, Decimal | int | float | None]]],
    sort_by: str,
    sort_dir: str,
) -> list[ExplorerCatalogProduct]:
    """Deterministically sort Explorer rows with missing/null values ALWAYS last in asc & desc."""
    reverse = sort_dir == "desc"
    if sort_by == "title":
        ordered = sorted(candidates, key=lambda pair: pair[0].sp_id)
        ordered.sort(key=lambda pair: pair[0].canonical_title.lower(), reverse=reverse)
        return [pair[0] for pair in ordered]

    metric_id = _SORT_FIELD_TO_METRIC_ID.get(sort_by, "gsc_clicks")
    present: list[tuple[Decimal, int, ExplorerCatalogProduct]] = []
    missing: list[tuple[int, ExplorerCatalogProduct]] = []
    for row, metrics in candidates:
        val = metrics.get(metric_id)
        if val is None:
            missing.append((row.sp_id, row))
        else:
            dec_val = (
                val
                if isinstance(val, Decimal)
                else (Decimal(val) if isinstance(val, int) else Decimal(str(val)))
            )
            present.append((dec_val, row.sp_id, row))

    # Stable Timsort: ascending sp_id tie-breaker, then directed primary metric value.
    present.sort(key=lambda item: item[1])
    present.sort(key=lambda item: item[0], reverse=reverse)
    missing.sort(key=lambda item: item[0])
    return [item[2] for item in present] + [item[1] for item in missing]


def _assemble_explorer_item(
    *,
    row: ExplorerCatalogProduct,
    src: SourceSystemInfo,
    confirmed_member_count: int,
    gsc_m: GscSpAgg | None,
    gsc_avail: SourceAvailabilityStatus,
    ga4_m: Ga4SpAgg | None,
    ga4_is_ambig: bool,
    ga4_avail: SourceAvailabilityStatus,
    ga4_qstats: Ga4QualityStats,
    ads_m: AdsSpAgg | None,
    ads_is_ambig: bool,
    ads_avail: SourceAvailabilityStatus,
    ads_qstats: AdsQualityStats,
) -> UnifiedProductListItem:
    g_clicks = gsc_m.clicks if gsc_m is not None else None
    g_impr = gsc_m.impressions if gsc_m is not None else None
    g_pos_sum = gsc_m.pos_sum if gsc_m is not None else Decimal("0")
    g_ctr = compute_ctr(g_clicks, g_impr) if g_clicks is not None and g_impr is not None else None
    g_pos = compute_weighted_position(g_pos_sum, g_impr) if g_impr is not None else None
    item_gsc_state: SourceAvailabilityState = (
        "matched_available"
        if gsc_m is not None
        else (
            "no_observations_in_window"
            if gsc_avail.state in {"matched_available", "observations_unmatched"}
            else gsc_avail.state
        )
    )

    row_ga4_currency_ok = (
        ga4_qstats.currency_code is None or ga4_qstats.currency_code.upper() == row.currency.upper()
    )
    if ga4_is_ambig:
        item_ga4_state: SourceAvailabilityState = "observations_unmatched"
        ga4_viewed: int | None = None
        ga4_atc: int | None = None
        ga4_purchased: int | None = None
        ga4_revenue: Decimal | None = None
    elif ga4_m is not None:
        item_ga4_state = "matched_available"
        ga4_viewed = ga4_m.viewed
        ga4_atc = ga4_m.atc
        ga4_purchased = ga4_m.purchased if ga4_qstats.has_purchase_inst else None
        ga4_revenue = (
            ga4_m.revenue if (ga4_qstats.has_purchase_inst and row_ga4_currency_ok) else None
        )
    else:
        item_ga4_state = (
            "no_observations_in_window"
            if ga4_avail.state in {"matched_available", "observations_unmatched"}
            else ga4_avail.state
        )
        ga4_viewed = None
        ga4_atc = None
        ga4_purchased = None
        ga4_revenue = None

    row_ads_currency_ok = (
        ads_qstats.currency_code is None or ads_qstats.currency_code.upper() == row.currency.upper()
    )
    if ads_is_ambig:
        item_ads_state: SourceAvailabilityState = "observations_unmatched"
        ad_impr: int | None = None
        ad_clicks: int | None = None
        ad_cost: Decimal | None = None
        ad_conv: Decimal | None = None
        ad_conv_val: Decimal | None = None
        ad_ctr: float | None = None
        ad_cpc: float | None = None
        ad_roas: float | None = None
    elif ads_m is not None:
        item_ads_state = "matched_available"
        ad_impr = ads_m.impressions
        ad_clicks = ads_m.clicks
        ad_conv = ads_m.conversions
        ad_ctr = compute_ads_ctr(ads_m.clicks, ads_m.impressions)
        if row_ads_currency_ok:
            ad_cost = micros_to_currency_decimal(ads_m.cost_micros)
            ad_conv_val = ads_m.conversion_value
            ad_cpc = compute_cpc_decimal(ads_m.cost_micros, ads_m.clicks)
            ad_roas = compute_roas(ads_m.conversion_value, ads_m.cost_micros)
        else:
            ad_cost = None
            ad_conv_val = None
            ad_cpc = None
            ad_roas = None
    else:
        item_ads_state = (
            "no_observations_in_window"
            if ads_avail.state in {"matched_available", "observations_unmatched"}
            else ads_avail.state
        )
        ad_impr = None
        ad_clicks = None
        ad_cost = None
        ad_conv = None
        ad_conv_val = None
        ad_ctr = None
        ad_cpc = None
        ad_roas = None

    return UnifiedProductListItem(
        canonical_product_id=row.canonical_product_id,
        canonical_title=row.canonical_title,
        canonical_slug=row.canonical_slug,
        confirmed_member_count=confirmed_member_count,
        source_product_id=row.sp_id,
        source_code=src.code,
        source_name=src.name,
        external_id=row.external_id,
        sku=row.sku,
        category_name=row.category_name,
        status=row.status,
        stock_status=row.stock_status,
        stock_quantity=row.stock_quantity,
        price_amount=row.price_amount,
        currency=row.currency,
        permalink=row.permalink,
        last_seen_at=row.last_seen_at,
        source_modified_at=row.source_modified_at,
        gsc_clicks=g_clicks,
        gsc_impressions=g_impr,
        gsc_ctr=g_ctr,
        gsc_avg_position=g_pos,
        gsc_availability=item_gsc_state,
        ga4_items_viewed=ga4_viewed,
        ga4_items_added_to_cart=ga4_atc,
        ga4_items_purchased=ga4_purchased,
        ga4_item_revenue=ga4_revenue,
        ga4_source_kind=ga4_avail.source_kind,
        ga4_availability=item_ga4_state,
        ads_impressions=ad_impr,
        ads_clicks=ad_clicks,
        ads_cost=ad_cost,
        ads_conversions=ad_conv,
        ads_conversion_value=ad_conv_val,
        ads_ctr=ad_ctr,
        ads_cpc=ad_cpc,
        ads_roas=ad_roas,
        ads_availability=item_ads_state,
        primary_image_url=row.primary_image_url,
        primary_thumbnail_url=row.primary_thumbnail_url,
        primary_image_alt=row.primary_image_alt,
        primary_image_external_id=row.primary_image_external_id,
    )


def _build_compared_entry(
    *,
    target: ResolvedComparisonTarget,
    current: ComparisonPeriodSliceMetrics,
    previous: ComparisonPeriodSliceMetrics | None,
    period_deltas: tuple[ComparisonDelta, ...],
    reference_deltas: tuple[ComparisonDelta, ...],
) -> ComparedProductEntry:
    return ComparedProductEntry(
        canonical_product_id=target.canonical_product_id,
        canonical_title=target.canonical_title,
        canonical_slug=target.canonical_slug,
        confirmed_member_count=target.confirmed_member_count,
        source_product_id=target.source_product_id,
        source_code=target.source_code,
        source_name=target.source_name,
        scope_kind=target.scope_kind,
        external_id=target.external_id,
        sku=target.sku,
        category_name=target.category_name,
        status=target.status,
        stock_status=target.stock_status,
        stock_quantity=target.stock_quantity,
        price_amount=target.price_amount,
        regular_price_amount=target.regular_price_amount,
        sale_price_amount=target.sale_price_amount,
        currency=target.currency,
        permalink=target.permalink,
        source_modified_at=target.source_modified_at,
        last_seen_at=target.last_seen_at,
        localized_url_count=target.localized_url_count,
        genuine_translation_languages=target.genuine_translation_languages,
        fallback_only_languages=target.fallback_only_languages,
        current=current,
        previous=previous,
        period_deltas=period_deltas,
        reference_deltas=reference_deltas,
        primary_image_url=target.primary_image_url,
        primary_thumbnail_url=target.primary_thumbnail_url,
        primary_image_alt=target.primary_image_alt,
        primary_image_external_id=target.primary_image_external_id,
    )


class UnifiedIntelligenceCoordinator(IntelligenceQueryRepository):
    """Coordinates read boundaries and pure domain math without importing SQLAlchemy."""

    def __init__(
        self,
        *,
        read_scope: AnalyticalReadScopeProvider,
        catalog_reader: CatalogIntelligenceReader,
        gsc_reader: GscIntelligenceReader,
        ga4_reader: Ga4IntelligenceReader,
        ads_reader: AdsIntelligenceReader,
    ) -> None:
        self._read_scope = read_scope
        self._catalog_reader = catalog_reader
        self._gsc_reader = gsc_reader
        self._ga4_reader = ga4_reader
        self._ads_reader = ads_reader

    async def get_context(self, *, source_code: str | None = None) -> IntelligenceContext:
        async with self._read_scope.open_readonly() as ctx:
            (
                sources,
                categories,
                category_options,
            ) = await self._catalog_reader.load_context_sources_and_categories(
                ctx, source_code=source_code
            )
            gsc_props = await self._gsc_reader.list_property_options(ctx, source_code=source_code)
            ga4_props = await self._ga4_reader.list_property_options(ctx, source_code=source_code)
            ads_accounts = await self._ads_reader.list_account_options(ctx, source_code=source_code)
            return IntelligenceContext(
                sources=sources,
                gsc_properties=gsc_props,
                ga4_properties=ga4_props,
                categories=categories,
                category_options=category_options,
                ads_accounts=ads_accounts,
            )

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
        async with self._read_scope.open_readonly() as ctx:
            src = await self._catalog_reader.load_source_system(ctx, source_code=source_code)
            sp_rows = await self._catalog_reader.list_filtered_source_products(
                ctx,
                source_system_id=src.id,
                source_code=source_code,
                q=q,
                category=category,
                external_category_id=external_category_id,
                status=status,
                stock_status=stock_status,
            )

            gsc_res = await self._gsc_reader.aggregate_for_source(
                ctx,
                source_code=source_code,
                gsc_property_code=gsc_property_code,
                date_from=date_from,
                date_to=date_to,
            )
            ga4_res = await self._ga4_reader.aggregate_for_source(
                ctx,
                source_code=source_code,
                ga4_property_code=ga4_property_code,
                date_from=date_from,
                date_to=date_to,
            )
            ads_res = await self._ads_reader.aggregate_for_source(
                ctx,
                source_code=source_code,
                ads_account_code=ads_account_code,
                date_from=date_from,
                date_to=date_to,
            )

            filtered_candidates: list[
                tuple[ExplorerCatalogProduct, dict[str, Decimal | int | float | None]]
            ] = []
            for r in sp_rows:
                gsc_m = gsc_res.by_sp.get(r.sp_id)
                ga4_is_ambig = r.sp_id in ga4_res.ambiguous_sp_ids
                ga4_m = None if ga4_is_ambig else ga4_res.by_sp.get(r.sp_id)
                ads_is_ambig = r.sp_id in ads_res.ambiguous_sp_ids
                ads_m = None if ads_is_ambig else ads_res.by_sp.get(r.sp_id)

                if not matches_assortment_scope(
                    assortment_scope=assortment_scope,
                    stock_status=r.stock_status,
                    has_gsc_observation=gsc_m is not None,
                    has_ga4_observation=ga4_m is not None,
                    has_ads_observation=ads_m is not None,
                ):
                    continue

                row_metrics = _extract_explorer_row_metrics(
                    row=r,
                    gsc_m=gsc_m,
                    ga4_m=ga4_m,
                    ga4_is_ambig=ga4_is_ambig,
                    ga4_qstats=ga4_res.quality_stats,
                    ads_m=ads_m,
                    ads_is_ambig=ads_is_ambig,
                    ads_qstats=ads_res.quality_stats,
                )
                if metric_filters and not matches_explorer_filters(
                    metric_values=row_metrics,
                    filters=metric_filters,
                ):
                    continue
                filtered_candidates.append((r, row_metrics))

            ordered_rows = _sort_explorer_candidates(
                candidates=filtered_candidates,
                sort_by=sort_by,
                sort_dir=sort_dir,
            )

            total = len(ordered_rows)
            total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1
            offset = (page - 1) * page_size
            page_rows = ordered_rows[offset : offset + page_size]

            page_cids = list({r.canonical_product_id for r in page_rows})
            member_counts = await self._catalog_reader.load_canonical_member_counts(
                ctx, canonical_ids=page_cids
            )

            items = tuple(
                _assemble_explorer_item(
                    row=r,
                    src=src,
                    confirmed_member_count=member_counts.get(r.canonical_product_id, 1),
                    gsc_m=gsc_res.by_sp.get(r.sp_id),
                    gsc_avail=gsc_res.availability,
                    ga4_m=ga4_res.by_sp.get(r.sp_id),
                    ga4_is_ambig=r.sp_id in ga4_res.ambiguous_sp_ids,
                    ga4_avail=ga4_res.availability,
                    ga4_qstats=ga4_res.quality_stats,
                    ads_m=ads_res.by_sp.get(r.sp_id),
                    ads_is_ambig=r.sp_id in ads_res.ambiguous_sp_ids,
                    ads_avail=ads_res.availability,
                    ads_qstats=ads_res.quality_stats,
                )
                for r in page_rows
            )

            freshness_meta = await self._catalog_reader.load_source_freshness_meta(
                ctx,
                source_system_id=src.id,
                default_currency=items[0].currency if items else "EUR",
            )
            quality = build_analytical_quality_metadata(
                freshness_meta=freshness_meta,
                gsc_avail=gsc_res.availability,
                ga4_avail=ga4_res.availability,
                gsc_qstats=gsc_res.quality_stats,
                ga4_qstats=ga4_res.quality_stats,
                date_to=date_to,
                ads_avail=ads_res.availability,
                ads_qstats=ads_res.quality_stats,
            )

            return UnifiedProductListPage(
                items=items,
                total=total,
                page=page,
                page_size=page_size,
                total_pages=total_pages,
                source_code=source_code,
                gsc_availability=gsc_res.availability,
                ga4_availability=ga4_res.availability,
                quality=quality,
                ads_availability=ads_res.availability,
            )

    async def get_product_detail(
        self,
        *,
        canonical_product_id: int,
        source_code: str,
    ) -> UnifiedProductDetail:
        async with self._read_scope.open_readonly() as ctx:
            return await self._catalog_reader.get_product_detail(
                ctx,
                canonical_product_id=canonical_product_id,
                source_code=source_code,
            )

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
        async with self._read_scope.open_readonly() as ctx:
            scope = await self._catalog_reader.resolve_product_performance_scope(
                ctx,
                canonical_product_id=canonical_product_id,
                source_code=source_code,
                source_product_id=source_product_id,
            )
            gsc_res = await self._gsc_reader.get_product_detail_performance(
                ctx,
                source_code=source_code,
                target_sp_ids=scope.target_sp_ids,
                gsc_property_code=gsc_property_code,
                date_from=date_from,
                date_to=date_to,
            )
            ga4_res = await self._ga4_reader.get_product_detail_performance(
                ctx,
                source_code=source_code,
                target_sp_ids=scope.target_sp_ids,
                ga4_property_code=ga4_property_code,
                date_from=date_from,
                date_to=date_to,
                catalog_currency=scope.catalog_currency,
            )
            ads_res = await self._ads_reader.get_product_detail_performance(
                ctx,
                source_code=source_code,
                target_sp_ids=scope.target_sp_ids,
                ads_account_code=ads_account_code,
                date_from=date_from,
                date_to=date_to,
                catalog_currency=scope.catalog_currency,
            )
            freshness_meta = await self._catalog_reader.load_source_freshness_meta(
                ctx,
                source_system_id=scope.source_system_id,
                default_currency=scope.catalog_currency,
            )
            fallback_only_langs = sum(
                1 for row in gsc_res.performance.language_breakdown if row.is_fallback_only
            )
            quality = build_analytical_quality_metadata(
                freshness_meta=freshness_meta,
                gsc_avail=gsc_res.performance.availability,
                ga4_avail=ga4_res.performance.availability,
                gsc_qstats=gsc_res.quality_stats,
                ga4_qstats=ga4_res.quality_stats,
                date_to=date_to,
                fallback_only_lang_count=fallback_only_langs,
                ads_avail=ads_res.performance.availability,
                ads_qstats=ads_res.quality_stats,
            )
            return UnifiedProductPerformance(
                canonical_product_id=canonical_product_id,
                source_code=source_code,
                source_product_id=source_product_id,
                scope_kind=scope.scope_kind,
                date_from=date_from,
                date_to=date_to,
                gsc=gsc_res.performance,
                ga4=ga4_res.performance,
                quality=quality,
                ads=ads_res.performance,
            )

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
        async with self._read_scope.open_readonly() as ctx:
            src_sys, resolved_targets = await self._catalog_reader.resolve_comparison_targets(
                ctx, source_code=source_code, targets=targets
            )
            freshness_meta = await self._catalog_reader.load_source_freshness_meta(
                ctx,
                source_system_id=src_sys.id,
                default_currency=resolved_targets[0].currency,
            )
            cur_slice = await self._fetch_comparison_period_slice(
                ctx=ctx,
                source_code=source_code,
                resolved_targets=resolved_targets,
                freshness_meta=freshness_meta,
                gsc_property_code=gsc_property_code,
                ga4_property_code=ga4_property_code,
                date_from=date_from,
                date_to=date_to,
                metric_ids=metric_ids,
                ads_account_code=ads_account_code,
            )

            prev_slice: _ComparisonSliceOutput | None = None
            prev_from: date | None = None
            prev_to: date | None = None
            if include_previous_period:
                prev_from, prev_to = compute_previous_period(date_from, date_to)
                prev_slice = await self._fetch_comparison_period_slice(
                    ctx=ctx,
                    source_code=source_code,
                    resolved_targets=resolved_targets,
                    freshness_meta=freshness_meta,
                    gsc_property_code=gsc_property_code,
                    ga4_property_code=ga4_property_code,
                    date_from=prev_from,
                    date_to=prev_to,
                    metric_ids=metric_ids,
                    ads_account_code=ads_account_code,
                )

            ref_slice = cur_slice.per_target_slices[0]
            ref_currency = resolved_targets[0].currency
            entries: list[ComparedProductEntry] = []
            for idx, target in enumerate(resolved_targets):
                cur_metrics = cur_slice.per_target_slices[idx]
                prev_metrics = prev_slice.per_target_slices[idx] if prev_slice is not None else None
                period_deltas = (
                    compute_period_metric_deltas(
                        metric_ids=metric_ids,
                        previous_metrics=prev_metrics.metrics,
                        current_metrics=cur_metrics.metrics,
                        currency_compatible=(
                            prev_slice.quality.currency_compatible
                            and cur_slice.quality.currency_compatible
                        ),
                        ads_currency_compatible=(
                            prev_slice.quality.ads_currency_compatible
                            and cur_slice.quality.ads_currency_compatible
                        ),
                    )
                    if prev_metrics is not None and prev_slice is not None
                    else ()
                )
                ref_deltas = (
                    compute_reference_metric_deltas(
                        metric_ids=metric_ids,
                        baseline_metrics=ref_slice.metrics,
                        baseline_currency=ref_currency,
                        target_metrics=cur_metrics.metrics,
                        target_currency=target.currency,
                        ga4_currency_compatible=cur_slice.quality.currency_compatible,
                        ads_currency_compatible=cur_slice.quality.ads_currency_compatible,
                    )
                    if idx > 0
                    else ()
                )
                entries.append(
                    _build_compared_entry(
                        target=target,
                        current=cur_metrics,
                        previous=prev_metrics,
                        period_deltas=period_deltas,
                        reference_deltas=ref_deltas,
                    )
                )

            metric_defs = tuple(METRIC_REGISTRY_BY_ID[m_id] for m_id in metric_ids)
            return ProductComparisonResult(
                source_code=source_code,
                gsc_property_code=cur_slice.gsc_property_code,
                ga4_property_code=cur_slice.ga4_property_code,
                date_from=date_from,
                date_to=date_to,
                previous_date_from=prev_from,
                previous_date_to=prev_to,
                selected_metric_ids=metric_ids,
                metric_definitions=metric_defs,
                window_coverage=cur_slice.window_coverage,
                previous_window_coverage=prev_slice.window_coverage if prev_slice else None,
                products=tuple(entries),
                quality=cur_slice.quality,
                previous_quality=prev_slice.quality if prev_slice else None,
                ads_account_code=cur_slice.ads_account_code,
            )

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
        prev_from, prev_to = compute_previous_period(date_from, date_to)
        async with self._read_scope.open_readonly() as ctx:
            src_sys, resolved_targets = await self._catalog_reader.resolve_comparison_targets(
                ctx, source_code=source_code, targets=targets
            )
            freshness_meta = await self._catalog_reader.load_source_freshness_meta(
                ctx,
                source_system_id=src_sys.id,
                default_currency=resolved_targets[0].currency,
            )
            cur_slice = await self._fetch_comparison_period_slice(
                ctx=ctx,
                source_code=source_code,
                resolved_targets=resolved_targets,
                freshness_meta=freshness_meta,
                gsc_property_code=gsc_property_code,
                ga4_property_code=ga4_property_code,
                date_from=date_from,
                date_to=date_to,
                metric_ids=metric_ids,
                ads_account_code=ads_account_code,
            )
            prev_slice = await self._fetch_comparison_period_slice(
                ctx=ctx,
                source_code=source_code,
                resolved_targets=resolved_targets,
                freshness_meta=freshness_meta,
                gsc_property_code=gsc_property_code,
                ga4_property_code=ga4_property_code,
                date_from=prev_from,
                date_to=prev_to,
                metric_ids=metric_ids,
                ads_account_code=ads_account_code,
            )

            both_currency_ok = (
                cur_slice.quality.currency_compatible and prev_slice.quality.currency_compatible
            )
            both_ads_currency_ok = (
                cur_slice.quality.ads_currency_compatible
                and prev_slice.quality.ads_currency_compatible
            )
            entries = tuple(
                PeriodComparedProductEntry(
                    canonical_product_id=target.canonical_product_id,
                    canonical_title=target.canonical_title,
                    canonical_slug=target.canonical_slug,
                    confirmed_member_count=target.confirmed_member_count,
                    source_product_id=target.source_product_id,
                    source_code=target.source_code,
                    source_name=target.source_name,
                    scope_kind=target.scope_kind,
                    external_id=target.external_id,
                    sku=target.sku,
                    category_name=target.category_name,
                    status=target.status,
                    stock_status=target.stock_status,
                    stock_quantity=target.stock_quantity,
                    price_amount=target.price_amount,
                    currency=target.currency,
                    permalink=target.permalink,
                    source_modified_at=target.source_modified_at,
                    last_seen_at=target.last_seen_at,
                    genuine_translation_languages=target.genuine_translation_languages,
                    fallback_only_languages=target.fallback_only_languages,
                    current=cur_slice.per_target_slices[idx],
                    previous=prev_slice.per_target_slices[idx],
                    deltas=compute_period_metric_deltas(
                        metric_ids=metric_ids,
                        previous_metrics=prev_slice.per_target_slices[idx].metrics,
                        current_metrics=cur_slice.per_target_slices[idx].metrics,
                        currency_compatible=both_currency_ok,
                        ads_currency_compatible=both_ads_currency_ok,
                    ),
                )
                for idx, target in enumerate(resolved_targets)
            )

            metric_defs = tuple(METRIC_REGISTRY_BY_ID[m_id] for m_id in metric_ids)
            return PeriodComparisonResult(
                source_code=source_code,
                gsc_property_code=cur_slice.gsc_property_code,
                ga4_property_code=cur_slice.ga4_property_code,
                current_date_from=date_from,
                current_date_to=date_to,
                previous_date_from=prev_from,
                previous_date_to=prev_to,
                period_days=(date_to - date_from).days + 1,
                selected_metric_ids=metric_ids,
                metric_definitions=metric_defs,
                current_window_coverage=cur_slice.window_coverage,
                previous_window_coverage=prev_slice.window_coverage,
                products=entries,
                current_quality=cur_slice.quality,
                previous_quality=prev_slice.quality,
                ads_account_code=cur_slice.ads_account_code,
            )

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
        async with self._read_scope.open_readonly() as ctx:
            src_sys, resolved_targets = await self._catalog_reader.resolve_comparison_targets(
                ctx, source_code=source_code, targets=(target,)
            )
            t_res = resolved_targets[0]

            cohort_ctx = await self._catalog_reader.load_cohort_context_and_peers(
                ctx,
                source_system_id=src_sys.id,
                source_code=source_code,
                target_canonical_product_id=t_res.canonical_product_id,
                target_sp_id=t_res.representative_sp_id,
                cohort_type=cohort_type,
                cohort_targets=cohort_targets,
                filters=filters,
                exclude_target=exclude_target,
            )

            freshness_meta = await self._catalog_reader.load_source_freshness_meta(
                ctx,
                source_system_id=src_sys.id,
                default_currency=t_res.currency,
            )
            slice_out = await self._fetch_comparison_period_slice(
                ctx=ctx,
                source_code=source_code,
                resolved_targets=resolved_targets,
                freshness_meta=freshness_meta,
                gsc_property_code=gsc_property_code,
                ga4_property_code=ga4_property_code,
                date_from=date_from,
                date_to=date_to,
                metric_ids=metric_ids,
                collect_source_maps=True,
                ads_account_code=ads_account_code,
            )

            target_slice = slice_out.per_target_slices[0]
            target_entry = _build_compared_entry(
                target=t_res,
                current=target_slice,
                previous=None,
                period_deltas=(),
                reference_deltas=(),
            )

            gsc_by_sp = slice_out.source_gsc_by_sp or {}
            gsc_ambig_sp = slice_out.source_gsc_ambiguous_sp_ids or set()
            ga4_by_sp = slice_out.source_ga4_by_sp or {}
            ga4_ambig_sp = slice_out.source_ga4_ambiguous_sp_ids or set()
            ads_by_sp = slice_out.source_ads_by_sp or {}
            ads_ambig_sp = slice_out.source_ads_ambiguous_sp_ids or set()
            gsc_avail = slice_out.gsc_prop_status
            ga4_avail = slice_out.ga4_prop_status
            ads_avail = slice_out.ads_prop_status or SourceAvailabilityStatus(
                state="not_configured",
                source_kind=None,
                property_code=None,
                last_import_at=None,
                last_import_status=None,
                latest_data_date=None,
                note="Google Ads is not configured.",
            )

            coh_out = compute_cohort_analysis(
                peers=list(cohort_ctx.peers),
                target_currency=t_res.currency,
                target_slice=target_slice,
                metric_ids=metric_ids,
                gsc_avail=gsc_avail,
                ga4_avail=ga4_avail,
                ads_avail=ads_avail,
                gsc_by_sp=gsc_by_sp,
                gsc_ambig_sp=gsc_ambig_sp,
                ga4_by_sp=ga4_by_sp,
                ga4_ambig_sp=ga4_ambig_sp,
                ads_by_sp=ads_by_sp,
                ads_ambig_sp=ads_ambig_sp,
                has_purchase_inst=slice_out.property_has_purchase_inst,
                ga4_currency=slice_out.ga4_currency_code,
                slice_ga4_currency_ok=slice_out.quality.currency_compatible,
                ads_currency=slice_out.ads_currency_code,
                slice_ads_currency_ok=slice_out.quality.ads_currency_compatible,
                base_insufficient_reasons=slice_out.quality.insufficient_evidence_reasons,
            )

            selection_summary = CohortSelectionSummary(
                cohort_type=cohort_type,
                selected_category=cohort_ctx.selected_category,
                target_available_categories=cohort_ctx.target_available_categories,
                applied_filters=CohortFilterCriteria(
                    category_name=cohort_ctx.selected_category,
                    external_category_id=cohort_ctx.selected_external_category_id,
                    status=filters.status,
                    stock_status=filters.stock_status,
                    product_type=filters.product_type,
                    min_price=filters.min_price,
                    max_price=filters.max_price,
                    is_active=filters.is_active,
                    search=filters.search,
                ),
                exclude_target=exclude_target,
                target_excluded=cohort_ctx.target_excluded,
                eligible_before_exclusion_count=cohort_ctx.eligible_before_exclusion,
                eligible_cohort_size=len(cohort_ctx.peers),
                canonical_deduplicated_members_removed=cohort_ctx.deduplicated_members_removed,
                currency=t_res.currency,
                selected_external_category_id=cohort_ctx.selected_external_category_id,
                selected_category_slug=cohort_ctx.selected_category_slug,
                selected_category_is_authoritative_id=(
                    cohort_ctx.selected_category_is_authoritative_id
                ),
                target_available_category_options=cohort_ctx.target_available_category_options,
                category_membership_rule="exact_assigned",
                category_membership_note=(
                    "Exact assigned WooCommerce category membership (term_id match only; "
                    "descendant/sub-categories are included only when explicitly assigned "
                    "on the product payload)."
                    if cohort_ctx.selected_external_category_id is not None
                    else None
                ),
            )

            return CohortComparisonResult(
                source_code=source_code,
                gsc_property_code=slice_out.gsc_property_code,
                ga4_property_code=slice_out.ga4_property_code,
                date_from=date_from,
                date_to=date_to,
                selected_metric_ids=metric_ids,
                metric_definitions=tuple(METRIC_REGISTRY_BY_ID[m_id] for m_id in metric_ids),
                target=target_entry,
                cohort_selection=selection_summary,
                cohort_aggregates=coh_out.cohort_aggregates,
                distributions=coh_out.distributions,
                gsc_availability=gsc_avail,
                ga4_availability=ga4_avail,
                window_coverage=slice_out.window_coverage,
                quality=slice_out.quality,
                insufficient_evidence_reasons=coh_out.insufficient_evidence_reasons,
                percentile_convention_note=PERCENTILE_CONVENTION_NOTE,
                ads_account_code=slice_out.ads_account_code,
                ads_availability=ads_avail,
            )

    async def _fetch_comparison_period_slice(
        self,
        *,
        ctx: AnalyticalReadContext,
        source_code: str,
        resolved_targets: tuple[ResolvedComparisonTarget, ...],
        freshness_meta: SourceFreshnessInput,
        gsc_property_code: str | None,
        ga4_property_code: str | None,
        date_from: date,
        date_to: date,
        metric_ids: tuple[str, ...],
        collect_source_maps: bool = False,
        ads_account_code: str | None = None,
    ) -> _ComparisonSliceOutput:
        all_target_sp_ids: set[int] = set()
        sp_to_target_indices: dict[int, list[int]] = defaultdict(list)
        target_indices: list[int] = []
        for t in resolved_targets:
            target_indices.append(t.target_idx)
            for sp_id in t.target_sp_ids:
                all_target_sp_ids.add(sp_id)
                sp_to_target_indices[sp_id].append(t.target_idx)

        gsc_slice = await self._gsc_reader.fetch_comparison_slice(
            ctx,
            source_code=source_code,
            gsc_property_code=gsc_property_code,
            date_from=date_from,
            date_to=date_to,
            all_target_sp_ids=all_target_sp_ids,
            sp_to_target_indices=sp_to_target_indices,
            target_indices=target_indices,
            collect_source_maps=collect_source_maps,
        )
        ga4_slice = await self._ga4_reader.fetch_comparison_slice(
            ctx,
            source_code=source_code,
            ga4_property_code=ga4_property_code,
            date_from=date_from,
            date_to=date_to,
            all_target_sp_ids=all_target_sp_ids,
            sp_to_target_indices=sp_to_target_indices,
            target_indices=target_indices,
            collect_source_maps=collect_source_maps,
        )
        ads_slice = await self._ads_reader.fetch_comparison_slice(
            ctx,
            source_code=source_code,
            ads_account_code=ads_account_code,
            date_from=date_from,
            date_to=date_to,
            all_target_sp_ids=all_target_sp_ids,
            sp_to_target_indices=sp_to_target_indices,
            target_indices=target_indices,
            collect_source_maps=collect_source_maps,
        )

        currency_compatible = (
            ga4_slice.currency_code is None
            or ga4_slice.currency_code.upper() == freshness_meta.catalog_currency.upper()
        )
        ads_currency_compatible = (
            ads_slice.currency_code is None
            or ads_slice.currency_code.upper() == freshness_meta.catalog_currency.upper()
        )
        window_coverage = build_window_coverage_report(
            requested_from=date_from,
            requested_to=date_to,
            gsc_property_code=gsc_slice.property_code,
            gsc_imported_min_date=gsc_slice.imported_min_date,
            gsc_imported_max_date=gsc_slice.imported_max_date,
            ga4_property_code=ga4_slice.property_code,
            ga4_time_zone=ga4_slice.time_zone,
            ga4_imported_min_date=ga4_slice.imported_min_date,
            ga4_imported_max_date=ga4_slice.imported_max_date,
            ads_account_code=ads_slice.account_code,
            ads_time_zone=ads_slice.time_zone,
            ads_imported_min_date=ads_slice.imported_min_date,
            ads_imported_max_date=ads_slice.imported_max_date,
        )

        total_fb_langs = sum(len(t.fallback_only_languages) for t in resolved_targets)
        quality = build_analytical_quality_metadata(
            freshness_meta=freshness_meta,
            gsc_avail=gsc_slice.availability,
            ga4_avail=ga4_slice.availability,
            gsc_qstats=gsc_slice.quality_stats,
            ga4_qstats=ga4_slice.quality_stats,
            date_to=date_to,
            fallback_only_lang_count=total_fb_langs,
            ads_avail=ads_slice.availability,
            ads_qstats=ads_slice.quality_stats,
        )
        if window_coverage.warnings:
            combined_warnings = list(quality.warnings)
            for w in window_coverage.warnings:
                if w not in combined_warnings:
                    combined_warnings.append(w)
            quality = replace(quality, warnings=tuple(combined_warnings))

        per_target_slices = [
            assemble_target_period_slice(
                commercial=TargetCommercialInput(
                    price_amount=t.price_amount,
                    stock_status=t.stock_status,
                    stock_quantity=t.stock_quantity,
                    currency=t.currency,
                ),
                date_from=date_from,
                date_to=date_to,
                metric_ids=metric_ids,
                t_gsc=gsc_slice.per_target[t.target_idx],
                t_ga4=ga4_slice.per_target[t.target_idx],
                t_ads=ads_slice.per_target[t.target_idx],
                gsc_prop_status=gsc_slice.availability,
                ga4_prop_status=ga4_slice.availability,
                ads_prop_status=ads_slice.availability,
                ga4_currency_code=ga4_slice.currency_code,
                ads_currency_code=ads_slice.currency_code,
                property_has_purchase_inst=ga4_slice.has_purchase_inst,
                currency_compatible=currency_compatible,
                ads_currency_compatible=ads_currency_compatible,
            )
            for t in resolved_targets
        ]

        return _ComparisonSliceOutput(
            gsc_property_code=gsc_slice.property_code,
            ga4_property_code=ga4_slice.property_code,
            window_coverage=window_coverage,
            per_target_slices=per_target_slices,
            quality=quality,
            gsc_prop_status=gsc_slice.availability,
            ga4_prop_status=ga4_slice.availability,
            property_has_purchase_inst=ga4_slice.has_purchase_inst,
            source_gsc_by_sp=gsc_slice.source_by_sp,
            source_gsc_ambiguous_sp_ids=gsc_slice.source_ambiguous_sp_ids,
            source_ga4_by_sp=ga4_slice.source_by_sp,
            source_ga4_ambiguous_sp_ids=ga4_slice.source_ambiguous_sp_ids,
            ga4_currency_code=ga4_slice.currency_code,
            ads_account_code=ads_slice.account_code,
            ads_prop_status=ads_slice.availability,
            source_ads_by_sp=ads_slice.source_by_sp,
            source_ads_ambiguous_sp_ids=ads_slice.source_ambiguous_sp_ids,
            ads_currency_code=ads_slice.currency_code,
        )
