"""Unit tests for the read-only stdio MCP server, scope enforcement, and tool parity."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import sys
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from mcp import types
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.server.lowlevel import Server
from mcp.shared.memory import create_client_server_memory_streams
from pydantic import ValidationError

from product_intelligence.application.ads_queries import (
    AdsChannelTotals,
    AdsIdentityCoverageSummary,
    AdsSummaryView,
)
from product_intelligence.application.ai_evidence_normalizer import AiEvidenceNormalizer
from product_intelligence.application.ai_tool_registry import AiToolRegistry, ToolExecutionSuccess
from product_intelligence.application.analytics_queries import (
    AnalyticsSummaryView,
    MetricTotals,
    QualityWarningsSummary,
)
from product_intelligence.application.gsc_queries import (
    GscBucketTotals,
    GscQualitySummary,
    GscSummaryView,
)
from product_intelligence.domain.ai_analyst import (
    ALLOWED_AI_TOOLS,
    DEFAULT_MAX_EVIDENCE_PAYLOAD_BYTES,
    SYNTHETIC_DEMO_SOURCE_CODES,
    AiMcpDataExposurePolicy,
    AiToolName,
)
from product_intelligence.domain.auth import (
    AnalyticalAuthenticationError,
    AnalyticalAuthorizationError,
    PrincipalContext,
)
from product_intelligence.domain.comparison import (
    METRIC_REGISTRY_BY_ID,
    ComparisonDelta,
    MetricDistributionStats,
    SourceCoverageWindow,
    WindowCoverageReport,
)
from product_intelligence.domain.gsc import GscNotFoundError
from product_intelligence.domain.intelligence import (
    CategoryOption,
    CohortAggregateSummary,
    CohortComparisonResult,
    CohortFilterCriteria,
    CohortSelectionSummary,
    ComparedProductEntry,
    ComparisonPeriodSliceMetrics,
    IntelligenceContext,
    IntelligencePropertyOption,
    IntelligenceSourceOption,
    LocalizedProductUrl,
    PeriodComparedProductEntry,
    PeriodComparisonResult,
    ProductAdsFeedRow,
    ProductAdsPerformance,
    ProductComparisonResult,
    ProductGa4Performance,
    ProductGscDailyPoint,
    ProductGscPerformance,
    SourceAvailabilityStatus,
    SourceProductCommercialMember,
    UnifiedProductDetail,
    UnifiedProductListItem,
    UnifiedProductListPage,
    UnifiedProductPerformance,
)
from product_intelligence.domain.policies import AnalyticalTimeoutError
from product_intelligence.domain.quality import (
    AnalyticalQualityMetadata,
    IdentityCoverageDimension,
    ImportCompletenessDimension,
    SourceFreshnessDimension,
)
from product_intelligence.infrastructure.config import Settings, validate_test_database_name
from product_intelligence.infrastructure.logging import configure_logging
from product_intelligence.infrastructure.mcp.server import McpServerRuntime, build_mcp_server

_TS = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)
_BACKEND_DIR = Path(__file__).resolve().parents[2]


def _avail(
    code: str | None,
    state: str = "matched_available",
    *,
    latest: date | None = date(2026, 11, 22),
) -> SourceAvailabilityStatus:
    source_kind = (
        "ga4_data_api"
        if code and "ga4" in code
        else ("google_ads_api" if code and "ads" in code else ("gsc_api" if code else None))
    )
    return SourceAvailabilityStatus(
        state=state,  # type: ignore[arg-type]
        source_kind=source_kind,
        property_code=code,
        last_import_at=_TS if code else None,
        last_import_status="succeeded" if code else None,
        latest_data_date=latest if code else None,
        note="ok" if code else "not_configured",
        external_property_id="100000010" if code and "ga4" in code else None,
        lifecycle_status="legacy" if code == "demo-ga4-eu-usd-legacy" else "active",
        is_preferred=code == "demo-ga4-eu",
    )


def _quality(
    *,
    source_prefix: str = "demo",
    ga4_currency_compatible: bool = True,
    ads_currency_compatible: bool = True,
    purchase_obs: bool | None = True,
    ambiguous: bool = False,
) -> AnalyticalQualityMetadata:
    ads_code = "zoca-ads" if source_prefix == "zoca" else "demo-ads-eu"
    return AnalyticalQualityMetadata(
        freshness=SourceFreshnessDimension(
            catalog_last_import_at=_TS,
            catalog_latest_source_modified_at=_TS,
            catalog_last_run_mode="complete",
            localization_snapshot_id="snap-1",
            localization_snapshot_mode="complete",
            localization_last_sync_at=_TS,
            gsc_last_import_at=_TS,
            gsc_latest_data_date=date(2026, 11, 15),
            ga4_last_import_at=_TS,
            ga4_latest_data_date=date(2026, 11, 22),
            is_historical_commercial_context=True,
            freshness_note="Snapshot only, not live storefront.",
            ads_last_import_at=_TS,
            ads_latest_data_date=date(2026, 11, 22),
        ),
        completeness=ImportCompletenessDimension(
            catalog_complete_scan=True,
            localization_primary_validated=9,
            gsc_pagination_complete=True,
            gsc_data_state="final",
            ga4_data_loss_from_other_row=False,
            ga4_subject_to_thresholding=False,
            ga4_has_sampling=False,
            ga4_truncation_reasons=(),
            ads_import_status="succeeded",
            ads_campaign_vs_product_cost_note="Shopping product spend excludes Search campaigns.",
        ),
        identity_coverage=IdentityCoverageDimension(
            gsc_matched_click_share=0.5,
            gsc_matched_impression_share=0.45,
            gsc_ambiguous_url_count=0,
            gsc_unmatched_product_url_count=0,
            gsc_fallback_only_language_count=0,
            ga4_view_coverage=0.95,
            ga4_cart_coverage=0.95,
            ga4_purchase_coverage=1.0 if purchase_obs else None,
            ga4_revenue_coverage=1.0 if purchase_obs else None,
            ga4_ambiguous_item_count=1 if ambiguous else 0,
            ga4_unmatched_item_count=0,
            ads_matched_click_share=0.95,
            ads_matched_cost_share=0.94,
            ads_matched_conv_value_share=0.98,
            ads_distinct_item_count=5,
            ads_matched_item_count=4,
            ads_ambiguous_item_count=1 if ambiguous else 0,
        ),
        ambiguous_identities_present=ambiguous,
        ambiguous_identity_notes=("Ambiguous SKU SSD shared across #9005 and #9006.",)
        if ambiguous
        else (),
        ga4_purchase_tracking_observed=purchase_obs,
        ga4_property_id="100000010",
        ga4_lifecycle_status="active" if ga4_currency_compatible else "legacy",
        currency_compatible=ga4_currency_compatible,
        catalog_currency="EUR",
        ga4_currency="EUR" if ga4_currency_compatible else "USD",
        grain_limitations=("GSC clicks do not prove GA4 purchase causation.",),
        insufficient_evidence_reasons=(),
        warnings=(),
        ads_account_code=ads_code,
        ads_customer_id="1234567890",
        ads_currency="EUR" if ads_currency_compatible else "USD",
        ads_currency_compatible=ads_currency_compatible,
        ads_time_zone="Europe/Madrid",
    )


def _window_report(*, d_from: date, d_to: date, prefix: str = "demo") -> WindowCoverageReport:
    req_days = (d_to - d_from).days + 1
    gsc_cov = max(0, req_days - 7)
    gsc_code = "zoca-gsc" if prefix == "zoca" else "demo-gsc-eu"
    ga4_code = "zoca-ga4" if prefix == "zoca" else "demo-ga4-eu"
    ads_code = "zoca-ads" if prefix == "zoca" else "demo-ads-eu"
    return WindowCoverageReport(
        requested_from=d_from,
        requested_to=d_to,
        requested_days=req_days,
        gsc=SourceCoverageWindow(
            source_system="gsc",
            property_code=gsc_code,
            time_zone="America/Los_Angeles",
            requested_from=d_from,
            requested_to=d_to,
            requested_days=req_days,
            imported_min_date=d_from,
            imported_max_date=date(2026, 11, 15),
            covered_from=d_from if gsc_cov > 0 else None,
            covered_to=date(2026, 11, 15) if gsc_cov > 0 else None,
            covered_days=gsc_cov,
            uncovered_days=req_days - gsc_cov,
            warning="GSC trailing week outside coverage.",
        ),
        ga4=SourceCoverageWindow(
            source_system="ga4",
            property_code=ga4_code,
            time_zone="Europe/Madrid",
            requested_from=d_from,
            requested_to=d_to,
            requested_days=req_days,
            imported_min_date=d_from,
            imported_max_date=d_to,
            covered_from=d_from,
            covered_to=d_to,
            covered_days=req_days,
            uncovered_days=0,
        ),
        overlap_from=d_from,
        overlap_to=date(2026, 11, 15),
        overlap_days=gsc_cov,
        timezone_notes=("GSC Pacific Time vs GA4/Ads Europe/Madrid",),
        warnings=("Partial GSC overlap.",),
        ads=SourceCoverageWindow(
            source_system="google_ads",
            property_code=ads_code,
            time_zone="Europe/Madrid",
            requested_from=d_from,
            requested_to=d_to,
            requested_days=req_days,
            imported_min_date=d_from,
            imported_max_date=d_to,
            covered_from=d_from,
            covered_to=d_to,
            covered_days=req_days,
            uncovered_days=0,
        ),
    )


def _sample_detail(
    cid: int = 9001,
    *,
    source_code: str = "demo_store_eu",
    sku: str | None = "DEMO-PRO-001",
) -> UnifiedProductDetail:
    member = SourceProductCommercialMember(
        source_product_id=cid,
        source_code=source_code,
        source_name="Demo EU Store" if source_code == "demo_store_eu" else "Zoca WooCommerce",
        external_id=str(cid),
        sku=sku,
        title="Demo Pro Workstation",
        category_name="Workstations",
        status="publish",
        stock_status="instock",
        stock_quantity=5,
        price_amount=Decimal("249.00"),
        regular_price_amount=Decimal("279.00"),
        sale_price_amount=Decimal("249.00"),
        currency="EUR",
        language_code="es",
        permalink=f"https://demo-eu.example.test/producto/{cid}/",
        is_active=True,
        last_seen_at=_TS,
        source_modified_at=_TS,
    )
    return UnifiedProductDetail(
        canonical_product_id=cid,
        canonical_title="Demo Pro Workstation",
        canonical_slug=f"demo-pro-{cid}",
        selected_source_code=source_code,
        selected_member=member,
        confirmed_members=(member,),
        localized_urls=(
            LocalizedProductUrl(
                source_product_id=cid,
                language_code="es",
                normalized_path=f"/producto/{cid}/",
                reference_url=f"https://demo-eu.example.test/producto/{cid}/",
                match_kind="direct_permalink",
                verification_method="source_products.permalink",
                provenance=f"{source_code}#{cid}",
                is_active=True,
            ),
        ),
        catalog_last_import_at=_TS,
        catalog_freshness_note="Snapshot only, not live storefront.",
        categories=("Workstations",),
        category_options=(CategoryOption(external_category_id="cat-ws", name="Workstations"),),
    )


def _sample_perf(
    cid: int = 9001,
    *,
    source_code: str = "demo_store_eu",
    prop_prefix: str = "demo",
    ga4_revenue_withheld: bool = False,
) -> UnifiedProductPerformance:
    gsc_code = "zoca-gsc" if prop_prefix == "zoca" else "demo-gsc-eu"
    ga4_code = "zoca-ga4" if prop_prefix == "zoca" else "demo-ga4-eu"
    ads_code = "zoca-ads" if prop_prefix == "zoca" else "demo-ads-eu"
    return UnifiedProductPerformance(
        canonical_product_id=cid,
        source_code=source_code,
        source_product_id=cid,
        scope_kind="source_product",
        date_from=date(2026, 10, 19),
        date_to=date(2026, 11, 22),
        gsc=ProductGscPerformance(
            availability=_avail(gsc_code, latest=date(2026, 11, 15)),
            clicks=90,
            impressions=1800,
            ctr=0.05,
            avg_position=6.2,
            daily_trend=(
                ProductGscDailyPoint(
                    report_date=date(2026, 11, 10),
                    clicks=10,
                    impressions=200,
                    ctr=0.05,
                    avg_position=6.0,
                ),
            ),
            language_breakdown=(),
            observed_urls=(),
        ),
        ga4=ProductGa4Performance(
            availability=_avail(ga4_code),
            is_synthetic=prop_prefix == "demo",
            currency_code="EUR",
            items_viewed=140,
            items_added_to_cart=18,
            items_purchased=None if ga4_revenue_withheld else 6,
            item_revenue=None if ga4_revenue_withheld else Decimal("1494.000000"),
            daily_trend=(),
        ),
        quality=_quality(
            source_prefix=prop_prefix,
            purchase_obs=None if ga4_revenue_withheld else True,
        ),
        ads=ProductAdsPerformance(
            availability=_avail(ads_code),
            currency_code="EUR",
            time_zone="Europe/Madrid",
            impressions=420,
            clicks=30,
            cost=Decimal("45.000000"),
            conversions=Decimal("3.000000"),
            conversion_value=Decimal("747.000000"),
            ctr=0.0714,
            cpc=1.5,
            roas=16.6,
            daily_trend=(),
            feed_breakdown=(
                ProductAdsFeedRow(
                    merchant_id="100000001",
                    product_language="es",
                    product_feed_label="es",
                    impressions=420,
                    clicks=30,
                    cost=Decimal("45.000000"),
                    conversions=Decimal("3.000000"),
                    conversion_value=Decimal("747.000000"),
                    ctr=0.0714,
                    cpc=1.5,
                    roas=16.6,
                ),
            ),
            matched_skus=("DEMO-PRO-001",),
            ambiguous_skus=(),
        ),
    )


def _sample_context(*, include_us: bool = True) -> IntelligenceContext:
    sources = [
        IntelligenceSourceOption(
            code="demo_store_eu",
            name="Demo Store EU",
            source_type="woocommerce",
            product_count=8,
            last_import_at=_TS,
        )
    ]
    if include_us:
        sources.append(
            IntelligenceSourceOption(
                code="demo_store_us",
                name="Demo Store US",
                source_type="woocommerce",
                product_count=1,
                last_import_at=_TS,
            )
        )
    return IntelligenceContext(
        sources=tuple(sources),
        gsc_properties=(
            IntelligencePropertyOption(
                property_code="demo-gsc-eu",
                display_name="Demo GSC EU",
                source_kind="gsc_api",
                eligible_source_codes=("demo_store_eu",),
                currency_code=None,
                site_url="https://demo-eu.example.test/",
                ga4_property_id=None,
                lifecycle_status="active",
                is_preferred=True,
            ),
        ),
        ga4_properties=(
            IntelligencePropertyOption(
                property_code="demo-ga4-eu",
                display_name="Demo GA4 EU",
                source_kind="ga4_data_api",
                eligible_source_codes=("demo_store_eu",),
                currency_code="EUR",
                site_url=None,
                ga4_property_id="100000010",
                lifecycle_status="active",
                is_preferred=True,
            ),
        ),
        categories=("Workstations",),
        category_options=(CategoryOption(external_category_id="cat-ws", name="Workstations"),),
        ads_accounts=(
            IntelligencePropertyOption(
                property_code="demo-ads-eu",
                display_name="Demo Ads EU",
                source_kind="google_ads_api",
                eligible_source_codes=("demo_store_eu",),
                currency_code="EUR",
                site_url=None,
                ga4_property_id=None,
                lifecycle_status="active",
                is_preferred=True,
            ),
        ),
    )


def _slice_metrics(
    *,
    d_from: date,
    d_to: date,
    gsc_clicks: int | None,
    ga4_purchased: int | None,
    ads_cost: Decimal | None,
) -> ComparisonPeriodSliceMetrics:
    return ComparisonPeriodSliceMetrics(
        date_from=d_from,
        date_to=d_to,
        metrics={
            "gsc_clicks": gsc_clicks,
            "ga4_items_purchased": ga4_purchased,
            "ads_cost": ads_cost,
        },
        gsc_availability=_avail("demo-gsc-eu", latest=date(2026, 11, 15)),
        ga4_availability=_avail("demo-ga4-eu"),
        gsc_daily_trend=(),
        ga4_daily_trend=(),
        ambiguous_sku_withheld=False,
        ambiguous_note=None,
        insufficient_evidence_reasons=(),
        ads_availability=_avail("demo-ads-eu"),
        ads_daily_trend=(),
        ads_ambiguous_sku_withheld=False,
        ads_ambiguous_note=None,
    )


def _build_mock_registry_and_mocks(
    *,
    ga4_revenue_withheld: bool = False,
    product_source_code: str = "demo_store_eu",
    prop_prefix: str = "demo",
) -> tuple[AiToolRegistry, SimpleNamespace]:
    intel = AsyncMock()
    gsc = AsyncMock()
    analytics = AsyncMock()
    ads = AsyncMock()

    async def _get_context(
        *,
        source_code: str | None = None,
        principal: PrincipalContext | None = None,
    ) -> IntelligenceContext:
        if source_code and principal and not principal.allows_source(source_code):
            raise AnalyticalAuthorizationError(f"Principal forbidden for source {source_code!r}.")
        return _sample_context(
            include_us=principal.allows_source("demo_store_us") if principal else True
        )

    intel.get_context.side_effect = _get_context
    intel.list_products.return_value = UnifiedProductListPage(
        items=(
            UnifiedProductListItem(
                canonical_product_id=9001,
                canonical_title="Demo Pro Workstation",
                canonical_slug="demo-pro-9001",
                confirmed_member_count=1,
                source_product_id=9001,
                source_code=product_source_code,
                source_name="Demo Store EU",
                external_id="9001",
                sku="DEMO-PRO-001",
                category_name="Workstations",
                status="publish",
                stock_status="instock",
                stock_quantity=5,
                price_amount=Decimal("249.00"),
                currency="EUR",
                permalink="https://demo-eu.example.test/producto/9001/",
                last_seen_at=_TS,
                source_modified_at=_TS,
                gsc_clicks=90,
                gsc_impressions=1800,
                gsc_ctr=0.05,
                gsc_avg_position=6.2,
                gsc_availability="matched_available",
                ga4_items_viewed=140,
                ga4_items_purchased=0 if ga4_revenue_withheld else 6,
                ga4_item_revenue=Decimal("0") if ga4_revenue_withheld else Decimal("1494.000000"),
                ga4_source_kind="ga4_data_api",
                ga4_availability="matched_available",
                ads_impressions=420,
                ads_clicks=30,
                ads_cost=Decimal("45.000000"),
                ads_conversions=Decimal("3.000000"),
                ads_conversion_value=Decimal("747.000000"),
                ads_ctr=0.0714,
                ads_cpc=1.5,
                ads_roas=16.6,
                ads_availability="matched_available",
            ),
        ),
        total=1,
        page=1,
        page_size=25,
        total_pages=1,
        source_code=product_source_code,
        gsc_availability=_avail("demo-gsc-eu", latest=date(2026, 11, 15)),
        ga4_availability=_avail("demo-ga4-eu"),
        quality=_quality(source_prefix=prop_prefix),
        ads_availability=_avail("demo-ads-eu"),
    )
    intel.get_product_detail.return_value = _sample_detail(source_code=product_source_code)
    intel.get_product_performance.return_value = _sample_perf(
        source_code=product_source_code,
        prop_prefix=prop_prefix,
        ga4_revenue_withheld=ga4_revenue_withheld,
    )
    intel.get_window_coverage.return_value = _window_report(
        d_from=date(2026, 10, 19),
        d_to=date(2026, 11, 22),
        prefix=prop_prefix,
    )

    d_from = date(2026, 10, 19)
    d_to = date(2026, 11, 22)
    cur_slice = _slice_metrics(
        d_from=d_from,
        d_to=d_to,
        gsc_clicks=90,
        ga4_purchased=6,
        ads_cost=Decimal("45.000000"),
    )
    other_slice = _slice_metrics(
        d_from=d_from,
        d_to=d_to,
        gsc_clicks=0,
        ga4_purchased=0,
        ads_cost=None,
    )
    metric_defs = (METRIC_REGISTRY_BY_ID["gsc_clicks"],)
    win = _window_report(d_from=d_from, d_to=d_to, prefix=prop_prefix)
    qual = _quality(source_prefix=prop_prefix)

    entry_9001 = ComparedProductEntry(
        canonical_product_id=9001,
        canonical_title="Demo Pro Workstation",
        canonical_slug="demo-pro-9001",
        confirmed_member_count=1,
        source_product_id=9001,
        source_code=product_source_code,
        source_name="Demo Store EU",
        scope_kind="source_product",
        external_id="9001",
        sku="DEMO-PRO-001",
        category_name="Workstations",
        status="publish",
        stock_status="instock",
        stock_quantity=5,
        price_amount=Decimal("249.00"),
        regular_price_amount=Decimal("279.00"),
        sale_price_amount=Decimal("249.00"),
        currency="EUR",
        permalink="https://demo-eu.example.test/producto/9001/",
        source_modified_at=_TS,
        last_seen_at=_TS,
        localized_url_count=1,
        genuine_translation_languages=("es",),
        fallback_only_languages=(),
        current=cur_slice,
        previous=None,
        period_deltas=(),
        reference_deltas=(),
    )
    entry_9002 = ComparedProductEntry(
        canonical_product_id=9002,
        canonical_title="Demo Office Compact",
        canonical_slug="demo-office-9002",
        confirmed_member_count=1,
        source_product_id=9002,
        source_code=product_source_code,
        source_name="Demo Store EU",
        scope_kind="source_product",
        external_id="9002",
        sku="DEMO-PRO-002",
        category_name="Workstations",
        status="publish",
        stock_status="instock",
        stock_quantity=3,
        price_amount=Decimal("179.00"),
        regular_price_amount=Decimal("179.00"),
        sale_price_amount=None,
        currency="EUR",
        permalink="https://demo-eu.example.test/producto/9002/",
        source_modified_at=_TS,
        last_seen_at=_TS,
        localized_url_count=1,
        genuine_translation_languages=("es",),
        fallback_only_languages=(),
        current=other_slice,
        previous=None,
        period_deltas=(),
        reference_deltas=(
            ComparisonDelta(
                metric_id="gsc_clicks",
                baseline_value=90,
                target_value=0,
                absolute_change=-90.0,
                relative_change=-1.0,
                comparable=True,
                non_comparable_reason=None,
                percentage_point_change=None,
            ),
        ),
    )

    intel.compare_products.return_value = ProductComparisonResult(
        source_code=product_source_code,
        gsc_property_code="demo-gsc-eu",
        ga4_property_code="demo-ga4-eu",
        date_from=d_from,
        date_to=d_to,
        previous_date_from=None,
        previous_date_to=None,
        selected_metric_ids=("gsc_clicks",),
        metric_definitions=metric_defs,
        window_coverage=win,
        previous_window_coverage=None,
        products=(entry_9001, entry_9002),
        quality=qual,
        previous_quality=None,
        ads_account_code="demo-ads-eu",
    )
    intel.compare_periods.return_value = PeriodComparisonResult(
        source_code=product_source_code,
        gsc_property_code="demo-gsc-eu",
        ga4_property_code="demo-ga4-eu",
        current_date_from=date(2026, 11, 1),
        current_date_to=date(2026, 11, 15),
        previous_date_from=date(2026, 10, 17),
        previous_date_to=date(2026, 10, 31),
        period_days=15,
        selected_metric_ids=("gsc_clicks",),
        metric_definitions=metric_defs,
        current_window_coverage=_window_report(d_from=date(2026, 11, 1), d_to=date(2026, 11, 15)),
        previous_window_coverage=_window_report(d_from=date(2026, 10, 17), d_to=date(2026, 10, 31)),
        products=(
            PeriodComparedProductEntry(
                canonical_product_id=9001,
                canonical_title="Demo Pro Workstation",
                canonical_slug="demo-pro-9001",
                confirmed_member_count=1,
                source_product_id=9001,
                source_code=product_source_code,
                source_name="Demo Store EU",
                scope_kind="source_product",
                external_id="9001",
                sku="DEMO-PRO-001",
                category_name="Workstations",
                status="publish",
                stock_status="instock",
                stock_quantity=5,
                price_amount=Decimal("249.00"),
                currency="EUR",
                permalink="https://demo-eu.example.test/producto/9001/",
                source_modified_at=_TS,
                last_seen_at=_TS,
                genuine_translation_languages=("es",),
                fallback_only_languages=(),
                current=_slice_metrics(
                    d_from=date(2026, 11, 1),
                    d_to=date(2026, 11, 15),
                    gsc_clicks=50,
                    ga4_purchased=4,
                    ads_cost=Decimal("25.000000"),
                ),
                previous=_slice_metrics(
                    d_from=date(2026, 10, 17),
                    d_to=date(2026, 10, 31),
                    gsc_clicks=40,
                    ga4_purchased=2,
                    ads_cost=Decimal("20.000000"),
                ),
                deltas=(
                    ComparisonDelta(
                        metric_id="gsc_clicks",
                        baseline_value=40,
                        target_value=50,
                        absolute_change=10.0,
                        relative_change=0.25,
                        comparable=True,
                        non_comparable_reason=None,
                        percentage_point_change=None,
                    ),
                ),
            ),
        ),
        current_quality=qual,
        previous_quality=qual,
        ads_account_code="demo-ads-eu",
    )
    intel.compare_cohort.return_value = CohortComparisonResult(
        source_code=product_source_code,
        gsc_property_code="demo-gsc-eu",
        ga4_property_code="demo-ga4-eu",
        date_from=d_from,
        date_to=d_to,
        selected_metric_ids=("gsc_clicks",),
        metric_definitions=metric_defs,
        target=entry_9001,
        cohort_selection=CohortSelectionSummary(
            cohort_type="same_category",
            selected_category="Workstations",
            target_available_categories=("Workstations",),
            applied_filters=CohortFilterCriteria(category_name="Workstations"),
            exclude_target=False,
            target_excluded=False,
            eligible_before_exclusion_count=2,
            eligible_cohort_size=2,
            canonical_deduplicated_members_removed=0,
            currency="EUR",
        ),
        cohort_aggregates=CohortAggregateSummary(
            gsc_clicks=90,
            gsc_impressions=1900,
            gsc_ctr=0.0473,
            gsc_avg_position=8.0,
            gsc_observed_products=2,
            ga4_items_viewed=190,
            ga4_items_added_to_cart=20,
            ga4_items_purchased=6,
            ga4_item_revenue=Decimal("1494.000000"),
            ga4_currency_code="EUR",
            ga4_observed_products=2,
            ga4_ambiguous_withheld_products=0,
            stock_status_counts={"instock": 2},
            ads_impressions=420,
            ads_clicks=30,
            ads_cost=Decimal("45.000000"),
            ads_conversions=Decimal("3.000000"),
            ads_conversion_value=Decimal("747.000000"),
            ads_ctr=0.0714,
            ads_cpc=1.5,
            ads_roas=16.6,
            ads_currency_code="EUR",
            ads_observed_products=1,
            ads_ambiguous_withheld_products=0,
        ),
        distributions=(
            MetricDistributionStats(
                metric_id="gsc_clicks",
                display_name="GSC Clicks",
                source_system="gsc",
                unit="count",
                aggregation_kind="additive",
                eligible_count=2,
                observed_count=2,
                missing_or_unmatched_count=0,
                ambiguous_withheld_count=0,
                min_value=0.0,
                q25_value=22.5,
                median_value=45.0,
                q75_value=67.5,
                max_value=90.0,
                cohort_aggregate_value=90.0,
                target_value=None,
                target_percentile_rank=None,
                difference_from_median=None,
                insufficient_evidence=False,
                insufficient_evidence_reason=None,
                percentile_method="linear_interpolated",
            ),
        ),
        gsc_availability=_avail("demo-gsc-eu", latest=date(2026, 11, 15)),
        ga4_availability=_avail("demo-ga4-eu"),
        window_coverage=win,
        quality=qual,
        insufficient_evidence_reasons=(),
        percentile_convention_note="Linear interpolation over observed values.",
        ads_account_code="demo-ads-eu",
        ads_availability=_avail("demo-ads-eu"),
    )

    gsc.get_summary.return_value = GscSummaryView(
        property_code="demo-gsc-eu",
        display_name="Demo GSC EU",
        site_url="https://demo-eu.example.test/",
        search_type="web",
        date_from=date(2026, 10, 19),
        date_to=date(2026, 11, 15),
        total_observation_rows=28,
        distinct_raw_urls=4,
        distinct_normalized_paths=4,
        total_clicks=120,
        total_impressions=2400,
        ctr=0.05,
        avg_position=7.0,
        matched_url_count=2,
        matched_clicks=90,
        matched_impressions=1800,
        matched_click_share=0.75,
        matched_impression_share=0.75,
        classification_breakdown=(
            GscBucketTotals(
                classification="matched_product",
                distinct_urls=2,
                observation_rows=14,
                clicks=90,
                impressions=1800,
                ctr=0.05,
                avg_position=6.2,
                click_share=0.75,
                impression_share=0.75,
            ),
        ),
        daily_trend=(),
        quality=GscQualitySummary(
            last_import_at=_TS,
            latest_data_date=date(2026, 11, 15),
            data_state="final",
            pagination_complete=True,
            completeness_note="Pacific time window.",
        ),
    )
    analytics.get_summary.return_value = AnalyticsSummaryView(
        property_code="demo-ga4-eu",
        display_name="Demo GA4 EU",
        currency_code="EUR",
        time_zone="Europe/Madrid",
        date_from=date(2026, 10, 19),
        date_to=date(2026, 11, 22),
        reported_totals=MetricTotals(
            items_viewed=300,
            items_added_to_cart=40,
            items_purchased=10,
            item_revenue=Decimal("2490.000000"),
        ),
        attributed_totals=MetricTotals(
            items_viewed=280,
            items_added_to_cart=38,
            items_purchased=9,
            item_revenue=Decimal("2241.000000"),
        ),
        unattributed_totals=MetricTotals(
            items_viewed=20,
            items_added_to_cart=2,
            items_purchased=1,
            item_revenue=Decimal("249.000000"),
        ),
        total_fact_rows=35,
        matched_fact_rows=30,
        unmatched_fact_rows=5,
        ambiguous_fact_rows=0,
        invalid_fact_rows=0,
        attributed_observation_coverage=0.85,
        attributed_view_coverage=0.93,
        quality_warnings=QualityWarningsSummary(
            data_loss_from_other_row=False,
            subject_to_thresholding=False,
            has_sampling=False,
            data_truncation_reasons=(),
            zero_purchases_in_window=False,
            measurement_notices=(),
        ),
        ga4_property_id="100000010",
        lifecycle_status="active",
        is_preferred=True,
        exact_sku_matched_rows=30,
        distinct_item_ids=3,
        matched_distinct_item_ids=2,
        unmatched_distinct_item_ids=1,
        ambiguous_distinct_item_ids=0,
        attributed_cart_coverage=0.95,
        attributed_purchase_coverage=0.90,
        attributed_revenue_coverage=0.90,
    )
    ads.get_summary.return_value = AdsSummaryView(
        account_code="demo-ads-eu",
        customer_id="1234567890",
        display_name="Demo Ads EU",
        currency_code="EUR",
        date_from=date(2026, 10, 19),
        date_to=date(2026, 11, 22),
        available_campaign_date_min=date(2026, 10, 19),
        available_campaign_date_max=date(2026, 11, 22),
        available_product_date_min=date(2026, 10, 19),
        available_product_date_max=date(2026, 11, 22),
        campaign_rows=20,
        campaign_impressions=1000,
        campaign_clicks=80,
        campaign_cost_micros=100_000_000,
        campaign_cost_eur=Decimal("100.000000"),
        campaign_ctr=0.08,
        campaign_cpc_eur=1.25,
        campaign_conversions=Decimal("5.000000"),
        campaign_conversions_value=Decimal("1200.000000"),
        campaign_roas=12.0,
        channel_breakdown=(
            AdsChannelTotals(
                advertising_channel_type="SHOPPING",
                observation_rows=15,
                impressions=700,
                clicks=55,
                cost_micros=65_000_000,
                cost_eur=Decimal("65.000000"),
                ctr=0.0785,
                cpc_eur=1.181818,
                conversions=Decimal("4.000000"),
                conversions_value=Decimal("996.000000"),
                roas=15.323077,
            ),
        ),
        product_rows=15,
        product_impressions=700,
        product_clicks=55,
        product_cost_micros=65_000_000,
        product_cost_eur=Decimal("65.000000"),
        product_conversions=Decimal("4.000000"),
        product_conversions_value=Decimal("996.000000"),
        non_search_campaign_cost_eur=Decimal("70.000000"),
        product_cost_share_of_non_search=0.928,
        identity_coverage=AdsIdentityCoverageSummary(
            distinct_product_item_ids=2,
            exact_matched_ids=1,
            ambiguous_ids=0,
            ambiguous_skus=(),
            unmatched_ids=1,
            blank_identifier_rows=0,
            total_clicks=55,
            matched_clicks=48,
            matched_click_share=0.87,
            total_cost_micros=65_000_000,
            total_cost_eur=Decimal("65.000000"),
            matched_cost_micros=55_000_000,
            matched_cost_eur=Decimal("55.000000"),
            matched_cost_share=0.84,
            total_conversions_value=Decimal("996.000000"),
            matched_conversions_value=Decimal("871.000000"),
            matched_conversions_value_share=0.87,
            by_language_market=(),
        ),
        limitations=("Shopping product spend excludes Search campaigns.",),
    )

    registry = AiToolRegistry(
        intelligence_service=intel,
        gsc_service=gsc,
        analytics_service=analytics,
        ads_service=ads,
        normalizer=AiEvidenceNormalizer(max_payload_bytes=DEFAULT_MAX_EVIDENCE_PAYLOAD_BYTES),
    )
    return registry, SimpleNamespace(intel=intel, gsc=gsc, analytics=analytics, ads=ads)


def _server_with_runtime(runtime: McpServerRuntime) -> Server[McpServerRuntime]:
    @asynccontextmanager
    async def _lifespan(_server: Server[McpServerRuntime]) -> AsyncGenerator[McpServerRuntime]:
        yield runtime

    settings = Settings(auth_mode="local_dev", ai_mcp_allow_real_data=False)
    return build_mcp_server(settings=settings, lifespan_factory=_lifespan)


async def _run_client_session(
    server: Server[McpServerRuntime],
    callback: Any,
) -> Any:
    async with create_client_server_memory_streams() as (
        (client_read, client_write),
        (server_read, server_write),
    ):
        server_task = asyncio.create_task(
            server.run(server_read, server_write, server.create_initialization_options())
        )
        try:
            async with ClientSession(client_read, client_write) as session:
                return await callback(session)
        finally:
            await client_write.aclose()
            await asyncio.wait_for(server_task, timeout=5.0)


def _default_demo_principal() -> PrincipalContext:
    return PrincipalContext(
        principal_id="mcp-demo-unit",
        role="scoped_analyst",
        allowed_source_codes=SYNTHETIC_DEMO_SOURCE_CODES,
        allowed_gsc_properties=frozenset({"demo-gsc-eu", "demo-gsc-us"}),
        allowed_ga4_properties=frozenset({"demo-ga4-eu", "demo-ga4-eu-usd-legacy", "demo-ga4-us"}),
        allowed_ads_accounts=frozenset({"demo-ads-eu", "demo-ads-us"}),
        allow_all_scopes=False,
        read_only=True,
        auth_mode="local_dev",
    )


async def test_mcp_discovery_returns_strictly_7_tools_with_readonly_annotations() -> None:
    registry, _ = _build_mock_registry_and_mocks()
    runtime = McpServerRuntime(
        registry=registry,
        principal=_default_demo_principal(),
        exposure_policy=AiMcpDataExposurePolicy(allow_real_data=False),
        max_evidence_payload_bytes=DEFAULT_MAX_EVIDENCE_PAYLOAD_BYTES,
    )
    server = _server_with_runtime(runtime)

    async def _check(session: ClientSession) -> None:
        init = await session.initialize()
        assert init.server_info.name == "product-intelligence-analyst"
        assert init.instructions is not None
        assert "not_observed" in init.instructions

        listed = await session.list_tools()
        assert tuple(tool.name for tool in listed.tools) == ALLOWED_AI_TOOLS
        assert len(listed.tools) == 7

        for tool in listed.tools:
            assert tool.annotations is not None
            assert tool.annotations.read_only_hint is True
            assert tool.annotations.destructive_hint is False
            assert tool.annotations.idempotent_hint is True
            assert tool.annotations.open_world_hint is False
            assert tool.input_schema.get("additionalProperties") is False
            props = cast(dict[str, dict[str, object]], tool.input_schema.get("properties", {}))
            for prop_schema in props.values():
                assert prop_schema.get("type") != "object"

    await _run_client_session(server, _check)


async def test_mcp_validation_unknown_tool_not_found_and_sanitized_timeout() -> None:
    registry, mocks = _build_mock_registry_and_mocks()
    runtime = McpServerRuntime(
        registry=registry,
        principal=_default_demo_principal(),
        exposure_policy=AiMcpDataExposurePolicy(allow_real_data=False),
        max_evidence_payload_bytes=DEFAULT_MAX_EVIDENCE_PAYLOAD_BYTES,
    )
    server = _server_with_runtime(runtime)

    async def _check(session: ClientSession) -> None:
        await session.initialize()

        res_unknown = await session.call_tool("run_raw_sql", {"sql": "SELECT 1"})
        assert res_unknown.is_error is True
        err_unknown = cast(dict[str, Any], res_unknown.structured_content)
        assert err_unknown["error_category"] == "invalid_arguments"
        assert err_unknown["error_code"] == "validation_error"

        res_extra = await session.call_tool(
            "get_intelligence_context", {"source_code": "demo_store_eu", "evil": 1}
        )
        assert res_extra.is_error is True
        assert (
            cast(dict[str, Any], res_extra.structured_content)["error_category"]
            == "invalid_arguments"
        )

        res_dates = await session.call_tool(
            "get_product_performance",
            {
                "canonical_product_id": 9001,
                "source_code": "demo_store_eu",
                "date_from": "2026-11-22",
                "date_to": "2026-10-19",
            },
        )
        assert res_dates.is_error is True
        assert (
            cast(dict[str, Any], res_dates.structured_content)["error_category"]
            == "invalid_arguments"
        )

        mocks.gsc.get_summary.side_effect = GscNotFoundError("Property demo-gsc-eu has no facts.")
        res_not_found = await session.call_tool(
            "get_channel_overview",
            {
                "channel": "gsc",
                "code": "demo-gsc-eu",
                "date_from": "2026-10-19",
                "date_to": "2026-11-15",
            },
        )
        assert res_not_found.is_error is True
        assert (
            cast(dict[str, Any], res_not_found.structured_content)["error_category"]
            == "unavailable_observations"
        )

        mocks.intel.list_products.side_effect = AnalyticalTimeoutError(
            "canceling statement due to statement timeout Bearer sk-secret1234567890"
        )
        res_timeout = await session.call_tool(
            "search_unified_products",
            {
                "source_code": "demo_store_eu",
                "date_from": "2026-10-19",
                "date_to": "2026-11-22",
                "q": "demo",
            },
        )
        assert res_timeout.is_error is True
        err_timeout = cast(dict[str, Any], res_timeout.structured_content)
        assert err_timeout["error_category"] == "database_timeout"
        assert "sk-secret1234567890" not in json.dumps(err_timeout)

    await _run_client_session(server, _check)


def test_mcp_principal_resolution_prevents_escalation_and_enforces_token_auth() -> None:
    # Default MCP policy clamps to synthetic even if AI_MCP_ALLOWED_SOURCE_CODES lists real stores.
    dev_settings = Settings(
        auth_mode="local_dev",
        ai_mcp_allow_real_data=False,
        ai_mcp_allowed_source_codes="zoca_woocommerce,demo_store_eu",
    )
    dev_principal = dev_settings.resolve_mcp_principal()
    assert dev_principal.allow_all_scopes is False
    assert dev_principal.read_only is True
    assert dev_principal.allowed_source_codes == frozenset({"demo_store_eu"})

    missing_token = Settings(
        auth_mode="token",
        api_auth_tokens_json=json.dumps(
            [{"token": "mcp-secret-1", "principal_id": "p1", "role": "scoped_analyst"}]
        ),
        ai_mcp_auth_token=None,
    )
    with pytest.raises(AnalyticalAuthenticationError):
        missing_token.resolve_mcp_principal()

    bad_token = Settings(
        auth_mode="token",
        api_auth_tokens_json=json.dumps(
            [{"token": "mcp-secret-1", "principal_id": "p1", "role": "scoped_analyst"}]
        ),
        ai_mcp_auth_token="wrong-token",
    )
    with pytest.raises(AnalyticalAuthenticationError):
        bad_token.resolve_mcp_principal()

    admin_clamped = Settings(
        auth_mode="token",
        api_auth_tokens_json=json.dumps(
            [
                {
                    "token": "admin-secret",
                    "principal_id": "admin-1",
                    "role": "admin_readonly",
                    "allow_all_scopes": True,
                }
            ]
        ),
        ai_mcp_auth_token="admin-secret",
        ai_mcp_allow_real_data=False,
    ).resolve_mcp_principal()
    assert admin_clamped.allow_all_scopes is False
    assert admin_clamped.read_only is True
    assert admin_clamped.allowed_source_codes == SYNTHETIC_DEMO_SOURCE_CODES

    with pytest.raises(ValidationError):
        Settings(
            app_env="production",
            auth_mode="local_dev",
            postgres_password="strong-prod-password-123",
        )
    prod_local_dev = Settings.model_construct(
        app_env="production",
        auth_mode="local_dev",
        postgres_password="strong-prod-password-123",
    )
    with pytest.raises(AnalyticalAuthorizationError):
        prod_local_dev.resolve_mcp_principal()


async def test_mcp_exposure_policy_blocks_real_data_and_withholds_leaked_outputs() -> None:
    registry, mocks = _build_mock_registry_and_mocks(
        product_source_code="zoca_woocommerce",
        prop_prefix="zoca",
    )
    runtime_blocked = McpServerRuntime(
        registry=registry,
        principal=PrincipalContext.full_readonly_for_tests(),
        exposure_policy=AiMcpDataExposurePolicy(allow_real_data=False),
        max_evidence_payload_bytes=DEFAULT_MAX_EVIDENCE_PAYLOAD_BYTES,
    )
    server_blocked = _server_with_runtime(runtime_blocked)

    async def _check_blocked(session: ClientSession) -> None:
        await session.initialize()

        res_ctx = await session.call_tool(
            "get_intelligence_context", {"source_code": "zoca_woocommerce"}
        )
        assert res_ctx.is_error is True
        assert (
            cast(dict[str, Any], res_ctx.structured_content)["error_category"]
            == "unauthorized_or_incompatible_scope"
        )
        assert mocks.intel.get_context.await_count == 0

        res_channel = await session.call_tool(
            "get_channel_overview",
            {
                "channel": "ga4",
                "code": "zoca-ga4",
                "date_from": "2026-10-19",
                "date_to": "2026-11-22",
            },
        )
        assert res_channel.is_error is True
        assert mocks.analytics.get_summary.await_count == 0

        res_leak = await session.call_tool(
            "get_product_performance",
            {
                "canonical_product_id": 4824,
                "source_code": "demo_store_eu",
                "date_from": "2026-10-19",
                "date_to": "2026-11-22",
            },
        )
        assert res_leak.is_error is True
        err_leak = cast(dict[str, Any], res_leak.structured_content)
        assert err_leak["error_category"] == "unauthorized_or_incompatible_scope"
        assert "withheld" in err_leak["message"]

    await _run_client_session(server_blocked, _check_blocked)

    runtime_allowed = McpServerRuntime(
        registry=registry,
        principal=PrincipalContext(
            principal_id="zoca-analyst",
            role="scoped_analyst",
            allowed_source_codes=frozenset({"zoca_woocommerce"}),
            allowed_gsc_properties=frozenset({"zoca-gsc"}),
            allowed_ga4_properties=frozenset({"zoca-ga4"}),
            allowed_ads_accounts=frozenset({"zoca-ads"}),
            allow_all_scopes=False,
            read_only=True,
            auth_mode="bearer_token",
        ),
        exposure_policy=AiMcpDataExposurePolicy(allow_real_data=True),
        max_evidence_payload_bytes=DEFAULT_MAX_EVIDENCE_PAYLOAD_BYTES,
    )
    server_allowed = _server_with_runtime(runtime_allowed)

    async def _check_allowed(session: ClientSession) -> None:
        await session.initialize()
        res_ok = await session.call_tool(
            "get_product_performance",
            {
                "canonical_product_id": 4824,
                "source_code": "zoca_woocommerce",
                "date_from": "2026-10-19",
                "date_to": "2026-11-22",
            },
        )
        assert res_ok.is_error is False
        assert (
            cast(dict[str, Any], res_ok.structured_content)["tool_name"]
            == "get_product_performance"
        )

    await _run_client_session(server_allowed, _check_allowed)


async def test_mcp_outputs_match_ai_tool_registry_and_preserve_withheld_semantics() -> None:
    registry, _ = _build_mock_registry_and_mocks(ga4_revenue_withheld=True)
    principal = _default_demo_principal()
    runtime = McpServerRuntime(
        registry=registry,
        principal=principal,
        exposure_policy=AiMcpDataExposurePolicy(allow_real_data=False),
        max_evidence_payload_bytes=DEFAULT_MAX_EVIDENCE_PAYLOAD_BYTES,
    )
    server = _server_with_runtime(runtime)

    calls: list[tuple[AiToolName, dict[str, object]]] = [
        ("get_intelligence_context", {"source_code": "demo_store_eu"}),
        (
            "search_unified_products",
            {
                "source_code": "demo_store_eu",
                "date_from": "2026-10-19",
                "date_to": "2026-11-22",
                "q": "Demo",
            },
        ),
        (
            "get_product_performance",
            {
                "canonical_product_id": 9001,
                "source_code": "demo_store_eu",
                "date_from": "2026-10-19",
                "date_to": "2026-11-22",
            },
        ),
        (
            "compare_products",
            {
                "source_code": "demo_store_eu",
                "canonical_product_ids": [9001, 9002],
                "date_from": "2026-10-19",
                "date_to": "2026-11-22",
            },
        ),
        (
            "compare_periods",
            {
                "source_code": "demo_store_eu",
                "canonical_product_ids": [9001],
                "date_from": "2026-11-01",
                "date_to": "2026-11-15",
            },
        ),
        (
            "compare_cohort",
            {
                "source_code": "demo_store_eu",
                "target_canonical_product_id": 9001,
                "cohort_type": "same_category",
                "category": "Workstations",
                "date_from": "2026-10-19",
                "date_to": "2026-11-22",
            },
        ),
        (
            "get_channel_overview",
            {
                "channel": "ads",
                "code": "demo-ads-eu",
                "date_from": "2026-10-19",
                "date_to": "2026-11-22",
            },
        ),
    ]

    async def _check(session: ClientSession) -> None:
        await session.initialize()
        for tool_name, args in calls:
            mcp_result = await session.call_tool(tool_name, args)
            assert mcp_result.is_error is False, f"{tool_name} failed: {mcp_result.content}"
            assert len(mcp_result.content) == 1
            text_content = mcp_result.content[0]
            assert isinstance(text_content, types.TextContent)
            assert len(text_content.text.encode("utf-8")) <= DEFAULT_MAX_EVIDENCE_PAYLOAD_BYTES

            mcp_json = json.loads(text_content.text)
            assert mcp_result.structured_content == mcp_json

            direct = await registry.execute_tool(
                call_id=mcp_json["call_id"],
                tool_name=tool_name,
                raw_arguments=args,
                principal=principal,
            )
            assert isinstance(direct, ToolExecutionSuccess)
            assert mcp_json == json.loads(direct.payload.serialized_json)

            if tool_name == "get_product_performance":
                ga4_block = mcp_json["data"]["ga4"]
                assert ga4_block["metrics"]["ga4_item_revenue"]["status"] == "not_observed"
                assert ga4_block["metrics"]["ga4_item_revenue"]["value"] is None
                assert mcp_json["provenance"]
                assert mcp_json["limitations"]

    await _run_client_session(server, _check)


def test_configure_logging_writes_only_to_stderr_when_specified(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_stdout = io.StringIO()
    fake_stderr = io.StringIO()
    monkeypatch.setattr(sys, "stdout", fake_stdout)
    monkeypatch.setattr(sys, "stderr", fake_stderr)
    configure_logging("INFO", stream=fake_stderr)
    logging.getLogger("product_intelligence.test_mcp").info("stderr log line")
    assert fake_stdout.getvalue() == ""
    assert "stderr log line" in fake_stderr.getvalue()


async def test_mcp_cli_serve_mcp_stdio_subprocess_handshake_and_clean_exit(
    tmp_path: Path,
) -> None:
    test_db = validate_test_database_name(
        os.environ.get("TEST_POSTGRES_DB", "product_intelligence_test")
    )
    env = dict(os.environ)
    env["POSTGRES_DB"] = test_db
    env["AI_MCP_ALLOW_REAL_DATA"] = "false"
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "product_intelligence.cli", "serve-mcp"],
        cwd=_BACKEND_DIR,
        env=env,
    )
    stderr_log = tmp_path / "mcp_stderr.log"
    with stderr_log.open("w+", encoding="utf-8") as stderr_file:
        async with (
            stdio_client(params, errlog=stderr_file) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            init = await session.initialize()
            assert init.server_info.name == "product-intelligence-analyst"
            tools = await session.list_tools()
            assert tuple(t.name for t in tools.tools) == ALLOWED_AI_TOOLS
    assert "Started PIP read-only MCP runtime" in stderr_log.read_text(encoding="utf-8")
