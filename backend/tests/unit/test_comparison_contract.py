"""Unit tests for the Milestone 5.1 quality & Milestone 5.2 comparison metric registry."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from product_intelligence.domain.comparison import (
    METRIC_REGISTRY,
    METRIC_REGISTRY_BY_ID,
    STANDARD_GRAIN_LIMITATIONS,
    build_window_coverage_report,
    compute_metric_delta,
    compute_metric_distribution,
    compute_previous_period,
)


def test_metric_registry_covers_all_required_source_metrics() -> None:
    expected_ids = {
        "woo_price",
        "woo_stock_status",
        "woo_stock_quantity",
        "gsc_clicks",
        "gsc_impressions",
        "gsc_ctr",
        "gsc_avg_position",
        "ga4_items_viewed",
        "ga4_items_added_to_cart",
        "ga4_items_purchased",
        "ga4_item_revenue",
        "ads_impressions",
        "ads_clicks",
        "ads_cost",
        "ads_conversions",
        "ads_conversion_value",
        "ads_ctr",
        "ads_cpc",
        "ads_roas",
    }
    assert expected_ids == set(METRIC_REGISTRY_BY_ID.keys())
    assert len(METRIC_REGISTRY) == len(expected_ids)

    # Google Ads ratio & additive decimal semantics
    assert METRIC_REGISTRY_BY_ID["ads_cost"].unit == "currency"
    assert METRIC_REGISTRY_BY_ID["ads_cost"].aggregation_kind == "additive"
    assert METRIC_REGISTRY_BY_ID["ads_conversions"].unit == "decimal_count"
    ads_ctr = METRIC_REGISTRY_BY_ID["ads_ctr"]
    assert ads_ctr.aggregation_kind == "ratio"
    assert ads_ctr.numerator_metric_id == "ads_clicks"
    assert ads_ctr.denominator_metric_id == "ads_impressions"
    ads_cpc = METRIC_REGISTRY_BY_ID["ads_cpc"]
    assert ads_cpc.aggregation_kind == "ratio"
    assert ads_cpc.numerator_metric_id == "ads_cost"
    assert ads_cpc.denominator_metric_id == "ads_clicks"
    ads_roas = METRIC_REGISTRY_BY_ID["ads_roas"]
    assert ads_roas.aggregation_kind == "ratio"
    assert ads_roas.numerator_metric_id == "ads_conversion_value"
    assert ads_roas.denominator_metric_id == "ads_cost"

    # WooCommerce commercial fields must be point-in-time (never additive)
    for woo_id in ("woo_price", "woo_stock_status", "woo_stock_quantity"):
        assert METRIC_REGISTRY_BY_ID[woo_id].aggregation_kind == "point_in_time"

    # Ratio & weighted average definitions
    ctr = METRIC_REGISTRY_BY_ID["gsc_ctr"]
    assert ctr.aggregation_kind == "ratio"
    assert ctr.numerator_metric_id == "gsc_clicks"
    assert ctr.denominator_metric_id == "gsc_impressions"

    pos = METRIC_REGISTRY_BY_ID["gsc_avg_position"]
    assert pos.aggregation_kind == "weighted_average"
    assert pos.weight_metric_id == "gsc_impressions"

    # Explicit safeguards against invalid cross-source/funnel derivations
    joined_limitations = " ".join(STANDARD_GRAIN_LIMITATIONS).lower()
    assert "conversion rate" in joined_limitations
    assert "causation" in joined_limitations
    assert "settled woocommerce net revenue" in joined_limitations


def test_compute_previous_period_equal_length_contiguous() -> None:
    assert compute_previous_period(date(2026, 11, 2), date(2026, 11, 15)) == (
        date(2026, 10, 19),
        date(2026, 11, 1),
    )
    assert compute_previous_period(date(2026, 11, 15), date(2026, 11, 15)) == (
        date(2026, 11, 14),
        date(2026, 11, 14),
    )
    with pytest.raises(ValueError, match="must be <="):
        compute_previous_period(date(2026, 11, 16), date(2026, 11, 15))


def test_compute_metric_delta_zero_missing_ratio_pp_and_decimal() -> None:
    # Observed 0 baseline preserves absolute change and never invents relative %
    d_zero = compute_metric_delta(metric_id="ga4_items_purchased", baseline_value=0, target_value=3)
    assert d_zero.comparable is True
    assert d_zero.absolute_change == 3
    assert d_zero.relative_change is None
    assert d_zero.percentage_point_change is None

    # Missing value marks delta non-comparable rather than inventing 0
    d_missing = compute_metric_delta(metric_id="gsc_clicks", baseline_value=None, target_value=12)
    assert d_missing.comparable is False
    assert d_missing.absolute_change is None
    assert d_missing.relative_change is None
    assert d_missing.non_comparable_reason is not None

    # Ratio metric (gsc_ctr) includes percentage-point delta
    d_ctr = compute_metric_delta(metric_id="gsc_ctr", baseline_value=0.04, target_value=0.06)
    assert d_ctr.comparable is True
    assert d_ctr.absolute_change == pytest.approx(0.02)
    assert d_ctr.relative_change == pytest.approx(0.5)
    assert d_ctr.percentage_point_change == pytest.approx(2.0)

    # Decimal revenue keeps exact Decimal arithmetic
    d_rev = compute_metric_delta(
        metric_id="ga4_item_revenue",
        baseline_value=Decimal("100.00"),
        target_value=Decimal("125.50"),
    )
    assert d_rev.comparable is True
    assert d_rev.absolute_change == Decimal("25.50")
    assert d_rev.relative_change == pytest.approx(0.255)


def test_window_coverage_report_overlap_and_timezone_notes() -> None:
    cov = build_window_coverage_report(
        requested_from=date(2026, 11, 1),
        requested_to=date(2026, 11, 22),
        gsc_property_code="zoca-gsc",
        gsc_imported_min_date=date(2026, 10, 19),
        gsc_imported_max_date=date(2026, 11, 15),
        ga4_property_code="zoca-ga4",
        ga4_time_zone="Europe/Madrid",
        ga4_imported_min_date=date(2026, 10, 19),
        ga4_imported_max_date=date(2026, 11, 22),
    )
    assert cov.requested_days == 22
    assert cov.gsc.covered_from == date(2026, 11, 1)
    assert cov.gsc.covered_to == date(2026, 11, 15)
    assert cov.gsc.uncovered_days == 7
    assert cov.ga4.covered_days == 22
    assert cov.ga4.uncovered_days == 0
    assert cov.overlap_from == date(2026, 11, 1)
    assert cov.overlap_to == date(2026, 11, 15)
    assert cov.overlap_days == 15
    assert any("Pacific Time" in n for n in cov.timezone_notes)
    assert any("Europe/Madrid" in n for n in cov.timezone_notes)
    assert any("7 uncovered day" in w for w in cov.warnings)


def test_compute_metric_distribution_quantiles_ties_and_small_cohorts() -> None:
    # Even count [10, 20, 30, 40] -> Type 7 Q25=17.5, Med=25.0, Q75=32.5; tie at 20 -> rank 37.5%
    dist = compute_metric_distribution(
        metric_id="woo_price",
        eligible_count=6,
        observed_values=[Decimal("40.00"), Decimal("10.00"), Decimal("20.00"), Decimal("30.00")],
        ambiguous_withheld_count=1,
        cohort_aggregate_value=None,
        target_value=Decimal("20.00"),
    )
    assert dist.eligible_count == 6
    assert dist.observed_count == 4
    assert dist.missing_or_unmatched_count == 2
    assert dist.ambiguous_withheld_count == 1
    assert dist.min_value == Decimal("10.00")
    assert dist.q25_value == Decimal("17.50")
    assert dist.median_value == Decimal("25.00")
    assert dist.q75_value == Decimal("32.50")
    assert dist.max_value == Decimal("40.00")
    assert dist.cohort_aggregate_value is None
    assert dist.target_percentile_rank == pytest.approx(37.5)
    assert dist.difference_from_median is not None
    assert dist.difference_from_median.absolute_change == Decimal("-5.00")
    assert dist.difference_from_median.relative_change == pytest.approx(-0.2)
    assert dist.insufficient_evidence is False

    # Small cohort (n=2 < 3) triggers explicit insufficient_evidence flag
    small_dist = compute_metric_distribution(
        metric_id="gsc_clicks",
        eligible_count=5,
        observed_values=[4, 8],
        ambiguous_withheld_count=0,
        cohort_aggregate_value=12,
        target_value=12,
    )
    assert small_dist.observed_count == 2
    assert small_dist.missing_or_unmatched_count == 3
    assert small_dist.target_percentile_rank == pytest.approx(100.0)
    assert small_dist.insufficient_evidence is True
    assert small_dist.insufficient_evidence_reason is not None
    assert "n=2" in small_dist.insufficient_evidence_reason

    # Zero observations never zero-fills quantiles or percentile rank
    empty_dist = compute_metric_distribution(
        metric_id="gsc_ctr",
        eligible_count=4,
        observed_values=[],
        ambiguous_withheld_count=0,
        cohort_aggregate_value=None,
        target_value=0.05,
    )
    assert empty_dist.observed_count == 0
    assert empty_dist.missing_or_unmatched_count == 4
    assert empty_dist.median_value is None
    assert empty_dist.target_percentile_rank is None
    assert empty_dist.insufficient_evidence is True


def test_google_ads_metric_deltas_coverage_and_micro_precision() -> None:
    # ads_ctr yields percentage-point change; ads_cpc and ads_roas do NOT multiply * 100 as pp
    d_ads_ctr = compute_metric_delta(metric_id="ads_ctr", baseline_value=0.015, target_value=0.025)
    assert d_ads_ctr.percentage_point_change == pytest.approx(1.0)

    d_ads_cpc = compute_metric_delta(metric_id="ads_cpc", baseline_value=0.4, target_value=0.5)
    assert d_ads_cpc.absolute_change == pytest.approx(0.1)
    assert d_ads_cpc.percentage_point_change is None

    d_ads_roas = compute_metric_delta(metric_id="ads_roas", baseline_value=2.0, target_value=3.0)
    assert d_ads_roas.absolute_change == pytest.approx(1.0)
    assert d_ads_roas.relative_change == pytest.approx(0.5)
    assert d_ads_roas.percentage_point_change is None

    # Exact fractional conversions and 6-decimal spend deltas preserved
    d_cost = compute_metric_delta(
        metric_id="ads_cost",
        baseline_value=Decimal("10.123456"),
        target_value=Decimal("15.654321"),
    )
    assert d_cost.absolute_change == Decimal("5.530865")

    d_conv = compute_metric_delta(
        metric_id="ads_conversions",
        baseline_value=Decimal("1.250000"),
        target_value=Decimal("2.500000"),
    )
    assert d_conv.absolute_change == Decimal("1.250000")

    # Ads distribution retains 6-decimal currency precision for sub-cent spend
    ads_dist = compute_metric_distribution(
        metric_id="ads_cost",
        eligible_count=4,
        observed_values=[Decimal("0.010000"), Decimal("0.020000"), Decimal("0.030000")],
        ambiguous_withheld_count=0,
        cohort_aggregate_value=Decimal("0.060000"),
        target_value=Decimal("0.020000"),
    )
    assert ads_dist.median_value == Decimal("0.020000")
    assert ads_dist.q25_value == Decimal("0.015000")

    # WindowCoverageReport discloses GSC lagging while GA4 + Google Ads cover 2026-10-19..2026-11-22
    cov_ads = build_window_coverage_report(
        requested_from=date(2026, 10, 19),
        requested_to=date(2026, 11, 22),
        gsc_property_code="zoca-gsc",
        gsc_imported_min_date=date(2026, 10, 19),
        gsc_imported_max_date=date(2026, 11, 15),
        ga4_property_code="zoca-ga4",
        ga4_time_zone="Europe/Madrid",
        ga4_imported_min_date=date(2026, 10, 19),
        ga4_imported_max_date=date(2026, 11, 22),
        ads_account_code="zoca-ads",
        ads_time_zone="Europe/Madrid",
        ads_imported_min_date=date(2026, 10, 19),
        ads_imported_max_date=date(2026, 11, 22),
    )
    assert cov_ads.ads is not None
    assert cov_ads.ads.covered_days == 35
    assert cov_ads.ads.uncovered_days == 0
    assert cov_ads.gsc.uncovered_days == 7
    assert any("Google Ads" in n and "Europe/Madrid" in n for n in cov_ads.timezone_notes)
