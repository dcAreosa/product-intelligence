"""Unit tests for pure analytical domain calculations extracted in Phase 6.2B."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from product_intelligence.domain.comparison import (
    compute_period_metric_deltas,
    compute_reference_metric_deltas,
)
from product_intelligence.domain.intelligence import (
    SourceAvailabilityStatus,
)
from product_intelligence.domain.intelligence_calculations import (
    AdsSpAgg,
    CohortPeerInput,
    Ga4SpAgg,
    GscSpAgg,
    TargetAdsSliceInput,
    TargetCommercialInput,
    TargetGa4SliceInput,
    TargetGscSliceInput,
    assemble_target_period_slice,
    build_analytical_quality_metadata,
    classify_ga4_purchase_instrumentation,
    compute_cohort_analysis,
    summarize_wpml_language_coverage,
)
from product_intelligence.domain.quality import (
    AdsQualityStats,
    Ga4QualityStats,
    GscQualityStats,
    SourceFreshnessInput,
)


def _avail(
    state: str = "matched_available",
    code: str | None = "prop",
    *,
    latest: date | None = date(2026, 11, 20),
    lifecycle: str | None = "active",
    preferred: bool | None = True,
) -> SourceAvailabilityStatus:
    return SourceAvailabilityStatus(
        state=state,  # type: ignore[arg-type]
        source_kind="ga4_data_api",
        property_code=code,
        last_import_at=datetime(2026, 11, 21, 10, 0, tzinfo=UTC),
        last_import_status="succeeded" if state == "matched_available" else None,
        latest_data_date=latest,
        note="ok" if state == "matched_available" else "unavailable",
        lifecycle_status=lifecycle,
        is_preferred=preferred,
    )


def test_classify_ga4_purchase_instrumentation_and_wpml_summary() -> None:
    assert classify_ga4_purchase_instrumentation(
        source_kind="synthetic", lifetime_views=0, lifetime_purchases=0
    ) == (True, True)
    assert classify_ga4_purchase_instrumentation(
        source_kind="ga4_data_api", lifetime_views=100, lifetime_purchases=4
    ) == (True, True)
    assert classify_ga4_purchase_instrumentation(
        source_kind="ga4_data_api", lifetime_views=100, lifetime_purchases=0
    ) == (False, False)
    assert classify_ga4_purchase_instrumentation(
        source_kind="ga4_data_api", lifetime_views=0, lifetime_purchases=0
    ) == (False, None)

    url_count, genuine, fallback_only = summarize_wpml_language_coverage(
        has_permalink_flags=[True, True],
        member_languages=["es", "en"],
        aliases=[("en", "wpml_display_fallback"), ("fr", "wpml_display_fallback")],
    )
    assert url_count == 4
    assert genuine == ("en", "es")
    assert fallback_only == ("fr",)


def test_assemble_target_period_slice_preserves_null_zero_ambiguity_and_currency() -> None:
    commercial = TargetCommercialInput(
        price_amount=Decimal("233.00"),
        stock_status="instock",
        stock_quantity=5,
        currency="EUR",
    )
    metric_ids = (
        "gsc_clicks",
        "ga4_items_viewed",
        "ga4_items_purchased",
        "ga4_item_revenue",
        "ads_impressions",
        "ads_clicks",
        "ads_cost",
        "ads_conversions",
        "ads_conversion_value",
        "ads_roas",
    )

    # 1. Valid observed zero GA4 purchases (instrumented) + USD Ads currency mismatch
    slice_ok_zero = assemble_target_period_slice(
        commercial=commercial,
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 10),
        metric_ids=metric_ids,
        t_gsc=TargetGscSliceInput(
            clicks=10, impressions=200, pos_sum=Decimal("1000"), observed_urls=1
        ),
        t_ga4=TargetGa4SliceInput(
            viewed=50,
            atc=2,
            purchased=0,
            revenue=Decimal("0.00"),
            matched_rows=1,
            daily={date(2026, 11, 2): [50, 2, 0, Decimal("0.00")]},
        ),
        t_ads=TargetAdsSliceInput(
            impressions=100,
            clicks=5,
            cost_micros=2_000_000,
            conversions=Decimal("1.000000"),
            conversion_value=Decimal("20.000000"),
            matched_rows=1,
            daily={
                date(2026, 11, 2): [100, 5, 2_000_000, Decimal("1.000000"), Decimal("20.000000")]
            },
        ),
        gsc_prop_status=_avail(code="zoca-gsc"),
        ga4_prop_status=_avail(code="zoca-ga4"),
        ads_prop_status=_avail(code="zoca-ads-usd"),
        ga4_currency_code="EUR",
        ads_currency_code="USD",
        property_has_purchase_inst=True,
        currency_compatible=True,
        ads_currency_compatible=False,
    )
    assert slice_ok_zero.metrics["ga4_items_purchased"] == 0
    assert slice_ok_zero.metrics["ga4_item_revenue"] == Decimal("0.00")
    assert slice_ok_zero.ga4_daily_trend[0].items_purchased == 0
    assert slice_ok_zero.metrics["ads_impressions"] == 100
    assert slice_ok_zero.metrics["ads_clicks"] == 5
    assert slice_ok_zero.metrics["ads_cost"] is None
    assert slice_ok_zero.metrics["ads_roas"] is None
    assert slice_ok_zero.ads_daily_trend[0].clicks == 5
    assert slice_ok_zero.ads_daily_trend[0].cost is None
    assert slice_ok_zero.ads_daily_trend[0].conversion_value is None

    # 2. Ambiguous SKU + uninstrumented GA4 withholding
    slice_ambig = assemble_target_period_slice(
        commercial=commercial,
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 10),
        metric_ids=metric_ids,
        t_gsc=TargetGscSliceInput(),
        t_ga4=TargetGa4SliceInput(ambiguous_skus={"SSD480SATA25"}),
        t_ads=TargetAdsSliceInput(ambiguous_skus={"SSD480SATA25"}),
        gsc_prop_status=_avail(code="zoca-gsc"),
        ga4_prop_status=_avail(code="zoca-es", lifecycle="legacy", preferred=False),
        ads_prop_status=_avail(code="zoca-ads"),
        ga4_currency_code="EUR",
        ads_currency_code="EUR",
        property_has_purchase_inst=False,
        currency_compatible=True,
        ads_currency_compatible=True,
    )
    assert slice_ambig.ga4_availability.state == "observations_unmatched"
    assert slice_ambig.ambiguous_sku_withheld is True
    assert slice_ambig.ads_availability is not None
    assert slice_ambig.ads_availability.state == "observations_unmatched"
    assert slice_ambig.ads_ambiguous_sku_withheld is True
    assert slice_ambig.metrics["ga4_items_viewed"] is None
    assert slice_ambig.metrics["ads_cost"] is None


def test_quality_deltas_and_cohort_analysis() -> None:
    q = build_analytical_quality_metadata(
        freshness_meta=SourceFreshnessInput(
            catalog_last_import_at=datetime(2026, 10, 22, 12, 0, tzinfo=UTC),
            catalog_latest_source_modified_at=datetime(2026, 10, 22, 8, 0, tzinfo=UTC),
            catalog_last_run_mode="complete",
            catalog_complete_scan=True,
            localization_snapshot_id="wpml-1",
            localization_snapshot_mode="complete",
            localization_last_sync_at=datetime(2026, 10, 22, 9, 0, tzinfo=UTC),
            localization_primary_validated=1,
            catalog_currency="EUR",
        ),
        gsc_avail=_avail(code="zoca-gsc"),
        ga4_avail=_avail(code="zoca-ga4"),
        gsc_qstats=GscQualityStats(pagination_complete=True, data_state="final"),
        ga4_qstats=Ga4QualityStats(currency_code="USD", purchase_tracking_observed=True),
        date_to=date(2026, 11, 20),
        ads_avail=_avail(code="zoca-ads"),
        ads_qstats=AdsQualityStats(account_code="zoca-ads", currency_code="USD"),
    )
    assert q.freshness.is_historical_commercial_context is True
    assert q.currency_compatible is False
    assert q.ads_currency_compatible is False
    assert len(q.insufficient_evidence_reasons) >= 2

    period_deltas = compute_period_metric_deltas(
        metric_ids=("woo_price", "ga4_item_revenue", "ads_clicks"),
        previous_metrics={"woo_price": Decimal("200"), "ga4_item_revenue": None, "ads_clicks": 10},
        current_metrics={"woo_price": Decimal("233"), "ga4_item_revenue": None, "ads_clicks": 15},
        currency_compatible=False,
    )
    assert period_deltas[0].comparable is False
    assert period_deltas[1].comparable is False
    assert period_deltas[2].absolute_change == Decimal("5")

    ref_deltas = compute_reference_metric_deltas(
        metric_ids=("woo_price", "ads_cost"),
        baseline_metrics={"woo_price": Decimal("233"), "ads_cost": Decimal("100")},
        baseline_currency="EUR",
        target_metrics={"woo_price": Decimal("250"), "ads_cost": None},
        target_currency="USD",
        ga4_currency_compatible=True,
        ads_currency_compatible=False,
    )
    assert ref_deltas[0].comparable is False
    assert ref_deltas[1].comparable is False

    target_slice = assemble_target_period_slice(
        commercial=TargetCommercialInput(Decimal("233"), "instock", 5, "EUR"),
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 10),
        metric_ids=("woo_price", "gsc_clicks", "ga4_items_viewed", "ads_cost"),
        t_gsc=TargetGscSliceInput(
            clicks=10, impressions=100, pos_sum=Decimal("500"), observed_urls=1
        ),
        t_ga4=TargetGa4SliceInput(viewed=50, matched_rows=1),
        t_ads=TargetAdsSliceInput(
            impressions=100, clicks=10, cost_micros=10_000_000, matched_rows=1
        ),
        gsc_prop_status=_avail(code="zoca-gsc"),
        ga4_prop_status=_avail(code="zoca-ga4"),
        ads_prop_status=_avail(code="zoca-ads"),
        ga4_currency_code="EUR",
        ads_currency_code="EUR",
        property_has_purchase_inst=True,
        currency_compatible=True,
        ads_currency_compatible=True,
    )
    peers = [
        CohortPeerInput(10, "EUR", "instock", Decimal("100"), 2, frozenset({101})),
        CohortPeerInput(11, "EUR", "instock", Decimal("200"), 4, frozenset({102})),
        CohortPeerInput(12, "EUR", "outofstock", Decimal("300"), 0, frozenset({103})),
    ]
    coh = compute_cohort_analysis(
        peers=peers,
        target_currency="EUR",
        target_slice=target_slice,
        metric_ids=("woo_price", "gsc_clicks", "ga4_items_viewed", "ads_cost"),
        gsc_avail=_avail(code="zoca-gsc"),
        ga4_avail=_avail(code="zoca-ga4"),
        ads_avail=_avail(code="zoca-ads"),
        gsc_by_sp={101: GscSpAgg(clicks=5, impressions=50, pos_sum=Decimal("200"))},
        gsc_ambig_sp=set(),
        ga4_by_sp={
            101: Ga4SpAgg(viewed=20),
            102: Ga4SpAgg(viewed=40),
            103: Ga4SpAgg(viewed=60),
        },
        ga4_ambig_sp=set(),
        ads_by_sp={101: AdsSpAgg(impressions=50, clicks=5, cost_micros=5_000_000)},
        ads_ambig_sp={102},
        has_purchase_inst=True,
        ga4_currency="EUR",
        slice_ga4_currency_ok=True,
        ads_currency="EUR",
        slice_ads_currency_ok=True,
        base_insufficient_reasons=(),
    )
    assert coh.cohort_aggregates.ga4_observed_products == 3
    assert coh.cohort_aggregates.ads_ambiguous_withheld_products == 1
    assert coh.cohort_aggregates.ads_cost == Decimal("5.000000")
    by_metric = {d.metric_id: d for d in coh.distributions}
    assert by_metric["woo_price"].median_value == Decimal("200.00")
    assert by_metric["ga4_items_viewed"].observed_count == 3
    assert by_metric["ads_cost"].ambiguous_withheld_count == 1
    assert any("duplicate-SKU ambiguity" in r for r in coh.insufficient_evidence_reasons)


def test_cohort_analysis_excludes_unconfigured_sources_from_low_sample_warnings() -> None:
    target_slice = assemble_target_period_slice(
        commercial=TargetCommercialInput(Decimal("233"), "instock", 5, "EUR"),
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 10),
        metric_ids=("woo_price", "gsc_clicks", "ga4_items_viewed", "ads_cost", "ads_clicks"),
        t_gsc=TargetGscSliceInput(
            clicks=10, impressions=100, pos_sum=Decimal("500"), observed_urls=1
        ),
        t_ga4=TargetGa4SliceInput(viewed=50, matched_rows=1),
        t_ads=TargetAdsSliceInput(),
        gsc_prop_status=_avail(code="zoca-gsc"),
        ga4_prop_status=_avail(code="zoca-ga4"),
        ads_prop_status=_avail(state="not_configured", code=None),
        ga4_currency_code="EUR",
        ads_currency_code=None,
        property_has_purchase_inst=True,
        currency_compatible=True,
        ads_currency_compatible=False,
    )
    peers = [
        CohortPeerInput(10, "EUR", "instock", Decimal("100"), 2, frozenset({101})),
        CohortPeerInput(11, "EUR", "instock", Decimal("200"), 4, frozenset({102})),
        CohortPeerInput(12, "EUR", "outofstock", Decimal("300"), 0, frozenset({103})),
    ]

    # Case 1: Ads is not_configured, GSC has 1/3 observed (< 3), GA4 has 3/3 observed.
    # Low-sample warning must cite GSC (configured) and must NOT cite unconfigured Ads.
    coh_partial = compute_cohort_analysis(
        peers=peers,
        target_currency="EUR",
        target_slice=target_slice,
        metric_ids=("woo_price", "gsc_clicks", "ga4_items_viewed", "ads_cost", "ads_clicks"),
        gsc_avail=_avail(code="zoca-gsc"),
        ga4_avail=_avail(code="zoca-ga4"),
        ads_avail=_avail(state="not_configured", code=None),
        gsc_by_sp={101: GscSpAgg(clicks=5, impressions=50, pos_sum=Decimal("200"))},
        gsc_ambig_sp=set(),
        ga4_by_sp={
            101: Ga4SpAgg(viewed=20),
            102: Ga4SpAgg(viewed=40),
            103: Ga4SpAgg(viewed=60),
        },
        ga4_ambig_sp=set(),
        ads_by_sp={},
        ads_ambig_sp=set(),
        has_purchase_inst=True,
        ga4_currency="EUR",
        slice_ga4_currency_ok=True,
        ads_currency=None,
        slice_ads_currency_ok=False,
        base_insufficient_reasons=(),
    )
    low_sample_msgs = [
        r for r in coh_partial.insufficient_evidence_reasons if "Small or zero observed" in r
    ]
    assert len(low_sample_msgs) == 1
    assert "Organic Clicks (1 of 3 eligible)" in low_sample_msgs[0]
    assert "Ads" not in low_sample_msgs[0]

    # Case 2: All configured sources have >= 3 observed peers; unconfigured Ads must not
    # trigger any "Small or zero observed peer sample" warning.
    coh_full = compute_cohort_analysis(
        peers=peers,
        target_currency="EUR",
        target_slice=target_slice,
        metric_ids=("woo_price", "gsc_clicks", "ga4_items_viewed", "ads_cost", "ads_clicks"),
        gsc_avail=_avail(code="zoca-gsc"),
        ga4_avail=_avail(code="zoca-ga4"),
        ads_avail=_avail(state="not_configured", code=None),
        gsc_by_sp={
            101: GscSpAgg(clicks=5, impressions=50, pos_sum=Decimal("200")),
            102: GscSpAgg(clicks=8, impressions=80, pos_sum=Decimal("320")),
            103: GscSpAgg(clicks=12, impressions=120, pos_sum=Decimal("480")),
        },
        gsc_ambig_sp=set(),
        ga4_by_sp={
            101: Ga4SpAgg(viewed=20),
            102: Ga4SpAgg(viewed=40),
            103: Ga4SpAgg(viewed=60),
        },
        ga4_ambig_sp=set(),
        ads_by_sp={},
        ads_ambig_sp=set(),
        has_purchase_inst=True,
        ga4_currency="EUR",
        slice_ga4_currency_ok=True,
        ads_currency=None,
        slice_ads_currency_ok=False,
        base_insufficient_reasons=(),
    )
    assert not any("Small or zero observed" in r for r in coh_full.insufficient_evidence_reasons)
