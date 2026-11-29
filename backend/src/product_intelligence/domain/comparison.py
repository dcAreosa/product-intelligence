"""Comparison-layer metric registry and contract definitions for Milestone 5.2."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

MIN_BENCHMARK_OBSERVED_SIZE = 3
PERCENTILE_METHOD_LABEL = "linear_type7_midrank_ties"
PERCENTILE_CONVENTION_NOTE = (
    "Quartiles/median use Type 7 linear interpolation over observed non-missing products; "
    "target percentile rank uses mid-rank tie handling (below + 0.5 * equal) / observed * 100."
)

MetricSourceSystem = Literal["woocommerce", "gsc", "ga4", "google_ads"]
MetricAggregationKind = Literal["point_in_time", "additive", "ratio", "weighted_average"]
ComparisonSubjectKind = Literal["product", "category", "cohort", "period"]

STANDARD_GRAIN_LIMITATIONS: tuple[str, ...] = (
    "GSC metrics are page/day grain across localized URLs; organic clicks do not prove GA4 "
    "purchase causation.",
    "GA4 item metrics are daily itemId/itemVariant grain; visitor-level purchase conversion rates "
    "must not be derived from aggregated item quantities.",
    "GA4 item revenue reflects tracked order-item revenue, not settled WooCommerce net revenue "
    "or profit.",
    "Google Ads product metrics come from Shopping/product feed performance (PMax product offers "
    "and Standard Shopping) aggregated across feeds by exact normalized SKU; residual campaign "
    "spend (Search and non-product assets) is never forced onto individual SKUs.",
    "Google Ads conversions and conversion value reflect platform-attributed conversion credit "
    "(e.g. fractional DDA conversions), not settled WooCommerce net revenue or GA4 item purchases.",
    "Google Ads product-level Shopping impressions represent offer impressions and must not be "
    "summed as unique campaign reach or conflated with campaign-level impressions.",
    "WPML display-as-translated languages share Spanish canonical product content rather than "
    "independent localized copy.",
)


@dataclass(frozen=True, slots=True)
class MetricRegistryEntry:
    """Formal semantics for a single cross-source analytical metric."""

    metric_id: str
    source_system: MetricSourceSystem
    display_name: str
    unit: str
    aggregation_kind: MetricAggregationKind
    numerator_metric_id: str | None = None
    denominator_metric_id: str | None = None
    weight_metric_id: str | None = None
    zero_vs_missing_rule: str = "missing_not_zero"
    notes: str = ""


METRIC_REGISTRY: tuple[MetricRegistryEntry, ...] = (
    MetricRegistryEntry(
        metric_id="woo_price",
        source_system="woocommerce",
        display_name="Snapshot Price",
        unit="currency",
        aggregation_kind="point_in_time",
        zero_vs_missing_rule="null_means_unpriced_or_missing",
        notes="Point-in-time snapshot base price in store currency; do not sum across periods.",
    ),
    MetricRegistryEntry(
        metric_id="woo_stock_status",
        source_system="woocommerce",
        display_name="Snapshot Stock Status",
        unit="enum",
        aggregation_kind="point_in_time",
        zero_vs_missing_rule="explicit_enum",
        notes="Snapshot availability enum (instock/outofstock/onbackorder); not live inventory.",
    ),
    MetricRegistryEntry(
        metric_id="woo_stock_quantity",
        source_system="woocommerce",
        display_name="Snapshot Stock Quantity",
        unit="units",
        aggregation_kind="point_in_time",
        zero_vs_missing_rule="null_when_unmanaged_or_unknown",
        notes="Available only when manage_stock is enabled in WooCommerce.",
    ),
    MetricRegistryEntry(
        metric_id="gsc_clicks",
        source_system="gsc",
        display_name="Organic Clicks",
        unit="count",
        aggregation_kind="additive",
        zero_vs_missing_rule="missing_rows_not_assumed_zero",
        notes="Additive across days and non-overlapping URL aliases for one GSC property.",
    ),
    MetricRegistryEntry(
        metric_id="gsc_impressions",
        source_system="gsc",
        display_name="Organic Impressions",
        unit="count",
        aggregation_kind="additive",
        zero_vs_missing_rule="missing_rows_not_assumed_zero",
        notes="Additive across days and non-overlapping URL aliases for one GSC property.",
    ),
    MetricRegistryEntry(
        metric_id="gsc_ctr",
        source_system="gsc",
        display_name="Organic CTR",
        unit="ratio",
        aggregation_kind="ratio",
        numerator_metric_id="gsc_clicks",
        denominator_metric_id="gsc_impressions",
        zero_vs_missing_rule="null_when_impressions_zero",
        notes="Derived as SUM(clicks) / SUM(impressions); never average daily CTRs.",
    ),
    MetricRegistryEntry(
        metric_id="gsc_avg_position",
        source_system="gsc",
        display_name="Organic Average Position",
        unit="rank",
        aggregation_kind="weighted_average",
        weight_metric_id="gsc_impressions",
        zero_vs_missing_rule="null_when_impressions_zero",
        notes="Derived as SUM(position * impressions) / SUM(impressions).",
    ),
    MetricRegistryEntry(
        metric_id="ga4_items_viewed",
        source_system="ga4",
        display_name="Items Viewed",
        unit="units",
        aggregation_kind="additive",
        zero_vs_missing_rule="missing_rows_not_assumed_zero",
        notes="Additive within one GA4 property and currency; never aggregate legacy + active.",
    ),
    MetricRegistryEntry(
        metric_id="ga4_items_added_to_cart",
        source_system="ga4",
        display_name="Items Added to Cart",
        unit="units",
        aggregation_kind="additive",
        zero_vs_missing_rule="missing_rows_not_assumed_zero",
        notes="Item-unit quantity from add_to_cart payloads, distinct from eventCount.",
    ),
    MetricRegistryEntry(
        metric_id="ga4_items_purchased",
        source_system="ga4",
        display_name="Items Purchased",
        unit="units",
        aggregation_kind="additive",
        zero_vs_missing_rule="require_purchase_tracking_observed",
        notes="Valid only when property has verified purchase instrumentation.",
    ),
    MetricRegistryEntry(
        metric_id="ga4_item_revenue",
        source_system="ga4",
        display_name="GA4 Item Revenue",
        unit="currency",
        aggregation_kind="additive",
        zero_vs_missing_rule="require_purchase_tracking_observed",
        notes="Analytical item revenue in single property currency; not net revenue or profit.",
    ),
    MetricRegistryEntry(
        metric_id="ads_impressions",
        source_system="google_ads",
        display_name="Ads Impressions",
        unit="count",
        aggregation_kind="additive",
        zero_vs_missing_rule="missing_rows_not_assumed_zero",
        notes=(
            "Shopping/product offer impressions summed across matching feed slices for one SKU; "
            "do not conflate with campaign-level reach or GSC impressions."
        ),
    ),
    MetricRegistryEntry(
        metric_id="ads_clicks",
        source_system="google_ads",
        display_name="Ads Clicks",
        unit="count",
        aggregation_kind="additive",
        zero_vs_missing_rule="missing_rows_not_assumed_zero",
        notes=(
            "Additive product-level paid clicks across matching feed slices in single account "
            "currency."
        ),
    ),
    MetricRegistryEntry(
        metric_id="ads_cost",
        source_system="google_ads",
        display_name="Ads Spend",
        unit="currency",
        aggregation_kind="additive",
        zero_vs_missing_rule="missing_rows_not_assumed_zero",
        notes=(
            "Exact Decimal cost converted from cost_micros / 1_000_000 in account currency; "
            "covers Shopping/product observations only, excluding non-product campaign spend."
        ),
    ),
    MetricRegistryEntry(
        metric_id="ads_conversions",
        source_system="google_ads",
        display_name="Ads Conversions",
        unit="decimal_count",
        aggregation_kind="additive",
        zero_vs_missing_rule="missing_rows_not_assumed_zero",
        notes=(
            "Fractional Google Ads platform-attributed conversions (DDA); preserve decimal "
            "precision and never merge with GA4 items_purchased."
        ),
    ),
    MetricRegistryEntry(
        metric_id="ads_conversion_value",
        source_system="google_ads",
        display_name="Ads Conversion Value",
        unit="currency",
        aggregation_kind="additive",
        zero_vs_missing_rule="missing_rows_not_assumed_zero",
        notes=(
            "Exact Decimal platform-attributed conversion value in single account currency; "
            "distinct from settled WooCommerce revenue and GA4 item revenue."
        ),
    ),
    MetricRegistryEntry(
        metric_id="ads_ctr",
        source_system="google_ads",
        display_name="Ads CTR",
        unit="ratio",
        aggregation_kind="ratio",
        numerator_metric_id="ads_clicks",
        denominator_metric_id="ads_impressions",
        zero_vs_missing_rule="null_when_impressions_zero",
        notes="Derived as SUM(ads_clicks) / SUM(ads_impressions); never average daily CTRs.",
    ),
    MetricRegistryEntry(
        metric_id="ads_cpc",
        source_system="google_ads",
        display_name="Ads Avg CPC",
        unit="currency",
        aggregation_kind="ratio",
        numerator_metric_id="ads_cost",
        denominator_metric_id="ads_clicks",
        zero_vs_missing_rule="null_when_clicks_zero",
        notes="Derived as SUM(ads_cost) / SUM(ads_clicks); null when clicks == 0.",
    ),
    MetricRegistryEntry(
        metric_id="ads_roas",
        source_system="google_ads",
        display_name="Ads ROAS",
        unit="ratio",
        aggregation_kind="ratio",
        numerator_metric_id="ads_conversion_value",
        denominator_metric_id="ads_cost",
        zero_vs_missing_rule="null_when_cost_zero",
        notes="Derived as SUM(ads_conversion_value) / SUM(ads_cost); null when spend <= 0.",
    ),
)

METRIC_REGISTRY_BY_ID: dict[str, MetricRegistryEntry] = {
    entry.metric_id: entry for entry in METRIC_REGISTRY
}


@dataclass(frozen=True, slots=True)
class ComparisonDelta:
    """Contract shape for Milestone 5.2 absolute, relative, and percentage-point comparisons."""

    metric_id: str
    baseline_value: Decimal | float | int | str | None
    target_value: Decimal | float | int | str | None
    absolute_change: Decimal | float | None
    relative_change: float | None
    comparable: bool = True
    non_comparable_reason: str | None = None
    percentage_point_change: float | None = None


@dataclass(frozen=True, slots=True)
class SourceCoverageWindow:
    """Actual imported reporting coverage vs requested window for one source property."""

    source_system: Literal["gsc", "ga4", "google_ads"]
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


@dataclass(frozen=True, slots=True)
class WindowCoverageReport:
    """Combined reporting-window overlap and timezone disclosure across analytical sources."""

    requested_from: date
    requested_to: date
    requested_days: int
    gsc: SourceCoverageWindow
    ga4: SourceCoverageWindow
    overlap_from: date | None
    overlap_to: date | None
    overlap_days: int
    timezone_notes: tuple[str, ...]
    warnings: tuple[str, ...]
    ads: SourceCoverageWindow | None = None


@dataclass(frozen=True, slots=True)
class ComparisonScopeRequest:
    """User-directed scope for Milestone 5.2 comparison API requests."""

    source_code: str
    subject_kind: ComparisonSubjectKind
    baseline_date_from: date
    baseline_date_to: date
    target_date_from: date
    target_date_to: date
    gsc_property_code: str | None = None
    ga4_property_code: str | None = None
    canonical_product_ids: tuple[int, ...] = ()
    category_name: str | None = None


def compute_previous_period(date_from: date, date_to: date) -> tuple[date, date]:
    """Return equal-length calendar period ending immediately before ``date_from``."""
    if date_from > date_to:
        raise ValueError(f"date_from ({date_from}) must be <= date_to ({date_to}).")
    days = (date_to - date_from).days + 1
    prev_to = date_from - timedelta(days=1)
    prev_from = date_from - timedelta(days=days)
    return prev_from, prev_to


def compute_metric_delta(
    *,
    metric_id: str,
    baseline_value: Decimal | float | int | str | None,
    target_value: Decimal | float | int | str | None,
    comparable: bool = True,
    non_comparable_reason: str | None = None,
) -> ComparisonDelta:
    """Compute registry-compliant absolute, relative, and percentage-point deltas."""
    entry = METRIC_REGISTRY_BY_ID.get(metric_id)
    if entry is None:
        raise ValueError(f"Unknown metric_id '{metric_id}' not present in METRIC_REGISTRY.")

    if not comparable:
        return ComparisonDelta(
            metric_id=metric_id,
            baseline_value=baseline_value,
            target_value=target_value,
            absolute_change=None,
            relative_change=None,
            comparable=False,
            non_comparable_reason=non_comparable_reason
            or f"Metric '{metric_id}' is not comparable for the selected scopes.",
            percentage_point_change=None,
        )

    if entry.unit == "enum" or isinstance(baseline_value, str) or isinstance(target_value, str):
        return ComparisonDelta(
            metric_id=metric_id,
            baseline_value=baseline_value,
            target_value=target_value,
            absolute_change=None,
            relative_change=None,
            comparable=(baseline_value is not None and target_value is not None),
            non_comparable_reason=(
                None
                if (baseline_value is not None and target_value is not None)
                else f"Missing value for categorical metric '{metric_id}'."
            ),
            percentage_point_change=None,
        )

    if baseline_value is None or target_value is None:
        missing_side = (
            "both scopes"
            if baseline_value is None and target_value is None
            else ("baseline scope" if baseline_value is None else "target scope")
        )
        return ComparisonDelta(
            metric_id=metric_id,
            baseline_value=baseline_value,
            target_value=target_value,
            absolute_change=None,
            relative_change=None,
            comparable=False,
            non_comparable_reason=(
                non_comparable_reason
                or f"Cannot compare '{entry.display_name}': value unavailable for {missing_side}."
            ),
            percentage_point_change=None,
        )

    if isinstance(baseline_value, Decimal) or isinstance(target_value, Decimal):
        b_dec = (
            baseline_value if isinstance(baseline_value, Decimal) else Decimal(str(baseline_value))
        )
        t_dec = target_value if isinstance(target_value, Decimal) else Decimal(str(target_value))
        abs_change: Decimal | float = t_dec - b_dec
        rel_change = float((t_dec - b_dec) / b_dec) if b_dec != Decimal("0") else None
        is_pct_ratio = entry.aggregation_kind == "ratio" and entry.metric_id in {
            "gsc_ctr",
            "ads_ctr",
        }
        pp_change = round(float(t_dec - b_dec) * 100.0, 4) if is_pct_ratio else None
    else:
        b_flt = float(baseline_value)
        t_flt = float(target_value)
        raw_abs = t_flt - b_flt
        abs_change = (
            int(target_value) - int(baseline_value)
            if isinstance(baseline_value, int)
            and isinstance(target_value, int)
            and not isinstance(baseline_value, bool)
            and not isinstance(target_value, bool)
            else round(raw_abs, 6)
        )
        rel_change = (raw_abs / b_flt) if b_flt != 0.0 else None
        is_pct_ratio = entry.aggregation_kind == "ratio" and entry.metric_id in {
            "gsc_ctr",
            "ads_ctr",
        }
        pp_change = round(raw_abs * 100.0, 4) if is_pct_ratio else None

    return ComparisonDelta(
        metric_id=metric_id,
        baseline_value=baseline_value,
        target_value=target_value,
        absolute_change=abs_change,
        relative_change=round(rel_change, 6) if rel_change is not None else None,
        comparable=True,
        non_comparable_reason=None,
        percentage_point_change=pp_change,
    )


def _source_coverage_label(source_system: Literal["gsc", "ga4", "google_ads"]) -> str:
    if source_system == "gsc":
        return "GSC"
    if source_system == "ga4":
        return "GA4"
    return "Google Ads"


def _compute_source_coverage_window(
    *,
    source_system: Literal["gsc", "ga4", "google_ads"],
    property_code: str | None,
    time_zone: str,
    requested_from: date,
    requested_to: date,
    imported_min_date: date | None,
    imported_max_date: date | None,
) -> SourceCoverageWindow:
    requested_days = (requested_to - requested_from).days + 1
    label = _source_coverage_label(source_system)
    if property_code is None or imported_min_date is None or imported_max_date is None:
        subject = "account" if source_system == "google_ads" else "property"
        reason = (
            f"{label} {subject} is not configured."
            if property_code is None
            else (
                f"{label} '{property_code}' has no imported facts covering "
                f"{requested_from}..{requested_to}."
            )
        )
        return SourceCoverageWindow(
            source_system=source_system,
            property_code=property_code,
            time_zone=time_zone,
            requested_from=requested_from,
            requested_to=requested_to,
            requested_days=requested_days,
            imported_min_date=imported_min_date,
            imported_max_date=imported_max_date,
            covered_from=None,
            covered_to=None,
            covered_days=0,
            uncovered_days=requested_days,
            warning=reason,
        )

    cov_from = max(requested_from, imported_min_date)
    cov_to = min(requested_to, imported_max_date)
    if cov_from <= cov_to:
        covered_days = (cov_to - cov_from).days + 1
    else:
        cov_from = None
        cov_to = None
        covered_days = 0
    uncovered_days = requested_days - covered_days

    warning: str | None = None
    if uncovered_days > 0:
        if covered_days == 0:
            warning = (
                f"{label} '{property_code}' imported data spans "
                f"{imported_min_date}..{imported_max_date}; 0 of {requested_days} requested days "
                f"({requested_from}..{requested_to}) are covered (unavailable dates are not zero)."
            )
        else:
            missing_parts: list[str] = []
            if cov_from is not None and requested_from < cov_from:
                missing_parts.append(f"{requested_from}..{cov_from - timedelta(days=1)}")
            if cov_to is not None and requested_to > cov_to:
                missing_parts.append(f"{cov_to + timedelta(days=1)}..{requested_to}")
            warning = (
                f"{label} '{property_code}' covers {cov_from}..{cov_to} "
                f"({uncovered_days} uncovered day(s): {', '.join(missing_parts)}; "
                "unavailable dates are not zero)."
            )

    return SourceCoverageWindow(
        source_system=source_system,
        property_code=property_code,
        time_zone=time_zone,
        requested_from=requested_from,
        requested_to=requested_to,
        requested_days=requested_days,
        imported_min_date=imported_min_date,
        imported_max_date=imported_max_date,
        covered_from=cov_from,
        covered_to=cov_to,
        covered_days=covered_days,
        uncovered_days=uncovered_days,
        warning=warning,
    )


def build_window_coverage_report(
    *,
    requested_from: date,
    requested_to: date,
    gsc_property_code: str | None,
    gsc_imported_min_date: date | None,
    gsc_imported_max_date: date | None,
    ga4_property_code: str | None,
    ga4_time_zone: str | None,
    ga4_imported_min_date: date | None,
    ga4_imported_max_date: date | None,
    ads_account_code: str | None = None,
    ads_time_zone: str | None = None,
    ads_imported_min_date: date | None = None,
    ads_imported_max_date: date | None = None,
) -> WindowCoverageReport:
    """Compute explicit overlap and uncovered-date warnings across GSC, GA4, and Google Ads."""
    gsc_win = _compute_source_coverage_window(
        source_system="gsc",
        property_code=gsc_property_code,
        time_zone="America/Los_Angeles (Pacific Time)",
        requested_from=requested_from,
        requested_to=requested_to,
        imported_min_date=gsc_imported_min_date,
        imported_max_date=gsc_imported_max_date,
    )
    ga4_tz = ga4_time_zone or "UTC"
    ga4_win = _compute_source_coverage_window(
        source_system="ga4",
        property_code=ga4_property_code,
        time_zone=ga4_tz,
        requested_from=requested_from,
        requested_to=requested_to,
        imported_min_date=ga4_imported_min_date,
        imported_max_date=ga4_imported_max_date,
    )
    ads_tz = ads_time_zone or "UTC"
    ads_win = (
        _compute_source_coverage_window(
            source_system="google_ads",
            property_code=ads_account_code,
            time_zone=ads_tz,
            requested_from=requested_from,
            requested_to=requested_to,
            imported_min_date=ads_imported_min_date,
            imported_max_date=ads_imported_max_date,
        )
        if ads_account_code is not None
        else None
    )

    configured_windows = [
        w
        for w in (
            gsc_win if gsc_property_code is not None else None,
            ga4_win if ga4_property_code is not None else None,
            ads_win,
        )
        if w is not None
    ]

    overlap_from: date | None = None
    overlap_to: date | None = None
    overlap_days = 0
    if len(configured_windows) >= 2 and all(
        w.covered_from is not None and w.covered_to is not None for w in configured_windows
    ):
        cand_from = max(w.covered_from for w in configured_windows if w.covered_from is not None)
        cand_to = min(w.covered_to for w in configured_windows if w.covered_to is not None)
        if cand_from <= cand_to:
            overlap_from = cand_from
            overlap_to = cand_to
            overlap_days = (cand_to - cand_from).days + 1

    warnings: list[str] = []
    if gsc_win.warning:
        warnings.append(gsc_win.warning)
    if ga4_win.warning:
        warnings.append(ga4_win.warning)
    if ads_win is not None and ads_win.warning:
        warnings.append(ads_win.warning)
    if len(configured_windows) >= 2 and any(w.uncovered_days > 0 for w in configured_windows):
        labels = " and ".join(_source_coverage_label(w.source_system) for w in configured_windows)
        if overlap_from is not None and overlap_to is not None:
            warnings.append(
                f"Overlapping available window across {labels}: {overlap_from}..{overlap_to} "
                f"({overlap_days} day(s))."
            )
        else:
            warnings.append(f"Selected window has no overlapping imported dates across {labels}.")

    timezone_notes_list = [
        "GSC reporting dates follow Pacific Time (America/Los_Angeles).",
        f"GA4 reporting dates follow property timezone ({ga4_tz}).",
    ]
    if ads_win is not None:
        timezone_notes_list.append(
            f"Google Ads reporting dates follow account timezone ({ads_tz})."
        )

    return WindowCoverageReport(
        requested_from=requested_from,
        requested_to=requested_to,
        requested_days=(requested_to - requested_from).days + 1,
        gsc=gsc_win,
        ga4=ga4_win,
        ads=ads_win,
        overlap_from=overlap_from,
        overlap_to=overlap_to,
        overlap_days=overlap_days,
        timezone_notes=tuple(timezone_notes_list),
        warnings=tuple(warnings),
    )


@dataclass(frozen=True, slots=True)
class MetricDistributionStats:
    """Product-grain cohort distribution vs target comparison without zero-filling missing data."""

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
    difference_from_median: ComparisonDelta | None
    insufficient_evidence: bool
    insufficient_evidence_reason: str | None = None
    percentile_method: str = PERCENTILE_METHOD_LABEL


def _linear_quantile(sorted_vals: list[float], q: float) -> float:
    """Compute Type 7 (linear interpolation) quantile on sorted float values."""
    n = len(sorted_vals)
    if n == 0:
        raise ValueError("Cannot compute quantile of empty sequence.")
    if n == 1:
        return sorted_vals[0]
    pos = q * (n - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return sorted_vals[lo]
    frac = pos - lo
    return sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo])


def _midrank_percentile(sorted_vals: list[float], target: float) -> float:
    """Compute mid-rank percentile (0..100) with explicit 0.5 tie weighting."""
    n = len(sorted_vals)
    below = sum(1 for v in sorted_vals if v < target)
    equal = sum(1 for v in sorted_vals if v == target)
    return round(((below + 0.5 * equal) / n) * 100.0, 2)


def _format_dist_value(raw: float, metric_unit: str, metric_id: str = "") -> float | Decimal:
    if metric_unit == "currency":
        if metric_id.startswith("ads_"):
            return Decimal(f"{raw:.6f}")
        return Decimal(f"{raw:.2f}")
    return round(raw, 6)


def compute_metric_distribution(
    *,
    metric_id: str,
    eligible_count: int,
    observed_values: list[Decimal | float | int],
    ambiguous_withheld_count: int,
    cohort_aggregate_value: Decimal | float | int | None,
    target_value: Decimal | float | int | str | None,
    comparable: bool = True,
    non_comparable_reason: str | None = None,
) -> MetricDistributionStats:
    """Compute exact product-level distribution and target median delta for one metric."""
    entry = METRIC_REGISTRY_BY_ID.get(metric_id)
    if entry is None:
        raise ValueError(f"Unknown metric_id '{metric_id}' not present in METRIC_REGISTRY.")

    observed_count = len(observed_values)
    missing_count = max(0, eligible_count - observed_count)
    target_num: Decimal | float | int | None = (
        None if isinstance(target_value, str) else target_value
    )

    if not comparable:
        return MetricDistributionStats(
            metric_id=metric_id,
            display_name=entry.display_name,
            source_system=entry.source_system,
            unit=entry.unit,
            aggregation_kind=entry.aggregation_kind,
            eligible_count=eligible_count,
            observed_count=observed_count,
            missing_or_unmatched_count=missing_count,
            ambiguous_withheld_count=ambiguous_withheld_count,
            min_value=None,
            q25_value=None,
            median_value=None,
            q75_value=None,
            max_value=None,
            cohort_aggregate_value=None,
            target_value=target_num,
            target_percentile_rank=None,
            difference_from_median=(
                compute_metric_delta(
                    metric_id=metric_id,
                    baseline_value=None,
                    target_value=target_num,
                    comparable=False,
                    non_comparable_reason=non_comparable_reason,
                )
                if target_num is not None or non_comparable_reason is not None
                else None
            ),
            insufficient_evidence=True,
            insufficient_evidence_reason=non_comparable_reason,
        )

    if observed_count == 0:
        reason = non_comparable_reason or (
            f"No cohort observations recorded for '{entry.display_name}' "
            f"({eligible_count} eligible product(s))."
        )
        return MetricDistributionStats(
            metric_id=metric_id,
            display_name=entry.display_name,
            source_system=entry.source_system,
            unit=entry.unit,
            aggregation_kind=entry.aggregation_kind,
            eligible_count=eligible_count,
            observed_count=0,
            missing_or_unmatched_count=missing_count,
            ambiguous_withheld_count=ambiguous_withheld_count,
            min_value=None,
            q25_value=None,
            median_value=None,
            q75_value=None,
            max_value=None,
            cohort_aggregate_value=cohort_aggregate_value,
            target_value=target_num,
            target_percentile_rank=None,
            difference_from_median=None,
            insufficient_evidence=True,
            insufficient_evidence_reason=reason,
        )

    sorted_floats = sorted(float(v) for v in observed_values)
    min_v = _format_dist_value(sorted_floats[0], entry.unit, metric_id)
    q25_v = _format_dist_value(_linear_quantile(sorted_floats, 0.25), entry.unit, metric_id)
    med_v = _format_dist_value(_linear_quantile(sorted_floats, 0.50), entry.unit, metric_id)
    q75_v = _format_dist_value(_linear_quantile(sorted_floats, 0.75), entry.unit, metric_id)
    max_v = _format_dist_value(sorted_floats[-1], entry.unit, metric_id)

    pct_rank: float | None = None
    if target_num is not None:
        pct_rank = _midrank_percentile(sorted_floats, float(target_num))

    diff_delta = compute_metric_delta(
        metric_id=metric_id,
        baseline_value=med_v,
        target_value=target_num,
        comparable=target_num is not None,
        non_comparable_reason=(
            None
            if target_num is not None
            else (non_comparable_reason or f"Target value unavailable for '{entry.display_name}'.")
        ),
    )

    insufficient = observed_count < MIN_BENCHMARK_OBSERVED_SIZE or target_num is None
    reasons: list[str] = []
    if observed_count < MIN_BENCHMARK_OBSERVED_SIZE:
        reasons.append(
            f"Small observed cohort (n={observed_count} < {MIN_BENCHMARK_OBSERVED_SIZE} "
            "observed products); percentiles and spread have limited stability."
        )
    if target_num is None:
        reasons.append(
            non_comparable_reason
            or f"Target product has no observation for '{entry.display_name}'."
        )

    return MetricDistributionStats(
        metric_id=metric_id,
        display_name=entry.display_name,
        source_system=entry.source_system,
        unit=entry.unit,
        aggregation_kind=entry.aggregation_kind,
        eligible_count=eligible_count,
        observed_count=observed_count,
        missing_or_unmatched_count=missing_count,
        ambiguous_withheld_count=ambiguous_withheld_count,
        min_value=min_v,
        q25_value=q25_v,
        median_value=med_v,
        q75_value=q75_v,
        max_value=max_v,
        cohort_aggregate_value=cohort_aggregate_value,
        target_value=target_num,
        target_percentile_rank=pct_rank,
        difference_from_median=diff_delta,
        insufficient_evidence=insufficient,
        insufficient_evidence_reason=" ".join(reasons) if reasons else None,
    )


def compute_period_metric_deltas(
    *,
    metric_ids: tuple[str, ...],
    previous_metrics: Mapping[str, Decimal | float | int | str | None],
    current_metrics: Mapping[str, Decimal | float | int | str | None],
    currency_compatible: bool,
    ads_currency_compatible: bool = True,
) -> tuple[ComparisonDelta, ...]:
    """Compute equal-length period-over-period deltas respecting grain and currency rules."""
    deltas: list[ComparisonDelta] = []
    for metric_id in metric_ids:
        entry = METRIC_REGISTRY_BY_ID[metric_id]
        b_val = previous_metrics.get(metric_id)
        t_val = current_metrics.get(metric_id)
        if entry.aggregation_kind == "point_in_time":
            deltas.append(
                compute_metric_delta(
                    metric_id=metric_id,
                    baseline_value=b_val,
                    target_value=t_val,
                    comparable=False,
                    non_comparable_reason=(
                        "WooCommerce catalog is a single point-in-time snapshot; historical "
                        "per-period commercial values are unavailable."
                    ),
                )
            )
            continue
        if metric_id == "ga4_item_revenue" and not currency_compatible:
            deltas.append(
                compute_metric_delta(
                    metric_id=metric_id,
                    baseline_value=b_val,
                    target_value=t_val,
                    comparable=False,
                    non_comparable_reason="Incompatible GA4/catalog currency.",
                )
            )
            continue
        if (
            metric_id in {"ads_cost", "ads_conversion_value", "ads_cpc", "ads_roas"}
            and not ads_currency_compatible
        ):
            deltas.append(
                compute_metric_delta(
                    metric_id=metric_id,
                    baseline_value=b_val,
                    target_value=t_val,
                    comparable=False,
                    non_comparable_reason="Incompatible Google Ads/catalog currency.",
                )
            )
            continue
        deltas.append(
            compute_metric_delta(
                metric_id=metric_id,
                baseline_value=b_val,
                target_value=t_val,
            )
        )
    return tuple(deltas)


def compute_reference_metric_deltas(
    *,
    metric_ids: tuple[str, ...],
    baseline_metrics: Mapping[str, Decimal | float | int | str | None],
    baseline_currency: str,
    target_metrics: Mapping[str, Decimal | float | int | str | None],
    target_currency: str,
    ga4_currency_compatible: bool,
    ads_currency_compatible: bool = True,
) -> tuple[ComparisonDelta, ...]:
    """Compute product-vs-baseline reference deltas respecting currency compatibility."""
    deltas: list[ComparisonDelta] = []
    same_woo_currency = baseline_currency.upper() == target_currency.upper()
    for metric_id in metric_ids:
        b_val = baseline_metrics.get(metric_id)
        t_val = target_metrics.get(metric_id)
        if metric_id == "woo_price" and not same_woo_currency:
            deltas.append(
                compute_metric_delta(
                    metric_id=metric_id,
                    baseline_value=b_val,
                    target_value=t_val,
                    comparable=False,
                    non_comparable_reason=(
                        f"Incompatible product currencies ({baseline_currency} vs "
                        f"{target_currency})."
                    ),
                )
            )
            continue
        if metric_id == "ga4_item_revenue" and not ga4_currency_compatible:
            deltas.append(
                compute_metric_delta(
                    metric_id=metric_id,
                    baseline_value=b_val,
                    target_value=t_val,
                    comparable=False,
                    non_comparable_reason="Incompatible GA4/catalog currency.",
                )
            )
            continue
        if (
            metric_id in {"ads_cost", "ads_conversion_value", "ads_cpc", "ads_roas"}
            and not ads_currency_compatible
        ):
            deltas.append(
                compute_metric_delta(
                    metric_id=metric_id,
                    baseline_value=b_val,
                    target_value=t_val,
                    comparable=False,
                    non_comparable_reason="Incompatible Google Ads/catalog currency.",
                )
            )
            continue
        deltas.append(
            compute_metric_delta(
                metric_id=metric_id,
                baseline_value=b_val,
                target_value=t_val,
            )
        )
    return tuple(deltas)
