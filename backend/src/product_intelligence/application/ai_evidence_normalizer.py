"""Deterministic evidence normalizer, sanitizer, and byte-budget compactor."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, cast

from product_intelligence.application.ads_queries import AdsSummaryView
from product_intelligence.application.analytics_queries import AnalyticsSummaryView
from product_intelligence.application.gsc_queries import GscSummaryView
from product_intelligence.domain.ai_analyst import (
    DEFAULT_MAX_EVIDENCE_PAYLOAD_BYTES,
    AiChannel,
    AiCoverageStatus,
    AiEvidencePayload,
    AiMetricStatus,
    AiMetricValue,
    AiSourceProvenance,
    AiSupportingMetricRef,
    AiToolName,
    AiWindowCoverage,
    build_ai_metric_value,
    coverage_status_from_counts,
    estimate_tokens,
    format_decimal_exact,
    redact_sensitive_text,
    sanitize_untrusted_text,
    wrap_untrusted_data,
)
from product_intelligence.domain.comparison import (
    METRIC_REGISTRY_BY_ID,
    MetricDistributionStats,
    SourceCoverageWindow,
    WindowCoverageReport,
)
from product_intelligence.domain.intelligence import (
    CohortComparisonResult,
    ComparisonPeriodSliceMetrics,
    IntelligenceContext,
    PeriodComparisonResult,
    ProductComparisonResult,
    SourceAvailabilityStatus,
    UnifiedProductDetail,
    UnifiedProductListPage,
    UnifiedProductPerformance,
)
from product_intelligence.domain.quality import AnalyticalQualityMetadata


@dataclass(frozen=True, slots=True)
class ProductPerformanceBundle:
    """Combined product detail and optional dated performance for AI normalization."""

    detail: UnifiedProductDetail
    performance: UnifiedProductPerformance | None
    include_daily_trends: bool = False
    requested_from: date | None = None
    requested_to: date | None = None


@dataclass(frozen=True, slots=True)
class ChannelOverviewBundle:
    """Normalized channel overview wrapper carrying coverage and source metadata."""

    channel: AiChannel
    code: str
    date_from: date
    date_to: date
    include_daily_trends: bool
    time_zone: str
    eligible_source_codes: tuple[str, ...]
    covered_from: date | None
    covered_to: date | None
    covered_days: int
    last_import_at: datetime | None
    latest_data_date: date | None
    gsc_summary: GscSummaryView | None = None
    ga4_summary: AnalyticsSummaryView | None = None
    ads_summary: AdsSummaryView | None = None
    purchase_tracking_observed: bool | None = None
    ga4_daily_dates: tuple[tuple[date, int, int, int, Decimal], ...] = ()


def _json_default(value: object) -> object:
    if isinstance(value, Decimal):
        return format_decimal_exact(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def _serialize_compact_json(payload: Mapping[str, object]) -> str:
    return json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
        default=_json_default,
    )


def _metric_to_dict(
    metric: AiMetricValue,
    *,
    include_unit: bool = True,
    default_currency: str | None = None,
) -> dict[str, object]:
    out: dict[str, object] = {
        "value": metric.value,
        "status": metric.status,
    }
    if include_unit:
        out["unit"] = metric.unit
    if metric.currency_code is not None and metric.currency_code != default_currency:
        out["currency_code"] = metric.currency_code
    if metric.note is not None:
        out["note"] = metric.note
    return out


def _coverage_to_dict(cov: AiWindowCoverage) -> dict[str, object]:
    out: dict[str, object] = {
        "source_system": cov.source_system,
        "status": cov.status,
        "requested_days": cov.requested_days,
        "covered_days": cov.covered_days,
    }
    if cov.uncovered_days > 0:
        out["uncovered_days"] = cov.uncovered_days
    if cov.status != "complete":
        if cov.covered_from is not None:
            out["covered_from"] = cov.covered_from.isoformat()
        if cov.covered_to is not None:
            out["covered_to"] = cov.covered_to.isoformat()
        if cov.note is not None:
            out["note"] = cov.note
    return out


def _provenance_to_dict(
    prov: AiSourceProvenance,
    *,
    primary_source_code: str | None = None,
) -> dict[str, object]:
    out: dict[str, object] = {
        "source_system": prov.source_system,
    }
    if primary_source_code is None or prov.source_code != primary_source_code:
        out["source_code"] = prov.source_code
    if (
        prov.property_or_account_code is not None
        and prov.property_or_account_code != prov.source_code
    ):
        out["code"] = prov.property_or_account_code
    if prov.time_zone is not None:
        out["time_zone"] = prov.time_zone.split(" (", 1)[0]
    if prov.currency_code is not None:
        out["currency"] = prov.currency_code
    if prov.latest_data_date is not None:
        out["latest_data_date"] = prov.latest_data_date.isoformat()
    if prov.is_synthetic:
        out["is_synthetic"] = True
    return out


def _resolve_status(
    *,
    avail: SourceAvailabilityStatus | None,
    raw_value: Decimal | float | int | None,
    is_purchase_or_revenue: bool = False,
    purchase_tracking_observed: bool | None = None,
    currency_compatible: bool = True,
    is_monetary: bool = False,
    incompatible_reason: str | None = None,
) -> AiMetricStatus:
    if incompatible_reason is not None:
        return "incompatible"
    if is_monetary and not currency_compatible:
        return "withheld"
    if is_purchase_or_revenue and purchase_tracking_observed is False:
        return "withheld"
    if avail is None or avail.state in ("not_configured", "import_failed_or_incomplete"):
        return "insufficient_evidence"
    if avail.state == "observations_unmatched":
        return "ambiguous_identity"
    if avail.state in ("no_observations_in_window", "never_imported"):
        return "not_observed"
    if raw_value is None:
        return "not_observed"
    is_zero = (
        (raw_value == 0)
        if isinstance(raw_value, int)
        else (
            raw_value == Decimal("0") if isinstance(raw_value, Decimal) else abs(raw_value) == 0.0
        )
    )
    return "observed_zero" if is_zero else "observed"


def _build_metric(
    *,
    metric_id: str,
    raw_value: Decimal | float | int | None,
    avail: SourceAvailabilityStatus | None,
    currency_code: str | None = None,
    is_purchase_or_revenue: bool = False,
    purchase_tracking_observed: bool | None = None,
    currency_compatible: bool = True,
    is_monetary: bool = False,
    incompatible_reason: str | None = None,
    note: str | None = None,
) -> AiMetricValue:
    status = _resolve_status(
        avail=avail,
        raw_value=raw_value,
        is_purchase_or_revenue=is_purchase_or_revenue,
        purchase_tracking_observed=purchase_tracking_observed,
        currency_compatible=currency_compatible,
        is_monetary=is_monetary,
        incompatible_reason=incompatible_reason,
    )
    return build_ai_metric_value(
        metric_id=metric_id,
        raw_value=raw_value,
        status=status,
        currency_code=currency_code
        if status in ("observed", "observed_zero", "withheld")
        else None,
        note=note,
    )


def _window_coverages_from_report(
    report: WindowCoverageReport,
) -> tuple[AiWindowCoverage, ...]:
    slices: list[SourceCoverageWindow] = [report.gsc, report.ga4]
    if report.ads is not None:
        slices.append(report.ads)
    coverages: list[AiWindowCoverage] = []
    for s in slices:
        coverages.append(
            AiWindowCoverage.from_window_report_slice(
                source_system=s.source_system,
                report=report,
                covered_from=s.covered_from,
                covered_to=s.covered_to,
                covered_days=s.covered_days,
                note=s.warning,
            )
        )
    return tuple(coverages)


def _window_coverages_from_quality(
    *,
    date_from: date,
    date_to: date,
    quality: AnalyticalQualityMetadata | None,
    gsc_avail: SourceAvailabilityStatus | None,
    ga4_avail: SourceAvailabilityStatus | None,
    ads_avail: SourceAvailabilityStatus | None,
) -> tuple[AiWindowCoverage, ...]:
    requested_days = (date_to - date_from).days + 1
    fresh = quality.freshness if quality is not None else None
    results: list[AiWindowCoverage] = []

    def _for_source(
        source_system: str,
        avail: SourceAvailabilityStatus | None,
        latest_date: date | None,
    ) -> AiWindowCoverage:
        effective_latest = latest_date or (avail.latest_data_date if avail else None)
        if avail is None or avail.state == "not_configured":
            return AiWindowCoverage(
                source_system=source_system,
                status="outside_coverage",
                requested_from=date_from,
                requested_to=date_to,
                covered_from=None,
                covered_to=None,
                requested_days=requested_days,
                covered_days=0,
                uncovered_days=requested_days,
                note=avail.note if avail else f"{source_system} is not configured.",
            )
        if effective_latest is None or effective_latest < date_from:
            return AiWindowCoverage(
                source_system=source_system,
                status="outside_coverage",
                requested_from=date_from,
                requested_to=date_to,
                covered_from=None,
                covered_to=None,
                requested_days=requested_days,
                covered_days=0,
                uncovered_days=requested_days,
                note=f"Requested range starts after latest imported date ({effective_latest}).",
            )
        cov_from = date_from
        cov_to = min(date_to, effective_latest)
        cov_days = (cov_to - cov_from).days + 1
        status = coverage_status_from_counts(requested_days=requested_days, covered_days=cov_days)
        note = (
            f"Covered {cov_from.isoformat()}..{cov_to.isoformat()} ({cov_days}/{requested_days}d); "
            f"after {cov_to.isoformat()} is outside_coverage."
            if status == "partial"
            else None
        )
        return AiWindowCoverage(
            source_system=source_system,
            status=status,
            requested_from=date_from,
            requested_to=date_to,
            covered_from=cov_from,
            covered_to=cov_to,
            requested_days=requested_days,
            covered_days=cov_days,
            uncovered_days=max(0, requested_days - cov_days),
            note=note,
        )

    results.append(_for_source("gsc", gsc_avail, fresh.gsc_latest_data_date if fresh else None))
    results.append(_for_source("ga4", ga4_avail, fresh.ga4_latest_data_date if fresh else None))
    if ads_avail is not None:
        results.append(
            _for_source("google_ads", ads_avail, fresh.ads_latest_data_date if fresh else None)
        )
    return tuple(results)


def _dedup_strings(values: Sequence[str | None]) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in values:
        if not raw:
            continue
        cleaned = redact_sensitive_text(" ".join(raw.split()))
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            out.append(cleaned)
    return tuple(out)


def _limitations_from_quality(quality: AnalyticalQualityMetadata | None) -> tuple[str, ...]:
    if quality is None:
        return ()
    items: list[str] = [quality.freshness.freshness_note]
    items.extend(quality.ambiguous_identity_notes)
    items.extend(quality.insufficient_evidence_reasons)
    items.extend(quality.warnings)
    if quality.completeness.ads_campaign_vs_product_cost_note:
        items.append(quality.completeness.ads_campaign_vs_product_cost_note)
    if quality.grain_limitations:
        items.extend(quality.grain_limitations[:2])
    return _dedup_strings(items)


def _provenance_from_quality(
    *,
    source_code: str,
    quality: AnalyticalQualityMetadata | None,
    gsc_avail: SourceAvailabilityStatus | None,
    ga4_avail: SourceAvailabilityStatus | None,
    ads_avail: SourceAvailabilityStatus | None,
) -> tuple[AiSourceProvenance, ...]:
    fresh = quality.freshness if quality is not None else None
    out: list[AiSourceProvenance] = [
        AiSourceProvenance(
            source_system="woocommerce",
            source_code=source_code,
            property_or_account_code=source_code,
            currency_code=quality.catalog_currency if quality else None,
            last_import_at=fresh.catalog_last_import_at if fresh else None,
            freshness_note=fresh.freshness_note if fresh else None,
        )
    ]
    if gsc_avail is not None and gsc_avail.state != "not_configured":
        out.append(
            AiSourceProvenance(
                source_system="gsc",
                source_code=source_code,
                property_or_account_code=gsc_avail.property_code,
                time_zone="America/Los_Angeles (Pacific Time)",
                last_import_at=gsc_avail.last_import_at,
                latest_data_date=gsc_avail.latest_data_date,
                is_synthetic=gsc_avail.source_kind == "synthetic",
                freshness_note=gsc_avail.note,
            )
        )
    if ga4_avail is not None and ga4_avail.state != "not_configured":
        out.append(
            AiSourceProvenance(
                source_system="ga4",
                source_code=source_code,
                property_or_account_code=ga4_avail.property_code,
                currency_code=quality.ga4_currency if quality else None,
                last_import_at=ga4_avail.last_import_at,
                latest_data_date=ga4_avail.latest_data_date,
                is_synthetic=ga4_avail.source_kind == "synthetic",
                freshness_note=ga4_avail.note,
            )
        )
    if ads_avail is not None and ads_avail.state != "not_configured":
        out.append(
            AiSourceProvenance(
                source_system="google_ads",
                source_code=source_code,
                property_or_account_code=ads_avail.property_code,
                time_zone=quality.ads_time_zone if quality else None,
                currency_code=quality.ads_currency if quality else None,
                last_import_at=ads_avail.last_import_at,
                latest_data_date=ads_avail.latest_data_date,
                is_synthetic=ads_avail.source_kind == "synthetic",
                freshness_note=ads_avail.note,
            )
        )
    return tuple(out)


def _normalize_slice_metrics(
    slice_data: ComparisonPeriodSliceMetrics,
    *,
    currency: str,
    ga4_currency_ok: bool,
    ads_currency_ok: bool,
    ga4_purchase_observed: bool | None,
    cov_by_sys: Mapping[str, AiCoverageStatus],
    call_id: str,
    source_code: str,
    canonical_product_id: int | None,
) -> tuple[dict[str, dict[str, object]], list[AiSupportingMetricRef]]:
    normalized: dict[str, dict[str, object]] = {}
    refs: list[AiSupportingMetricRef] = []

    for metric_id, raw_val in slice_data.metrics.items():
        reg = METRIC_REGISTRY_BY_ID.get(metric_id)
        src_fam = reg.source_system if reg is not None else "woocommerce"
        unit = reg.unit if reg is not None else "count"
        cov_status = cov_by_sys.get(src_fam)

        if src_fam == "woocommerce":
            status: AiMetricStatus = (
                "not_observed"
                if raw_val is None
                else ("observed_zero" if raw_val == 0 else "observed")
            )
            metric_obj = AiMetricValue(
                metric_id=metric_id,
                value=format_decimal_exact(raw_val) if isinstance(raw_val, Decimal) else raw_val,
                unit=unit,
                status=status,
                currency_code=currency if unit == "currency" else None,
            )
        elif src_fam == "gsc":
            metric_obj = _build_metric(
                metric_id=metric_id,
                raw_value=cast(Decimal | float | int | None, raw_val),
                avail=slice_data.gsc_availability,
            )
        elif src_fam == "ga4":
            is_purch = metric_id in {"ga4_items_purchased", "ga4_item_revenue"}
            metric_obj = _build_metric(
                metric_id=metric_id,
                raw_value=cast(Decimal | float | int | None, raw_val),
                avail=slice_data.ga4_availability,
                currency_code=currency if metric_id == "ga4_item_revenue" else None,
                is_purchase_or_revenue=is_purch,
                purchase_tracking_observed=ga4_purchase_observed,
                currency_compatible=ga4_currency_ok,
                is_monetary=(metric_id == "ga4_item_revenue"),
            )
        else:
            is_monetary = unit == "currency" or metric_id in {"ads_roas", "ads_cpc"}
            metric_obj = _build_metric(
                metric_id=metric_id,
                raw_value=cast(Decimal | float | int | None, raw_val),
                avail=slice_data.ads_availability,
                currency_code=currency if is_monetary else None,
                currency_compatible=ads_currency_ok,
                is_monetary=is_monetary,
            )
        normalized[metric_id] = _metric_to_dict(metric_obj)
        refs.append(
            AiSupportingMetricRef(
                tool_call_id=call_id,
                source_code=source_code,
                metric_id=metric_id,
                value=metric_obj.value,
                unit=metric_obj.unit,
                status=metric_obj.status,
                coverage_status=cov_status,
                canonical_product_id=canonical_product_id,
                currency_code=metric_obj.currency_code,
            )
        )
    return normalized, refs


def _normalize_context(
    res: IntelligenceContext,
    *,
    call_id: str,
) -> tuple[
    dict[str, object],
    tuple[AiSourceProvenance, ...],
    tuple[AiWindowCoverage, ...],
    tuple[str, ...],
    tuple[AiSupportingMetricRef, ...],
]:
    provs: list[AiSourceProvenance] = []
    sources_out: list[dict[str, object]] = []
    for s in res.sources:
        provs.append(
            AiSourceProvenance(
                source_system="woocommerce",
                source_code=s.code,
                property_or_account_code=s.code,
                last_import_at=s.last_import_at,
            )
        )
        src_entry: dict[str, object] = {
            "code": s.code,
            "name": wrap_untrusted_data(s.name, max_chars=96),
            "source_type": s.source_type,
            "product_count": s.product_count,
        }
        if s.last_import_at is not None:
            src_entry["last_import_at"] = s.last_import_at.isoformat()
        sources_out.append(src_entry)

    def _props(items: Sequence[Any]) -> list[dict[str, object]]:
        out: list[dict[str, object]] = []
        for p in items:
            prop_entry: dict[str, object] = {
                "property_code": p.property_code,
                "display_name": wrap_untrusted_data(p.display_name, max_chars=96),
                "source_kind": p.source_kind,
                "eligible_source_codes": list(p.eligible_source_codes),
                "is_preferred": p.is_preferred,
            }
            if p.currency_code is not None:
                prop_entry["currency_code"] = p.currency_code
            if p.ga4_property_id is not None:
                prop_entry["external_id"] = p.ga4_property_id
            if p.lifecycle_status is not None:
                prop_entry["lifecycle_status"] = p.lifecycle_status
            out.append(prop_entry)
        return out

    categories_out = [
        {
            "external_category_id": c.external_category_id,
            "name": wrap_untrusted_data(c.name, max_chars=64),
            "product_count": c.product_count,
        }
        for c in sorted(
            res.category_options,
            key=lambda opt: (opt.product_count or 0, opt.name),
            reverse=True,
        )[:5]
    ]
    limitations = [
        "GSC, GA4, and Google Ads properties remain isolated by eligible_source_codes.",
        "Legacy GA4 properties remain distinct from active preferred properties.",
    ]
    data: dict[str, object] = {
        "sources": sources_out,
        "gsc_properties": _props(res.gsc_properties),
        "ga4_properties": _props(res.ga4_properties),
        "ads_accounts": _props(res.ads_accounts),
        "category_options": categories_out,
        "total_categories": len(res.category_options),
    }
    return data, tuple(provs), (), tuple(limitations), ()


def _normalize_search_products(
    res: UnifiedProductListPage,
    *,
    call_id: str,
    date_from: date,
    date_to: date,
) -> tuple[
    dict[str, object],
    tuple[AiSourceProvenance, ...],
    tuple[AiWindowCoverage, ...],
    tuple[str, ...],
    tuple[AiSupportingMetricRef, ...],
]:
    q = res.quality
    ga4_purch_obs = q.ga4_purchase_tracking_observed if q else None
    ads_curr_ok = q.ads_currency_compatible if q else True

    coverages = _window_coverages_from_quality(
        date_from=date_from,
        date_to=date_to,
        quality=q,
        gsc_avail=res.gsc_availability,
        ga4_avail=res.ga4_availability,
        ads_avail=res.ads_availability,
    )
    cov_by_sys: dict[str, AiCoverageStatus] = {c.source_system: c.status for c in coverages}
    provs = _provenance_from_quality(
        source_code=res.source_code,
        quality=q,
        gsc_avail=res.gsc_availability,
        ga4_avail=res.ga4_availability,
        ads_avail=res.ads_availability,
    )
    limitations = list(_limitations_from_quality(q))
    if not limitations:
        limitations.append(
            "WooCommerce price and stock reflect imported snapshot state, not live inventory."
        )

    metric_units_out: dict[str, str] = {}
    items_out: list[dict[str, object]] = []
    refs: list[AiSupportingMetricRef] = []

    for row in res.items:
        row_gsc_avail = SourceAvailabilityStatus(
            state=row.gsc_availability,
            source_kind=res.gsc_availability.source_kind,
            property_code=res.gsc_availability.property_code,
            last_import_at=res.gsc_availability.last_import_at,
            last_import_status=res.gsc_availability.last_import_status,
            latest_data_date=res.gsc_availability.latest_data_date,
            note=res.gsc_availability.note,
        )
        row_ga4_avail = SourceAvailabilityStatus(
            state=row.ga4_availability,
            source_kind=row.ga4_source_kind or res.ga4_availability.source_kind,
            property_code=res.ga4_availability.property_code,
            last_import_at=res.ga4_availability.last_import_at,
            last_import_status=res.ga4_availability.last_import_status,
            latest_data_date=res.ga4_availability.latest_data_date,
            note=res.ga4_availability.note,
        )
        ads_state = res.ads_availability.state if res.ads_availability else "not_configured"
        row_ads_avail = SourceAvailabilityStatus(
            state=row.ads_availability if res.ads_availability else ads_state,
            source_kind=res.ads_availability.source_kind if res.ads_availability else None,
            property_code=res.ads_availability.property_code if res.ads_availability else None,
            last_import_at=res.ads_availability.last_import_at if res.ads_availability else None,
            last_import_status=(
                res.ads_availability.last_import_status if res.ads_availability else None
            ),
            latest_data_date=(
                res.ads_availability.latest_data_date if res.ads_availability else None
            ),
            note=res.ads_availability.note if res.ads_availability else "Ads not configured.",
        )

        m_gsc_clicks = _build_metric(
            metric_id="gsc_clicks", raw_value=row.gsc_clicks, avail=row_gsc_avail
        )
        m_gsc_impr = _build_metric(
            metric_id="gsc_impressions", raw_value=row.gsc_impressions, avail=row_gsc_avail
        )
        m_ga4_views = _build_metric(
            metric_id="ga4_items_viewed", raw_value=row.ga4_items_viewed, avail=row_ga4_avail
        )
        m_ga4_purch = _build_metric(
            metric_id="ga4_items_purchased",
            raw_value=row.ga4_items_purchased,
            avail=row_ga4_avail,
            is_purchase_or_revenue=True,
            purchase_tracking_observed=ga4_purch_obs,
        )
        m_ads_cost = _build_metric(
            metric_id="ads_cost",
            raw_value=row.ads_cost,
            avail=row_ads_avail,
            currency_code=q.ads_currency if q else row.currency,
            currency_compatible=ads_curr_ok,
            is_monetary=True,
        )
        m_ads_clicks = _build_metric(
            metric_id="ads_clicks", raw_value=row.ads_clicks, avail=row_ads_avail
        )
        m_ads_conv = _build_metric(
            metric_id="ads_conversions", raw_value=row.ads_conversions, avail=row_ads_avail
        )
        m_ads_roas = _build_metric(
            metric_id="ads_roas",
            raw_value=row.ads_roas,
            avail=row_ads_avail,
            currency_code=q.ads_currency if q else row.currency,
            currency_compatible=ads_curr_ok,
            is_monetary=True,
        )
        m_price = build_ai_metric_value(
            metric_id="woo_price",
            raw_value=row.price_amount,
            status=(
                "not_observed"
                if row.price_amount is None
                else ("observed_zero" if row.price_amount == Decimal("0") else "observed")
            ),
            currency_code=row.currency,
        )

        for metric_obj, cov_key in (
            (m_price, "woocommerce"),
            (m_gsc_clicks, "gsc"),
            (m_ga4_views, "ga4"),
            (m_ga4_purch, "ga4"),
            (m_ads_cost, "google_ads"),
            (m_ads_roas, "google_ads"),
        ):
            refs.append(
                AiSupportingMetricRef(
                    tool_call_id=call_id,
                    source_code=row.source_code,
                    metric_id=metric_obj.metric_id,
                    value=metric_obj.value,
                    unit=metric_obj.unit,
                    status=metric_obj.status,
                    coverage_status=cov_by_sys.get(cov_key),
                    canonical_product_id=row.canonical_product_id,
                    currency_code=metric_obj.currency_code or row.currency,
                )
            )
        search_metrics = {
            "woo_price": m_price,
            "gsc_clicks": m_gsc_clicks,
            "gsc_impressions": m_gsc_impr,
            "ga4_items_viewed": m_ga4_views,
            "ga4_items_purchased": m_ga4_purch,
            "ads_cost": m_ads_cost,
            "ads_clicks": m_ads_clicks,
            "ads_conversions": m_ads_conv,
            "ads_roas": m_ads_roas,
        }
        if not metric_units_out:
            metric_units_out = {k: v.unit for k, v in search_metrics.items()}
        item_entry: dict[str, object] = {
            "canonical_product_id": row.canonical_product_id,
            "canonical_title": wrap_untrusted_data(row.canonical_title, max_chars=96),
            "sku": sanitize_untrusted_text(row.sku, max_chars=64),
            "status": row.status,
            "stock_status": row.stock_status,
            "currency": row.currency,
            "metrics": {
                k: (
                    v.value
                    if (
                        v.status == "observed"
                        and (v.currency_code is None or v.currency_code == row.currency)
                        and v.note is None
                    )
                    else _metric_to_dict(v, include_unit=False, default_currency=row.currency)
                )
                for k, v in search_metrics.items()
            },
        }
        if row.external_id != str(row.canonical_product_id):
            item_entry["external_id"] = row.external_id
        if row.source_product_id != row.canonical_product_id:
            item_entry["source_product_id"] = row.source_product_id
        if row.confirmed_member_count > 1:
            item_entry["confirmed_member_count"] = row.confirmed_member_count
        if row.category_name:
            item_entry["category_name"] = wrap_untrusted_data(row.category_name, max_chars=64)
        if row.stock_quantity is not None:
            item_entry["stock_quantity"] = row.stock_quantity
        items_out.append(item_entry)

    currencies = {str(it["currency"]) for it in items_out}
    statuses = {str(it["status"]) for it in items_out}
    common_currency = next(iter(currencies)) if len(currencies) == 1 else None
    common_status = next(iter(statuses)) if len(statuses) == 1 else None
    if common_currency is not None or common_status is not None:
        for it in items_out:
            if common_currency is not None and it.get("currency") == common_currency:
                it.pop("currency", None)
            if common_status is not None and it.get("status") == common_status:
                it.pop("status", None)

    data: dict[str, object] = {
        "source_code": res.source_code,
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "total": res.total,
        "page": res.page,
        "total_pages": res.total_pages,
        "metric_units": metric_units_out,
        "metric_note": (
            "Scalar values are observed; zero/null metrics carry explicit {value,status}."
        ),
        "items": items_out,
    }
    if common_currency is not None:
        data["default_currency"] = common_currency
    if common_status is not None:
        data["default_status"] = common_status
    return data, provs, coverages, tuple(limitations), tuple(refs)


def _normalize_product_performance(
    bundle: ProductPerformanceBundle,
    *,
    call_id: str,
) -> tuple[
    dict[str, object],
    tuple[AiSourceProvenance, ...],
    tuple[AiWindowCoverage, ...],
    tuple[str, ...],
    tuple[AiSupportingMetricRef, ...],
]:
    detail = bundle.detail
    perf = bundle.performance
    member = detail.selected_member
    q = perf.quality if perf else None

    provs: list[AiSourceProvenance]
    coverages: tuple[AiWindowCoverage, ...]
    limitations: list[str]
    refs: list[AiSupportingMetricRef] = []

    if perf is not None:
        provs = list(
            _provenance_from_quality(
                source_code=detail.selected_source_code,
                quality=q,
                gsc_avail=perf.gsc.availability,
                ga4_avail=perf.ga4.availability,
                ads_avail=perf.ads.availability if perf.ads else None,
            )
        )
        coverages = _window_coverages_from_quality(
            date_from=perf.date_from,
            date_to=perf.date_to,
            quality=q,
            gsc_avail=perf.gsc.availability,
            ga4_avail=perf.ga4.availability,
            ads_avail=perf.ads.availability if perf.ads else None,
        )
        limitations = list(_limitations_from_quality(q))
    else:
        provs = [
            AiSourceProvenance(
                source_system="woocommerce",
                source_code=detail.selected_source_code,
                property_or_account_code=detail.selected_source_code,
                currency_code=member.currency,
                last_import_at=detail.catalog_last_import_at,
                freshness_note=detail.catalog_freshness_note,
            )
        ]
        coverages = ()
        limitations = [detail.catalog_freshness_note]

    cov_by_sys: dict[str, AiCoverageStatus] = {c.source_system: c.status for c in coverages}

    price_metric = build_ai_metric_value(
        metric_id="woo_price",
        raw_value=member.price_amount,
        status=(
            "not_observed"
            if member.price_amount is None
            else ("observed_zero" if member.price_amount == Decimal("0") else "observed")
        ),
        currency_code=member.currency,
    )
    qty_metric = build_ai_metric_value(
        metric_id="woo_stock_quantity",
        raw_value=member.stock_quantity,
        status=(
            "not_observed"
            if member.stock_quantity is None
            else ("observed_zero" if member.stock_quantity == 0 else "observed")
        ),
    )

    genuine_kinds = {"direct_permalink", "wpml_translation"}
    genuine_langs = [
        u.language_code for u in detail.localized_urls if u.match_kind in genuine_kinds
    ]
    fallback_langs = [
        u.language_code for u in detail.localized_urls if u.match_kind not in genuine_kinds
    ]
    commercial_block: dict[str, object] = {
        "canonical_product_id": detail.canonical_product_id,
        "canonical_title": wrap_untrusted_data(detail.canonical_title, max_chars=160),
        "source_code": detail.selected_source_code,
        "sku": sanitize_untrusted_text(member.sku, max_chars=64),
        "status": member.status,
        "stock_status": member.stock_status,
        "woo_price": _metric_to_dict(price_metric, default_currency=member.currency),
        "woo_stock_quantity": _metric_to_dict(qty_metric),
        "currency": member.currency,
        "is_historical_commercial_context": True,
        "localized_url_count": len(detail.localized_urls),
    }
    if not member.is_active:
        commercial_block["is_active"] = False
    if member.external_id != str(detail.canonical_product_id):
        commercial_block["external_id"] = member.external_id
    if member.source_product_id != detail.canonical_product_id:
        commercial_block["source_product_id"] = member.source_product_id
    if member.source_modified_at is not None:
        commercial_block["source_modified_at"] = member.source_modified_at.isoformat()
    if detail.catalog_last_import_at is not None:
        commercial_block["catalog_last_import_at"] = detail.catalog_last_import_at.isoformat()
    if (
        detail.catalog_last_import_at is None
        or member.last_seen_at != detail.catalog_last_import_at
    ):
        commercial_block["last_seen_at"] = member.last_seen_at.isoformat()
    if detail.category_options:
        commercial_block["categories"] = [
            {
                "external_category_id": c.external_category_id,
                "name": wrap_untrusted_data(c.name, max_chars=64),
            }
            for c in detail.category_options[:4]
        ]
    if detail.localized_urls:
        commercial_block["genuine_languages"] = genuine_langs
        if fallback_langs:
            commercial_block["fallback_languages"] = fallback_langs
        commercial_block["localized_urls"] = [
            {
                "language_code": u.language_code,
                "normalized_path": sanitize_untrusted_text(u.normalized_path, max_chars=80),
                "match_kind": u.match_kind,
            }
            for u in detail.localized_urls[:2]
        ]
    if len(detail.confirmed_members) > 1:
        commercial_block["confirmed_member_count"] = len(detail.confirmed_members)

    data: dict[str, object] = {"commercial": commercial_block}

    if perf is not None:
        ga4_purch_obs = q.ga4_purchase_tracking_observed if q else None
        ga4_curr_ok = q.currency_compatible if q else True
        ads_curr_ok = q.ads_currency_compatible if q else True

        gsc_metrics = {
            "gsc_clicks": _build_metric(
                metric_id="gsc_clicks", raw_value=perf.gsc.clicks, avail=perf.gsc.availability
            ),
            "gsc_impressions": _build_metric(
                metric_id="gsc_impressions",
                raw_value=perf.gsc.impressions,
                avail=perf.gsc.availability,
            ),
            "gsc_ctr": _build_metric(
                metric_id="gsc_ctr", raw_value=perf.gsc.ctr, avail=perf.gsc.availability
            ),
            "gsc_position": _build_metric(
                metric_id="gsc_position",
                raw_value=perf.gsc.avg_position,
                avail=perf.gsc.availability,
            ),
        }
        ga4_metrics = {
            "ga4_items_viewed": _build_metric(
                metric_id="ga4_items_viewed",
                raw_value=perf.ga4.items_viewed,
                avail=perf.ga4.availability,
            ),
            "ga4_items_added_to_cart": _build_metric(
                metric_id="ga4_items_added_to_cart",
                raw_value=perf.ga4.items_added_to_cart,
                avail=perf.ga4.availability,
            ),
            "ga4_items_purchased": _build_metric(
                metric_id="ga4_items_purchased",
                raw_value=perf.ga4.items_purchased,
                avail=perf.ga4.availability,
                is_purchase_or_revenue=True,
                purchase_tracking_observed=ga4_purch_obs,
            ),
            "ga4_item_revenue": _build_metric(
                metric_id="ga4_item_revenue",
                raw_value=perf.ga4.item_revenue,
                avail=perf.ga4.availability,
                currency_code=perf.ga4.currency_code,
                is_purchase_or_revenue=True,
                purchase_tracking_observed=ga4_purch_obs,
                currency_compatible=ga4_curr_ok,
                is_monetary=True,
            ),
        }

        for m in [*gsc_metrics.values(), *ga4_metrics.values()]:
            sys_key = "gsc" if m.metric_id.startswith("gsc_") else "ga4"
            refs.append(
                AiSupportingMetricRef(
                    tool_call_id=call_id,
                    source_code=detail.selected_source_code,
                    metric_id=m.metric_id,
                    value=m.value,
                    unit=m.unit,
                    status=m.status,
                    coverage_status=cov_by_sys.get(sys_key),
                    canonical_product_id=detail.canonical_product_id,
                    currency_code=m.currency_code,
                )
            )

        active_lang_rows = [
            {
                "language_code": lb.language_code,
                "is_fallback_only": lb.is_fallback_only,
                "clicks": lb.clicks,
                "impressions": lb.impressions,
            }
            for lb in perf.gsc.language_breakdown
            if lb.clicks > 0 or lb.impressions > 0 or not lb.is_fallback_only
        ][:6]
        gsc_block: dict[str, object] = {
            "availability_state": perf.gsc.availability.state,
            "metrics": {k: _metric_to_dict(v) for k, v in gsc_metrics.items()},
        }
        if active_lang_rows:
            gsc_block["language_breakdown"] = active_lang_rows
        if bundle.include_daily_trends and perf.gsc.daily_trend:
            gsc_block["daily_trend"] = [
                {
                    "date": pt.report_date.isoformat(),
                    "clicks": pt.clicks,
                    "impressions": pt.impressions,
                }
                for pt in perf.gsc.daily_trend
            ]

        ga4_block: dict[str, object] = {
            "availability_state": perf.ga4.availability.state,
            "is_preferred": perf.ga4.availability.is_preferred,
            "purchase_tracking_observed": ga4_purch_obs,
            "metrics": {
                k: _metric_to_dict(v, default_currency=perf.ga4.currency_code or member.currency)
                for k, v in ga4_metrics.items()
            },
        }
        if perf.ga4.currency_code and perf.ga4.currency_code != member.currency:
            ga4_block["currency_code"] = perf.ga4.currency_code
        if perf.ga4.availability.external_property_id is not None:
            ga4_block["external_property_id"] = perf.ga4.availability.external_property_id
        if perf.ga4.availability.lifecycle_status is not None:
            ga4_block["lifecycle_status"] = perf.ga4.availability.lifecycle_status
        if bundle.include_daily_trends and perf.ga4.daily_trend:
            ga4_block["daily_trend"] = [
                {
                    "date": pt.report_date.isoformat(),
                    "items_viewed": pt.items_viewed,
                    "items_purchased": pt.items_purchased,
                }
                for pt in perf.ga4.daily_trend
            ]

        data["date_from"] = perf.date_from.isoformat()
        data["date_to"] = perf.date_to.isoformat()
        data["gsc"] = gsc_block
        data["ga4"] = ga4_block

        if perf.ads is not None:
            ads = perf.ads
            ads_metrics = {
                "ads_impressions": _build_metric(
                    metric_id="ads_impressions", raw_value=ads.impressions, avail=ads.availability
                ),
                "ads_clicks": _build_metric(
                    metric_id="ads_clicks", raw_value=ads.clicks, avail=ads.availability
                ),
                "ads_cost": _build_metric(
                    metric_id="ads_cost",
                    raw_value=ads.cost,
                    avail=ads.availability,
                    currency_code=ads.currency_code,
                    currency_compatible=ads_curr_ok,
                    is_monetary=True,
                ),
                "ads_conversions": _build_metric(
                    metric_id="ads_conversions", raw_value=ads.conversions, avail=ads.availability
                ),
                "ads_conversion_value": _build_metric(
                    metric_id="ads_conversion_value",
                    raw_value=ads.conversion_value,
                    avail=ads.availability,
                    currency_code=ads.currency_code,
                    currency_compatible=ads_curr_ok,
                    is_monetary=True,
                ),
                "ads_ctr": _build_metric(
                    metric_id="ads_ctr", raw_value=ads.ctr, avail=ads.availability
                ),
                "ads_cpc": _build_metric(
                    metric_id="ads_cpc",
                    raw_value=ads.cpc,
                    avail=ads.availability,
                    currency_code=ads.currency_code,
                    currency_compatible=ads_curr_ok,
                    is_monetary=True,
                ),
                "ads_roas": _build_metric(
                    metric_id="ads_roas",
                    raw_value=ads.roas,
                    avail=ads.availability,
                    currency_code=ads.currency_code,
                    currency_compatible=ads_curr_ok,
                    is_monetary=True,
                ),
            }
            for m in ads_metrics.values():
                refs.append(
                    AiSupportingMetricRef(
                        tool_call_id=call_id,
                        source_code=detail.selected_source_code,
                        metric_id=m.metric_id,
                        value=m.value,
                        unit=m.unit,
                        status=m.status,
                        coverage_status=cov_by_sys.get("google_ads"),
                        canonical_product_id=detail.canonical_product_id,
                        currency_code=m.currency_code,
                    )
                )
            ads_block: dict[str, object] = {
                "availability_state": ads.availability.state,
                "metrics": {
                    k: _metric_to_dict(v, default_currency=ads.currency_code or member.currency)
                    for k, v in ads_metrics.items()
                },
            }
            if ads.currency_code and ads.currency_code != member.currency:
                ads_block["currency_code"] = ads.currency_code
            if ads.matched_skus:
                ads_block["matched_skus"] = list(ads.matched_skus)
            if ads.ambiguous_skus:
                ads_block["ambiguous_skus"] = list(ads.ambiguous_skus)
            if len(ads.feed_breakdown) > 1:
                ads_block["feed_breakdown"] = [
                    {
                        "product_language": f.product_language,
                        "product_feed_label": f.product_feed_label,
                        "cost": format_decimal_exact(f.cost),
                        "clicks": f.clicks,
                        "conversions": format_decimal_exact(f.conversions),
                        "roas": round(f.roas, 6) if f.roas is not None else None,
                    }
                    for f in ads.feed_breakdown[:8]
                ]
            elif len(ads.feed_breakdown) == 1:
                f0 = ads.feed_breakdown[0]
                ads_block["primary_feed"] = f"{f0.product_language}/{f0.product_feed_label}"
            if bundle.include_daily_trends and ads.daily_trend:
                ads_block["daily_trend"] = [
                    {
                        "date": pt.report_date.isoformat(),
                        "clicks": pt.clicks,
                        "cost": format_decimal_exact(pt.cost),
                        "conversions": format_decimal_exact(pt.conversions),
                    }
                    for pt in ads.daily_trend
                ]
            data["ads"] = ads_block

    return data, tuple(provs), coverages, _dedup_strings(limitations), tuple(refs)


def _normalize_compare_products(
    res: ProductComparisonResult,
    *,
    call_id: str,
) -> tuple[
    dict[str, object],
    tuple[AiSourceProvenance, ...],
    tuple[AiWindowCoverage, ...],
    tuple[str, ...],
    tuple[AiSupportingMetricRef, ...],
]:
    q = res.quality
    provs = _provenance_from_quality(
        source_code=res.source_code,
        quality=q,
        gsc_avail=res.products[0].current.gsc_availability if res.products else None,
        ga4_avail=res.products[0].current.ga4_availability if res.products else None,
        ads_avail=res.products[0].current.ads_availability if res.products else None,
    )
    coverages = _window_coverages_from_report(res.window_coverage)
    cov_by_sys: dict[str, AiCoverageStatus] = {c.source_system: c.status for c in coverages}
    limitations = list(res.window_coverage.warnings) + list(_limitations_from_quality(q))
    refs: list[AiSupportingMetricRef] = []

    products_out: list[dict[str, object]] = []
    for p in res.products:
        cur_metrics, cur_refs = _normalize_slice_metrics(
            p.current,
            currency=p.currency,
            ga4_currency_ok=q.currency_compatible,
            ads_currency_ok=q.ads_currency_compatible,
            ga4_purchase_observed=q.ga4_purchase_tracking_observed,
            cov_by_sys=cov_by_sys,
            call_id=call_id,
            source_code=res.source_code,
            canonical_product_id=p.canonical_product_id,
        )
        refs.extend(cur_refs)
        entry: dict[str, object] = {
            "canonical_product_id": p.canonical_product_id,
            "canonical_title": wrap_untrusted_data(p.canonical_title, max_chars=120),
            "sku": sanitize_untrusted_text(p.sku, max_chars=64),
            "stock_status": p.stock_status,
            "currency": p.currency,
            "ambiguous_ga4_withheld": p.current.ambiguous_sku_withheld,
            "ambiguous_ads_withheld": p.current.ads_ambiguous_sku_withheld,
            "current_metrics": cur_metrics,
        }
        if p.reference_deltas:
            entry["reference_deltas"] = [
                {
                    "metric_id": d.metric_id,
                    "comparable": d.comparable,
                    "absolute_change": (
                        format_decimal_exact(d.absolute_change)
                        if isinstance(d.absolute_change, Decimal)
                        else d.absolute_change
                    ),
                    "relative_change": d.relative_change,
                    "non_comparable_reason": d.non_comparable_reason,
                    "status": None if d.comparable else "incompatible",
                }
                for d in p.reference_deltas
                if d.metric_id in set(res.selected_metric_ids)
            ]
        products_out.append(entry)

    data: dict[str, object] = {
        "source_code": res.source_code,
        "date_from": res.date_from.isoformat(),
        "date_to": res.date_to.isoformat(),
        "selected_metric_ids": list(res.selected_metric_ids),
        "overlap_from": (
            res.window_coverage.overlap_from.isoformat()
            if res.window_coverage.overlap_from
            else None
        ),
        "overlap_to": (
            res.window_coverage.overlap_to.isoformat() if res.window_coverage.overlap_to else None
        ),
        "overlap_days": res.window_coverage.overlap_days,
        "products": products_out,
    }
    return data, provs, coverages, _dedup_strings(limitations), tuple(refs)


def _normalize_compare_periods(
    res: PeriodComparisonResult,
    *,
    call_id: str,
) -> tuple[
    dict[str, object],
    tuple[AiSourceProvenance, ...],
    tuple[AiWindowCoverage, ...],
    tuple[str, ...],
    tuple[AiSupportingMetricRef, ...],
]:
    q = res.current_quality
    provs = _provenance_from_quality(
        source_code=res.source_code,
        quality=q,
        gsc_avail=res.products[0].current.gsc_availability if res.products else None,
        ga4_avail=res.products[0].current.ga4_availability if res.products else None,
        ads_avail=res.products[0].current.ads_availability if res.products else None,
    )
    coverages = _window_coverages_from_report(
        res.current_window_coverage
    ) + _window_coverages_from_report(res.previous_window_coverage)
    cur_cov_by_sys: dict[str, AiCoverageStatus] = {
        c.source_system: c.status
        for c in _window_coverages_from_report(res.current_window_coverage)
    }
    prev_cov_by_sys: dict[str, AiCoverageStatus] = {
        c.source_system: c.status
        for c in _window_coverages_from_report(res.previous_window_coverage)
    }
    limitations = (
        list(res.current_window_coverage.warnings)
        + list(res.previous_window_coverage.warnings)
        + list(_limitations_from_quality(q))
    )
    refs: list[AiSupportingMetricRef] = []

    products_out: list[dict[str, object]] = []
    for p in res.products:
        cur_metrics, cur_refs = _normalize_slice_metrics(
            p.current,
            currency=p.currency,
            ga4_currency_ok=q.currency_compatible,
            ads_currency_ok=q.ads_currency_compatible,
            ga4_purchase_observed=q.ga4_purchase_tracking_observed,
            cov_by_sys=cur_cov_by_sys,
            call_id=call_id,
            source_code=res.source_code,
            canonical_product_id=p.canonical_product_id,
        )
        prev_metrics, _ = _normalize_slice_metrics(
            p.previous,
            currency=p.currency,
            ga4_currency_ok=res.previous_quality.currency_compatible,
            ads_currency_ok=res.previous_quality.ads_currency_compatible,
            ga4_purchase_observed=res.previous_quality.ga4_purchase_tracking_observed,
            cov_by_sys=prev_cov_by_sys,
            call_id=call_id,
            source_code=res.source_code,
            canonical_product_id=p.canonical_product_id,
        )
        refs.extend(cur_refs)
        products_out.append(
            {
                "canonical_product_id": p.canonical_product_id,
                "canonical_title": wrap_untrusted_data(p.canonical_title, max_chars=120),
                "sku": sanitize_untrusted_text(p.sku, max_chars=64),
                "current_metrics": cur_metrics,
                "previous_metrics": prev_metrics,
                "deltas": [
                    {
                        "metric_id": d.metric_id,
                        "comparable": d.comparable,
                        "absolute_change": (
                            format_decimal_exact(d.absolute_change)
                            if isinstance(d.absolute_change, Decimal)
                            else d.absolute_change
                        ),
                        "relative_change": d.relative_change,
                        "percentage_point_change": d.percentage_point_change,
                        "non_comparable_reason": d.non_comparable_reason,
                        "status": None if d.comparable else "incompatible",
                    }
                    for d in p.deltas
                    if d.metric_id in set(res.selected_metric_ids)
                ],
            }
        )

    data: dict[str, object] = {
        "source_code": res.source_code,
        "period_days": res.period_days,
        "current_date_from": res.current_date_from.isoformat(),
        "current_date_to": res.current_date_to.isoformat(),
        "previous_date_from": res.previous_date_from.isoformat(),
        "previous_date_to": res.previous_date_to.isoformat(),
        "selected_metric_ids": list(res.selected_metric_ids),
        "products": products_out,
    }
    return data, provs, coverages, _dedup_strings(limitations), tuple(refs)


def _normalize_distribution(d: MetricDistributionStats) -> dict[str, object]:
    eligible = not d.insufficient_evidence
    return {
        "metric_id": d.metric_id,
        "observed_count": d.observed_count,
        "missing_count": d.missing_or_unmatched_count + d.ambiguous_withheld_count,
        "eligible_for_benchmark": eligible,
        "status": "observed" if eligible else "insufficient_evidence",
        "min": format_decimal_exact(d.min_value)
        if isinstance(d.min_value, Decimal)
        else d.min_value,
        "median": format_decimal_exact(d.median_value)
        if isinstance(d.median_value, Decimal)
        else d.median_value,
        "p75": format_decimal_exact(d.q75_value)
        if isinstance(d.q75_value, Decimal)
        else d.q75_value,
        "max": format_decimal_exact(d.max_value)
        if isinstance(d.max_value, Decimal)
        else d.max_value,
        "target_percentile_rank": d.target_percentile_rank,
        "insufficient_reason": d.insufficient_evidence_reason,
    }


def _normalize_compare_cohort(
    res: CohortComparisonResult,
    *,
    call_id: str,
) -> tuple[
    dict[str, object],
    tuple[AiSourceProvenance, ...],
    tuple[AiWindowCoverage, ...],
    tuple[str, ...],
    tuple[AiSupportingMetricRef, ...],
]:
    q = res.quality
    provs = _provenance_from_quality(
        source_code=res.source_code,
        quality=q,
        gsc_avail=res.gsc_availability,
        ga4_avail=res.ga4_availability,
        ads_avail=res.ads_availability,
    )
    coverages = _window_coverages_from_report(res.window_coverage)
    cov_by_sys: dict[str, AiCoverageStatus] = {c.source_system: c.status for c in coverages}
    limitations = [
        *res.insufficient_evidence_reasons,
        res.percentile_convention_note,
        *res.window_coverage.warnings,
        *_limitations_from_quality(q),
    ]
    target_metrics, refs = _normalize_slice_metrics(
        res.target.current,
        currency=res.target.currency,
        ga4_currency_ok=q.currency_compatible,
        ads_currency_ok=q.ads_currency_compatible,
        ga4_purchase_observed=q.ga4_purchase_tracking_observed,
        cov_by_sys=cov_by_sys,
        call_id=call_id,
        source_code=res.source_code,
        canonical_product_id=res.target.canonical_product_id,
    )

    sel = res.cohort_selection
    agg = res.cohort_aggregates
    data: dict[str, object] = {
        "source_code": res.source_code,
        "date_from": res.date_from.isoformat(),
        "date_to": res.date_to.isoformat(),
        "target": {
            "canonical_product_id": res.target.canonical_product_id,
            "canonical_title": wrap_untrusted_data(res.target.canonical_title, max_chars=120),
            "sku": sanitize_untrusted_text(res.target.sku, max_chars=64),
            "metrics": target_metrics,
        },
        "cohort_selection": {
            "cohort_type": sel.cohort_type,
            "selected_category": (
                wrap_untrusted_data(sel.selected_category, max_chars=80)
                if sel.selected_category
                else None
            ),
            "selected_external_category_id": sel.selected_external_category_id,
            "exclude_target": sel.exclude_target,
            "eligible_cohort_size": sel.eligible_cohort_size,
            "canonical_deduplicated_members_removed": sel.canonical_deduplicated_members_removed,
        },
        "cohort_aggregates": {
            "gsc_observed_products": agg.gsc_observed_products,
            "ga4_observed_products": agg.ga4_observed_products,
            "ads_observed_products": agg.ads_observed_products,
            "ads_ambiguous_withheld_products": agg.ads_ambiguous_withheld_products,
            "gsc_clicks": agg.gsc_clicks,
            "gsc_impressions": agg.gsc_impressions,
            "gsc_ctr": agg.gsc_ctr,
            "gsc_avg_position": agg.gsc_avg_position,
            "ads_cost": format_decimal_exact(agg.ads_cost),
            "ads_clicks": agg.ads_clicks,
            "ads_conversions": format_decimal_exact(agg.ads_conversions),
            "ads_roas": agg.ads_roas,
        },
        "distributions": [
            _normalize_distribution(d)
            for d in res.distributions
            if d.metric_id in set(res.selected_metric_ids)
        ],
    }
    return data, provs, coverages, _dedup_strings(limitations), tuple(refs)


def _normalize_channel_overview(
    bundle: ChannelOverviewBundle,
    *,
    call_id: str,
) -> tuple[
    dict[str, object],
    tuple[AiSourceProvenance, ...],
    tuple[AiWindowCoverage, ...],
    tuple[str, ...],
    tuple[AiSupportingMetricRef, ...],
]:
    requested_days = (bundle.date_to - bundle.date_from).days + 1
    cov_status = coverage_status_from_counts(
        requested_days=requested_days,
        covered_days=bundle.covered_days,
    )
    cov_note = (
        f"Covered {bundle.covered_from}..{bundle.covered_to} "
        f"({bundle.covered_days}/{requested_days}d); remaining days are outside_coverage."
        if cov_status == "partial"
        else (
            f"No imported coverage for {bundle.date_from}..{bundle.date_to}."
            if cov_status == "outside_coverage"
            else None
        )
    )
    sys_name = "google_ads" if bundle.channel == "ads" else bundle.channel
    cov = AiWindowCoverage(
        source_system=sys_name,
        status=cov_status,
        requested_from=bundle.date_from,
        requested_to=bundle.date_to,
        covered_from=bundle.covered_from,
        covered_to=bundle.covered_to,
        requested_days=requested_days,
        covered_days=bundle.covered_days,
        uncovered_days=max(0, requested_days - bundle.covered_days),
        note=cov_note,
    )
    source_code = bundle.eligible_source_codes[0] if bundle.eligible_source_codes else bundle.code
    refs: list[AiSupportingMetricRef] = []

    if bundle.channel == "gsc" and bundle.gsc_summary is not None:
        g = bundle.gsc_summary
        no_obs = cov_status == "outside_coverage" or g.total_observation_rows == 0
        m_status: AiMetricStatus = (
            "not_observed" if no_obs else ("observed_zero" if g.total_clicks == 0 else "observed")
        )
        m_impr_status: AiMetricStatus = (
            "not_observed"
            if no_obs
            else ("observed_zero" if g.total_impressions == 0 else "observed")
        )
        clicks_m = build_ai_metric_value(
            metric_id="gsc_clicks",
            raw_value=None if no_obs else g.total_clicks,
            status=m_status,
        )
        impr_m = build_ai_metric_value(
            metric_id="gsc_impressions",
            raw_value=None if no_obs else g.total_impressions,
            status=m_impr_status,
        )
        ctr_m = build_ai_metric_value(
            metric_id="gsc_ctr",
            raw_value=None if no_obs else g.ctr,
            status="not_observed" if (no_obs or g.ctr is None) else "observed",
        )
        pos_m = build_ai_metric_value(
            metric_id="gsc_position",
            raw_value=None if no_obs else g.avg_position,
            status="not_observed" if (no_obs or g.avg_position is None) else "observed",
        )
        for m in (clicks_m, impr_m, ctr_m, pos_m):
            refs.append(
                AiSupportingMetricRef(
                    tool_call_id=call_id,
                    source_code=source_code,
                    metric_id=m.metric_id,
                    value=m.value,
                    unit=m.unit,
                    status=m.status,
                    coverage_status=cov_status,
                )
            )
        prov = AiSourceProvenance(
            source_system="gsc",
            source_code=source_code,
            property_or_account_code=g.property_code,
            time_zone=bundle.time_zone,
            last_import_at=g.quality.last_import_at,
            latest_data_date=g.quality.latest_data_date,
            freshness_note=g.quality.completeness_note,
        )
        data: dict[str, object] = {
            "channel": "gsc",
            "code": g.property_code,
            "display_name": wrap_untrusted_data(g.display_name, max_chars=96),
            "time_zone": bundle.time_zone,
            "total_observation_rows": g.total_observation_rows,
            "distinct_raw_urls": g.distinct_raw_urls,
            "matched_click_share": g.matched_click_share,
            "matched_impression_share": g.matched_impression_share,
            "metrics": {
                "gsc_clicks": _metric_to_dict(clicks_m),
                "gsc_impressions": _metric_to_dict(impr_m),
                "gsc_ctr": _metric_to_dict(ctr_m),
                "gsc_position": _metric_to_dict(pos_m),
            },
            "classification_breakdown": [
                {
                    "classification": b.classification,
                    "distinct_urls": b.distinct_urls,
                    "clicks": b.clicks,
                    "impressions": b.impressions,
                    "ctr": b.ctr,
                    "avg_position": b.avg_position,
                }
                for b in g.classification_breakdown
            ],
        }
        if bundle.include_daily_trends and g.daily_trend:
            data["daily_trend"] = [
                {
                    "date": pt.report_date.isoformat(),
                    "clicks": pt.clicks,
                    "impressions": pt.impressions,
                }
                for pt in g.daily_trend
            ]
        limitations = _dedup_strings(
            [
                g.quality.completeness_note,
                f"GSC reports daily metrics in {bundle.time_zone}.",
                "CTR is aggregated as SUM(clicks)/SUM(impressions); "
                "position is impression-weighted.",
                cov_note,
            ]
        )
        return data, (prov,), (cov,), limitations, tuple(refs)

    if bundle.channel == "ga4" and bundle.ga4_summary is not None:
        ga = bundle.ga4_summary
        no_obs = cov_status == "outside_coverage" or ga.total_fact_rows == 0
        purch_obs = bundle.purchase_tracking_observed
        if purch_obs is None:
            purch_obs = not ga.quality_warnings.zero_purchases_in_window

        views_m = build_ai_metric_value(
            metric_id="ga4_items_viewed",
            raw_value=None if no_obs else ga.reported_totals.items_viewed,
            status="not_observed" if no_obs else "observed",
        )
        atc_m = build_ai_metric_value(
            metric_id="ga4_items_added_to_cart",
            raw_value=None if no_obs else ga.reported_totals.items_added_to_cart,
            status="not_observed" if no_obs else "observed",
        )
        purch_status: AiMetricStatus = (
            "withheld" if purch_obs is False else ("not_observed" if no_obs else "observed")
        )
        purch_m = build_ai_metric_value(
            metric_id="ga4_items_purchased",
            raw_value=None
            if purch_status in ("withheld", "not_observed")
            else ga.reported_totals.items_purchased,
            status=purch_status,
        )
        rev_m = build_ai_metric_value(
            metric_id="ga4_item_revenue",
            raw_value=None
            if purch_status in ("withheld", "not_observed")
            else ga.reported_totals.item_revenue,
            status=purch_status,
            currency_code=ga.currency_code,
        )
        for m in (views_m, atc_m, purch_m, rev_m):
            refs.append(
                AiSupportingMetricRef(
                    tool_call_id=call_id,
                    source_code=source_code,
                    metric_id=m.metric_id,
                    value=m.value,
                    unit=m.unit,
                    status=m.status,
                    coverage_status=cov_status,
                    currency_code=m.currency_code,
                )
            )
        prov = AiSourceProvenance(
            source_system="ga4",
            source_code=source_code,
            property_or_account_code=ga.property_code,
            time_zone=ga.time_zone,
            currency_code=ga.currency_code,
            last_import_at=bundle.last_import_at,
            latest_data_date=bundle.latest_data_date,
        )
        data = {
            "channel": "ga4",
            "code": ga.property_code,
            "external_property_id": ga.ga4_property_id,
            "lifecycle_status": ga.lifecycle_status,
            "is_preferred": ga.is_preferred,
            "display_name": wrap_untrusted_data(ga.display_name, max_chars=96),
            "time_zone": ga.time_zone,
            "currency_code": ga.currency_code,
            "purchase_tracking_observed": purch_obs,
            "attributed_observation_coverage": ga.attributed_observation_coverage,
            "reported_metrics": {
                "ga4_items_viewed": _metric_to_dict(views_m),
                "ga4_items_added_to_cart": _metric_to_dict(atc_m),
                "ga4_items_purchased": _metric_to_dict(purch_m),
                "ga4_item_revenue": _metric_to_dict(rev_m),
            },
            "attributed_totals": {
                "items_viewed": ga.attributed_totals.items_viewed,
                "items_purchased": None if not purch_obs else ga.attributed_totals.items_purchased,
                "item_revenue": (
                    None
                    if not purch_obs
                    else format_decimal_exact(ga.attributed_totals.item_revenue)
                ),
            },
        }
        if bundle.include_daily_trends and bundle.ga4_daily_dates:
            data["daily_trend"] = [
                {
                    "date": d.isoformat(),
                    "items_viewed": v,
                    "items_purchased": None if not purch_obs else p,
                }
                for d, v, _a, p, _r in bundle.ga4_daily_dates
            ]
        limitations = _dedup_strings(
            [
                *ga.quality_warnings.measurement_notices,
                *ga.quality_warnings.data_truncation_reasons,
                cov_note,
            ]
        )
        return data, (prov,), (cov,), limitations, tuple(refs)

    ad = bundle.ads_summary
    assert ad is not None
    no_obs = cov_status == "outside_coverage" or (ad.campaign_rows == 0 and ad.product_rows == 0)
    cost_m = build_ai_metric_value(
        metric_id="ads_cost",
        raw_value=None if no_obs else ad.campaign_cost_eur,
        status="not_observed" if no_obs else "observed",
        currency_code=ad.currency_code,
    )
    clicks_m = build_ai_metric_value(
        metric_id="ads_clicks",
        raw_value=None if no_obs else ad.campaign_clicks,
        status="not_observed" if no_obs else "observed",
    )
    conv_m = build_ai_metric_value(
        metric_id="ads_conversions",
        raw_value=None if no_obs else ad.campaign_conversions,
        status="not_observed" if no_obs else "observed",
    )
    val_m = build_ai_metric_value(
        metric_id="ads_conversion_value",
        raw_value=None if no_obs else ad.campaign_conversions_value,
        status="not_observed" if no_obs else "observed",
        currency_code=ad.currency_code,
    )
    roas_m = build_ai_metric_value(
        metric_id="ads_roas",
        raw_value=None if no_obs else ad.campaign_roas,
        status="not_observed" if (no_obs or ad.campaign_roas is None) else "observed",
        currency_code=ad.currency_code,
    )
    for m in (cost_m, clicks_m, conv_m, val_m, roas_m):
        refs.append(
            AiSupportingMetricRef(
                tool_call_id=call_id,
                source_code=source_code,
                metric_id=m.metric_id,
                value=m.value,
                unit=m.unit,
                status=m.status,
                coverage_status=cov_status,
                currency_code=m.currency_code,
            )
        )
    prov = AiSourceProvenance(
        source_system="google_ads",
        source_code=source_code,
        property_or_account_code=ad.account_code,
        time_zone=bundle.time_zone,
        currency_code=ad.currency_code,
        last_import_at=bundle.last_import_at,
        latest_data_date=bundle.latest_data_date,
    )
    data = {
        "channel": "ads",
        "code": ad.account_code,
        "customer_id": ad.customer_id,
        "display_name": wrap_untrusted_data(ad.display_name, max_chars=96),
        "time_zone": bundle.time_zone,
        "currency_code": ad.currency_code,
        "campaign_metrics": {
            "ads_cost": _metric_to_dict(cost_m),
            "ads_clicks": _metric_to_dict(clicks_m),
            "ads_conversions": _metric_to_dict(conv_m),
            "ads_conversion_value": _metric_to_dict(val_m),
            "ads_roas": _metric_to_dict(roas_m),
        },
        "product_feed_totals": {
            "product_cost": format_decimal_exact(ad.product_cost_eur),
            "product_clicks": ad.product_clicks,
            "product_conversions": format_decimal_exact(ad.product_conversions),
            "product_conversions_value": format_decimal_exact(ad.product_conversions_value),
            "non_search_campaign_cost": format_decimal_exact(ad.non_search_campaign_cost_eur),
            "product_cost_share_of_non_search": ad.product_cost_share_of_non_search,
        },
        "identity_coverage": {
            "distinct_skus": ad.identity_coverage.distinct_product_item_ids,
            "exact_matched_skus": ad.identity_coverage.exact_matched_ids,
            "ambiguous_skus": list(ad.identity_coverage.ambiguous_skus[:15]),
            "unmatched_skus": ad.identity_coverage.unmatched_ids,
            "matched_cost_share": ad.identity_coverage.matched_cost_share,
        },
        "channel_breakdown": [
            {
                "channel_type": ch.advertising_channel_type,
                "cost": format_decimal_exact(ch.cost_eur),
                "clicks": ch.clicks,
                "conversions": format_decimal_exact(ch.conversions),
                "roas": round(ch.roas, 6) if ch.roas is not None else None,
            }
            for ch in ad.channel_breakdown
        ],
    }
    limitations = _dedup_strings([*ad.limitations, cov_note])
    return data, (prov,), (cov,), limitations, tuple(refs)


def _trim_dict_strings(obj: Any, max_len: int) -> Any:
    if isinstance(obj, str):
        if obj.startswith("<untrusted_data>") and obj.endswith("</untrusted_data>"):
            inner = obj[len("<untrusted_data>") : -len("</untrusted_data>")]
            return wrap_untrusted_data(inner, max_chars=max_len)
        return obj[: max(0, max_len - 3)] + "..." if len(obj) > max_len else obj
    if isinstance(obj, list):
        return [_trim_dict_strings(x, max_len) for x in cast(list[object], obj)]
    if isinstance(obj, dict):
        return {k: _trim_dict_strings(v, max_len) for k, v in cast(dict[str, object], obj).items()}
    return obj


def _compact_envelope(
    envelope: dict[str, object],
    *,
    max_bytes: int,
) -> tuple[dict[str, object], str, bool]:
    serialized = _serialize_compact_json(envelope)
    if len(serialized.encode("utf-8")) <= max_bytes:
        return envelope, serialized, False

    working = cast(dict[str, object], json.loads(serialized))
    working["compacted"] = True
    raw_data = working.get("data")
    data: dict[str, object] = (
        cast(dict[str, object], raw_data) if isinstance(raw_data, dict) else {}
    )
    working["data"] = data

    # Stage 1: drop optional verbose breakdowns while retaining provenance, coverages, limitations
    for optional_key in ("daily_trend", "feed_breakdown", "channel_breakdown", "localized_urls"):
        data.pop(optional_key, None)
    for nested_key in ("gsc", "ga4", "ads", "commercial"):
        nested_raw = data.get(nested_key)
        if isinstance(nested_raw, dict):
            nested = cast(dict[str, object], nested_raw)
            for opt in ("daily_trend", "feed_breakdown", "language_breakdown", "localized_urls"):
                nested.pop(opt, None)

    serialized = _serialize_compact_json(working)
    if len(serialized.encode("utf-8")) <= max_bytes:
        return working, serialized, True

    # Stage 2: shrink secondary collections (keep limitations/coverages/provenance intact)
    for cap in (12, 6, 3, 1):
        for col_key in (
            "items",
            "products",
            "distributions",
            "category_options",
            "gsc_properties",
            "ga4_properties",
            "ads_accounts",
            "classification_breakdown",
        ):
            val_raw = data.get(col_key)
            if isinstance(val_raw, list):
                val_list = cast(list[object], val_raw)
                if len(val_list) > cap:
                    data[col_key] = val_list[:cap]
                    data[f"{col_key}_compacted_to"] = cap
        serialized = _serialize_compact_json(working)
        if len(serialized.encode("utf-8")) <= max_bytes:
            return working, serialized, True

    # Stage 3: trim untrusted text labels while preserving exact numeric metrics and limitations
    for max_txt in (96, 48):
        working["data"] = cast(object, _trim_dict_strings(data, max_txt))
        serialized = _serialize_compact_json(working)
        if len(serialized.encode("utf-8")) <= max_bytes:
            return working, serialized, True

    # Stage 4: keep only essential core metrics + mandatory provenance/coverages/limitations
    minimal_envelope: dict[str, object] = {
        "tool_name": working.get("tool_name"),
        "call_id": working.get("call_id"),
        "compacted": True,
        "provenance": working.get("provenance", []),
        "coverages": working.get("coverages", []),
        "limitations": working.get("limitations", []),
        "data": {
            "summary_note": "Data compacted to satisfy 8192-byte budget; limitations preserved."
        },
    }
    serialized = _serialize_compact_json(minimal_envelope)
    if len(serialized.encode("utf-8")) > max_bytes:
        # Preserve mandatory fields cleanly by shortening only free-form provenance notes if huge
        lims_raw = minimal_envelope.get("limitations", [])
        if isinstance(lims_raw, list):
            lims_list = cast(list[object], lims_raw)
            minimal_envelope["limitations"] = [str(item)[:180] for item in lims_list[:8]]
        provs_raw = minimal_envelope.get("provenance", [])
        if isinstance(provs_raw, list):
            for p_raw in cast(list[object], provs_raw):
                if isinstance(p_raw, dict):
                    cast(dict[str, object], p_raw).pop("freshness_note", None)
        serialized = _serialize_compact_json(minimal_envelope)
    return minimal_envelope, serialized, True


class AiEvidenceNormalizer:
    """Converts PIP domain query outputs into bounded, sanitized AI evidence envelopes."""

    def __init__(self, *, max_payload_bytes: int = DEFAULT_MAX_EVIDENCE_PAYLOAD_BYTES) -> None:
        self._max_payload_bytes = max_payload_bytes

    def normalize(
        self,
        *,
        tool_name: AiToolName,
        call_id: str,
        raw_result: object,
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> AiEvidencePayload:
        """Normalize any of the 7 approved tool outputs into an <= 8 KiB AiEvidencePayload."""
        if tool_name == "get_intelligence_context" and isinstance(raw_result, IntelligenceContext):
            data, provs, covs, lims, refs = _normalize_context(raw_result, call_id=call_id)
        elif tool_name == "search_unified_products" and isinstance(
            raw_result, UnifiedProductListPage
        ):
            assert date_from is not None and date_to is not None
            data, provs, covs, lims, refs = _normalize_search_products(
                raw_result, call_id=call_id, date_from=date_from, date_to=date_to
            )
        elif tool_name == "get_product_performance" and isinstance(
            raw_result, ProductPerformanceBundle
        ):
            data, provs, covs, lims, refs = _normalize_product_performance(
                raw_result, call_id=call_id
            )
        elif tool_name == "compare_products" and isinstance(raw_result, ProductComparisonResult):
            data, provs, covs, lims, refs = _normalize_compare_products(raw_result, call_id=call_id)
        elif tool_name == "compare_periods" and isinstance(raw_result, PeriodComparisonResult):
            data, provs, covs, lims, refs = _normalize_compare_periods(raw_result, call_id=call_id)
        elif tool_name == "compare_cohort" and isinstance(raw_result, CohortComparisonResult):
            data, provs, covs, lims, refs = _normalize_compare_cohort(raw_result, call_id=call_id)
        elif tool_name == "get_channel_overview" and isinstance(raw_result, ChannelOverviewBundle):
            data, provs, covs, lims, refs = _normalize_channel_overview(raw_result, call_id=call_id)
        else:
            raise TypeError(
                f"Unexpected result type {type(raw_result).__name__} for tool '{tool_name}'."
            )

        primary_sc = provs[0].source_code if provs else None
        envelope: dict[str, object] = {
            "tool_name": tool_name,
            "call_id": call_id,
            "provenance": [
                _provenance_to_dict(p, primary_source_code=(None if idx == 0 else primary_sc))
                for idx, p in enumerate(provs)
            ],
            "coverages": [_coverage_to_dict(c) for c in covs],
            "limitations": list(lims),
            "data": data,
        }
        compacted_env, serialized, was_compacted = _compact_envelope(
            envelope, max_bytes=self._max_payload_bytes
        )
        final_data = cast(Mapping[str, object], compacted_env.get("data", data))
        payload_bytes = len(serialized.encode("utf-8"))
        return AiEvidencePayload(
            tool_name=tool_name,
            call_id=call_id,
            data=final_data,
            provenance=provs,
            coverages=covs,
            limitations=lims,
            supporting_metrics=refs,
            serialized_json=serialized,
            payload_bytes=payload_bytes,
            estimated_tokens=estimate_tokens(serialized),
            compacted=was_compacted,
        )
