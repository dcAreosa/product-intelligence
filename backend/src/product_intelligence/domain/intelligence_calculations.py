"""Pure domain analytical calculations extracted from unified query repositories.

Contains zero SQL, ORM, or HTTP framework dependencies so numerical rollups,
quality metadata assembly, availability/null-withholding semantics, and cohort
distributions are independently unit-testable.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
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
    MIN_BENCHMARK_OBSERVED_SIZE,
    STANDARD_GRAIN_LIMITATIONS,
    MetricDistributionStats,
    compute_metric_distribution,
)
from product_intelligence.domain.gsc import compute_ctr, compute_weighted_position
from product_intelligence.domain.intelligence import (
    CohortAggregateSummary,
    ComparisonPeriodSliceMetrics,
    ProductAdsDailyPoint,
    ProductGa4DailyPoint,
    ProductGscDailyPoint,
    SourceAvailabilityStatus,
)
from product_intelligence.domain.quality import (
    AdsQualityStats,
    AnalyticalQualityMetadata,
    Ga4QualityStats,
    GscQualityStats,
    IdentityCoverageDimension,
    ImportCompletenessDimension,
    SourceFreshnessDimension,
    SourceFreshnessInput,
)


@dataclass(slots=True)
class GscSpAgg:
    """Mutable per-source-product accumulator for GSC page facts."""

    clicks: int = 0
    impressions: int = 0
    pos_sum: Decimal = Decimal("0")


@dataclass(slots=True)
class Ga4SpAgg:
    """Mutable per-source-product accumulator for GA4 item facts."""

    viewed: int = 0
    atc: int = 0
    purchased: int = 0
    revenue: Decimal = Decimal("0.00")


@dataclass(slots=True)
class AdsSpAgg:
    """Mutable per-source-product accumulator for Google Ads Shopping facts."""

    impressions: int = 0
    clicks: int = 0
    cost_micros: int = 0
    conversions: Decimal = Decimal("0.000000")
    conversion_value: Decimal = Decimal("0.000000")


@dataclass(slots=True)
class TargetGscSliceInput:
    """Target-scoped GSC totals and optional daily breakdown for comparison slicing."""

    clicks: int = 0
    impressions: int = 0
    pos_sum: Decimal = Decimal("0")
    observed_urls: int = 0
    ambiguous_urls: int = 0
    daily: dict[date, list[Decimal | int]] | None = None

    def ensure_daily(self) -> dict[date, list[Decimal | int]]:
        if self.daily is None:
            self.daily = {}
        return self.daily


@dataclass(slots=True)
class TargetGa4SliceInput:
    """Target-scoped GA4 totals and optional daily breakdown for comparison slicing."""

    viewed: int = 0
    atc: int = 0
    purchased: int = 0
    revenue: Decimal = Decimal("0.00")
    matched_rows: int = 0
    ambiguous_skus: set[str] | None = None
    daily: dict[date, list[Decimal | int]] | None = None

    def ensure_daily(self) -> dict[date, list[Decimal | int]]:
        if self.daily is None:
            self.daily = {}
        return self.daily


@dataclass(slots=True)
class TargetAdsSliceInput:
    """Target-scoped Ads totals and optional daily breakdown for comparison slicing."""

    impressions: int = 0
    clicks: int = 0
    cost_micros: int = 0
    conversions: Decimal = Decimal("0.000000")
    conversion_value: Decimal = Decimal("0.000000")
    matched_rows: int = 0
    ambiguous_skus: set[str] | None = None
    daily: dict[date, list[Decimal | int]] | None = None

    def ensure_daily(self) -> dict[date, list[Decimal | int]]:
        if self.daily is None:
            self.daily = {}
        return self.daily


@dataclass(frozen=True, slots=True)
class TargetCommercialInput:
    """Point-in-time catalog attributes required for metric slicing and withholding checks."""

    price_amount: Decimal | None
    stock_status: str
    stock_quantity: int | None
    currency: str


@dataclass(frozen=True, slots=True)
class CohortPeerInput:
    """Deduplicated canonical peer catalog attributes and member IDs for cohort aggregation."""

    canonical_product_id: int
    currency: str
    stock_status: str
    price_amount: Decimal | None
    stock_quantity: int | None
    source_product_ids: frozenset[int]


@dataclass(frozen=True, slots=True)
class CohortAnalysisOutput:
    """Pure computed cohort aggregates, distributions, and insufficient-evidence disclosures."""

    cohort_aggregates: CohortAggregateSummary
    distributions: tuple[MetricDistributionStats, ...]
    insufficient_evidence_reasons: tuple[str, ...]


def classify_ga4_purchase_instrumentation(
    *,
    source_kind: str,
    lifetime_views: int,
    lifetime_purchases: int,
) -> tuple[bool, bool | None]:
    """Determine lifetime purchase instrumentation for a GA4 property.

    Returns ``(has_purchase_instrumentation, purchase_tracking_observed)``.
    Zero purchases in a narrow window do not prove missing instrumentation on an active
    property; lifetime imported history across the property determines whether purchase
    tracking is observed (or synthetic).
    """
    if source_kind == "synthetic":
        return True, True
    if lifetime_purchases > 0:
        return True, True
    if lifetime_views > 0:
        return False, False
    return False, None


def summarize_wpml_language_coverage(
    *,
    has_permalink_flags: Sequence[bool],
    member_languages: Sequence[str | None],
    aliases: Sequence[tuple[str, str]],
) -> tuple[int, tuple[str, ...], tuple[str, ...]]:
    """Summarize localized URL count, genuine translation languages, and fallback-only languages."""
    genuine_langs: set[str] = set()
    fallback_langs: set[str] = set()
    url_count = sum(1 for has_url in has_permalink_flags if has_url)
    for lang in member_languages:
        if lang:
            genuine_langs.add(lang)
    for lang, alias_type in aliases:
        url_count += 1
        if alias_type == "wpml_display_fallback":
            fallback_langs.add(lang)
        else:
            genuine_langs.add(lang)
    fallback_only = sorted(fallback_langs - genuine_langs)
    return url_count, tuple(sorted(genuine_langs)), tuple(fallback_only)


def build_analytical_quality_metadata(
    *,
    freshness_meta: SourceFreshnessInput,
    gsc_avail: SourceAvailabilityStatus,
    ga4_avail: SourceAvailabilityStatus,
    gsc_qstats: GscQualityStats,
    ga4_qstats: Ga4QualityStats,
    date_to: date,
    fallback_only_lang_count: int = 0,
    ads_avail: SourceAvailabilityStatus | None = None,
    ads_qstats: AdsQualityStats | None = None,
) -> AnalyticalQualityMetadata:
    """Assemble multi-dimensional freshness, completeness, and identity-coverage quality."""
    ads_latest = ads_avail.latest_data_date if ads_avail is not None else None
    ref_end_date = max(
        d
        for d in (date_to, gsc_avail.latest_data_date, ga4_avail.latest_data_date, ads_latest)
        if d is not None
    )
    catalog_ref_dt = (
        freshness_meta.catalog_latest_source_modified_at or freshness_meta.catalog_last_import_at
    )
    is_historical = bool(catalog_ref_dt is not None and catalog_ref_dt.date() < ref_end_date)
    if freshness_meta.catalog_latest_source_modified_at is not None:
        freshness_note = (
            f"Catalog data modified through "
            f"{freshness_meta.catalog_latest_source_modified_at.date().isoformat()}; "
            + (
                "historical commercial context relative to selected analytics window."
                if is_historical
                else "aligned with selected analytics window."
            )
        )
    elif freshness_meta.catalog_last_import_at is not None:
        freshness_note = (
            f"Catalog synced {freshness_meta.catalog_last_import_at.date().isoformat()}."
        )
    else:
        freshness_note = "Catalog freshness unavailable."

    ga4_currency = ga4_qstats.currency_code
    currency_compatible = (
        ga4_currency is None or ga4_currency.upper() == freshness_meta.catalog_currency.upper()
    )
    ads_currency = ads_qstats.currency_code if ads_qstats is not None else None
    ads_currency_compatible = (
        ads_currency is None or ads_currency.upper() == freshness_meta.catalog_currency.upper()
    )

    ambiguous_notes: list[str] = []
    if gsc_qstats.ambiguous_url_count > 0:
        ambiguous_notes.append(
            f"{gsc_qstats.ambiguous_url_count} GSC URL(s) map ambiguously across multiple products."
        )
    if ga4_qstats.ambiguous_item_count > 0:
        ambiguous_notes.append(
            f"{ga4_qstats.ambiguous_item_count} GA4 item ID(s) collide on duplicate catalog SKUs."
        )
    if ga4_qstats.product_ambiguous_skus:
        skus = ", ".join(ga4_qstats.product_ambiguous_skus)
        ambiguous_notes.append(
            f"GA4 observations for SKU ({skus}) are withheld due to duplicate-SKU ambiguity."
        )
    if ads_qstats is not None and ads_qstats.ambiguous_item_count > 0:
        ambiguous_notes.append(
            f"{ads_qstats.ambiguous_item_count} Google Ads item ID(s) collide on duplicate "
            "catalog SKUs."
        )
    if ads_qstats is not None and ads_qstats.product_ambiguous_skus:
        skus = ", ".join(ads_qstats.product_ambiguous_skus)
        ambiguous_notes.append(
            f"Google Ads observations for SKU ({skus}) are withheld due to duplicate-SKU ambiguity."
        )
    ambiguous_present = bool(ambiguous_notes)

    insufficient: list[str] = []
    warnings: list[str] = []

    if is_historical:
        warnings.append(freshness_note)
    if not currency_compatible:
        msg = (
            f"Currency mismatch between catalog ({freshness_meta.catalog_currency}) and "
            f"GA4 ({ga4_currency})."
        )
        insufficient.append(msg)
        warnings.append(msg)
    if not ads_currency_compatible:
        msg = (
            f"Currency mismatch between catalog ({freshness_meta.catalog_currency}) and "
            f"Google Ads ({ads_currency})."
        )
        insufficient.append(msg)
        warnings.append(msg)
    if ga4_avail.lifecycle_status == "legacy":
        warnings.append(
            f"Legacy GA4 property ({ga4_avail.external_property_id or ga4_avail.property_code}) "
            "selected."
        )
    if ga4_avail.source_kind == "synthetic":
        warnings.append("Selected GA4 property uses synthetic demonstration data.")
    if ga4_qstats.purchase_tracking_observed is False:
        msg = "Selected GA4 property recorded zero item purchases in this window."
        insufficient.append(msg)
        warnings.append(msg)
    if ga4_avail.state in {"not_configured", "never_imported", "import_failed_or_incomplete"}:
        insufficient.append(f"GA4 unavailable ({ga4_avail.state}): {ga4_avail.note}")
    elif ga4_avail.state == "no_observations_in_window":
        insufficient.append("No GA4 observations recorded for this scope in the selected window.")
    if gsc_avail.state in {"not_configured", "never_imported", "import_failed_or_incomplete"}:
        insufficient.append(f"GSC unavailable ({gsc_avail.state}): {gsc_avail.note}")
    elif gsc_avail.state == "no_observations_in_window":
        insufficient.append("No GSC observations recorded for this scope in the selected window.")
    if ads_avail is not None and ads_avail.state != "not_configured":
        if ads_avail.state in {"never_imported", "import_failed_or_incomplete"}:
            insufficient.append(f"Google Ads unavailable ({ads_avail.state}): {ads_avail.note}")
        elif ads_avail.state == "no_observations_in_window":
            insufficient.append(
                "No Google Ads Shopping observations recorded for this scope "
                "in the selected window."
            )
    if ga4_qstats.product_ambiguous_skus:
        skus = ", ".join(ga4_qstats.product_ambiguous_skus)
        insufficient.append(
            f"GA4 observations for SKU ({skus}) are withheld due to duplicate-SKU ambiguity."
        )
    if ads_qstats is not None and ads_qstats.product_ambiguous_skus:
        skus = ", ".join(ads_qstats.product_ambiguous_skus)
        insufficient.append(
            f"Google Ads observations for SKU ({skus}) are withheld due to duplicate-SKU ambiguity."
        )
    if fallback_only_lang_count > 0:
        warnings.append(
            f"{fallback_only_lang_count} language(s) in GSC match via WPML display-as-translated "
            "fallback only."
        )
    if (
        ga4_qstats.data_loss_from_other_row
        or ga4_qstats.subject_to_thresholding
        or ga4_qstats.has_sampling
    ):
        warnings.append("GA4 source response reported cardinality/thresholding/sampling flags.")

    return AnalyticalQualityMetadata(
        freshness=SourceFreshnessDimension(
            catalog_last_import_at=freshness_meta.catalog_last_import_at,
            catalog_latest_source_modified_at=freshness_meta.catalog_latest_source_modified_at,
            catalog_last_run_mode=freshness_meta.catalog_last_run_mode,
            localization_snapshot_id=freshness_meta.localization_snapshot_id,
            localization_snapshot_mode=freshness_meta.localization_snapshot_mode,
            localization_last_sync_at=freshness_meta.localization_last_sync_at,
            gsc_last_import_at=gsc_avail.last_import_at,
            gsc_latest_data_date=gsc_avail.latest_data_date,
            ga4_last_import_at=ga4_avail.last_import_at,
            ga4_latest_data_date=ga4_avail.latest_data_date,
            is_historical_commercial_context=is_historical,
            freshness_note=freshness_note,
            ads_last_import_at=ads_avail.last_import_at if ads_avail is not None else None,
            ads_latest_data_date=ads_avail.latest_data_date if ads_avail is not None else None,
        ),
        completeness=ImportCompletenessDimension(
            catalog_complete_scan=freshness_meta.catalog_complete_scan,
            localization_primary_validated=freshness_meta.localization_primary_validated,
            gsc_pagination_complete=gsc_qstats.pagination_complete,
            gsc_data_state=gsc_qstats.data_state,
            ga4_data_loss_from_other_row=ga4_qstats.data_loss_from_other_row,
            ga4_subject_to_thresholding=ga4_qstats.subject_to_thresholding,
            ga4_has_sampling=ga4_qstats.has_sampling,
            ga4_truncation_reasons=ga4_qstats.truncation_reasons,
            ads_import_status=ads_qstats.import_status if ads_qstats is not None else None,
            ads_campaign_vs_product_cost_note=(
                ads_qstats.campaign_vs_product_cost_note if ads_qstats is not None else None
            ),
        ),
        identity_coverage=IdentityCoverageDimension(
            gsc_matched_click_share=gsc_qstats.matched_click_share,
            gsc_matched_impression_share=gsc_qstats.matched_impression_share,
            gsc_ambiguous_url_count=gsc_qstats.ambiguous_url_count,
            gsc_unmatched_product_url_count=gsc_qstats.unmatched_product_url_count,
            gsc_fallback_only_language_count=fallback_only_lang_count,
            ga4_view_coverage=ga4_qstats.view_coverage,
            ga4_cart_coverage=ga4_qstats.cart_coverage,
            ga4_purchase_coverage=ga4_qstats.purchase_coverage,
            ga4_revenue_coverage=ga4_qstats.revenue_coverage,
            ga4_ambiguous_item_count=ga4_qstats.ambiguous_item_count,
            ga4_unmatched_item_count=ga4_qstats.unmatched_item_count,
            ads_matched_click_share=ads_qstats.matched_click_share if ads_qstats else None,
            ads_matched_cost_share=ads_qstats.matched_cost_share if ads_qstats else None,
            ads_matched_conv_value_share=(
                ads_qstats.matched_conv_value_share if ads_qstats else None
            ),
            ads_distinct_item_count=ads_qstats.distinct_item_count if ads_qstats else 0,
            ads_matched_item_count=ads_qstats.matched_item_count if ads_qstats else 0,
            ads_ambiguous_item_count=ads_qstats.ambiguous_item_count if ads_qstats else 0,
            ads_unmatched_item_count=ads_qstats.unmatched_item_count if ads_qstats else 0,
            ads_blank_row_count=ads_qstats.blank_row_count if ads_qstats else 0,
        ),
        ambiguous_identities_present=ambiguous_present,
        ambiguous_identity_notes=tuple(ambiguous_notes),
        ga4_purchase_tracking_observed=ga4_qstats.purchase_tracking_observed,
        ga4_property_id=ga4_avail.external_property_id,
        ga4_lifecycle_status=ga4_avail.lifecycle_status,
        currency_compatible=currency_compatible,
        catalog_currency=freshness_meta.catalog_currency,
        ga4_currency=ga4_currency,
        grain_limitations=STANDARD_GRAIN_LIMITATIONS,
        insufficient_evidence_reasons=tuple(insufficient),
        warnings=tuple(warnings),
        ads_account_code=ads_qstats.account_code if ads_qstats else None,
        ads_customer_id=ads_qstats.customer_id if ads_qstats else None,
        ads_currency=ads_currency,
        ads_currency_compatible=ads_currency_compatible,
        ads_time_zone=ads_qstats.time_zone if ads_qstats else None,
    )


def assemble_target_period_slice(
    *,
    commercial: TargetCommercialInput,
    date_from: date,
    date_to: date,
    metric_ids: tuple[str, ...],
    t_gsc: TargetGscSliceInput,
    t_ga4: TargetGa4SliceInput,
    t_ads: TargetAdsSliceInput,
    gsc_prop_status: SourceAvailabilityStatus,
    ga4_prop_status: SourceAvailabilityStatus,
    ads_prop_status: SourceAvailabilityStatus,
    ga4_currency_code: str | None,
    ads_currency_code: str | None,
    property_has_purchase_inst: bool,
    currency_compatible: bool,
    ads_currency_compatible: bool,
) -> ComparisonPeriodSliceMetrics:
    """Derive one target product's period slice metrics and per-source availability states."""
    t_reasons: list[str] = []

    if gsc_prop_status.state != "matched_available":
        prod_gsc_avail = gsc_prop_status
        gsc_clicks: int | None = None
        gsc_impr: int | None = None
        gsc_ctr: float | None = None
        gsc_pos: float | None = None
        gsc_trend: tuple[ProductGscDailyPoint, ...] = ()
        t_reasons.append(f"GSC unavailable for {date_from}..{date_to}: {gsc_prop_status.note}")
    elif t_gsc.observed_urls == 0:
        prod_gsc_avail = SourceAvailabilityStatus(
            state="no_observations_in_window",
            source_kind=gsc_prop_status.source_kind,
            property_code=gsc_prop_status.property_code,
            last_import_at=gsc_prop_status.last_import_at,
            last_import_status=gsc_prop_status.last_import_status,
            latest_data_date=gsc_prop_status.latest_data_date,
            note=(
                f"No GSC observations recorded for this product in {date_from}..{date_to}. "
                "Missing rows do not prove zero underlying search activity."
            ),
            external_property_id=gsc_prop_status.external_property_id,
        )
        gsc_clicks = None
        gsc_impr = None
        gsc_ctr = None
        gsc_pos = None
        gsc_trend = ()
        t_reasons.append(f"No GSC rows observed in {date_from}..{date_to}; missing is not zero.")
    else:
        prod_gsc_avail = gsc_prop_status
        gsc_clicks = t_gsc.clicks
        gsc_impr = t_gsc.impressions
        gsc_ctr = compute_ctr(t_gsc.clicks, t_gsc.impressions)
        gsc_pos = compute_weighted_position(t_gsc.pos_sum, t_gsc.impressions)
        gsc_trend = tuple(
            ProductGscDailyPoint(
                report_date=d_key,
                clicks=int(vals[0]),
                impressions=int(vals[1]),
                ctr=compute_ctr(int(vals[0]), int(vals[1])),
                avg_position=compute_weighted_position(Decimal(str(vals[2])), int(vals[1])),
            )
            for d_key, vals in sorted((t_gsc.daily or {}).items())
        )

    ambig_withheld = False
    ambig_note: str | None = None
    t_ambig_skus = t_ga4.ambiguous_skus or set()
    if t_ambig_skus:
        ambig_withheld = True
        sku_txt = ", ".join(sorted(t_ambig_skus))
        ambig_note = (
            f"GA4 observations exist for SKU ({sku_txt}), but attribution is withheld "
            "because multiple catalog products share that SKU."
        )
        t_reasons.append(ambig_note)
        prod_ga4_avail = SourceAvailabilityStatus(
            state="observations_unmatched",
            source_kind=ga4_prop_status.source_kind,
            property_code=ga4_prop_status.property_code,
            last_import_at=ga4_prop_status.last_import_at,
            last_import_status=ga4_prop_status.last_import_status,
            latest_data_date=ga4_prop_status.latest_data_date,
            note=ambig_note,
            external_property_id=ga4_prop_status.external_property_id,
            lifecycle_status=ga4_prop_status.lifecycle_status,
            is_preferred=ga4_prop_status.is_preferred,
        )
        ga4_viewed: int | None = None
        ga4_atc: int | None = None
        ga4_purchased: int | None = None
        ga4_revenue: Decimal | None = None
        ga4_trend: tuple[ProductGa4DailyPoint, ...] = ()
    elif ga4_prop_status.state != "matched_available":
        prod_ga4_avail = ga4_prop_status
        ga4_viewed = None
        ga4_atc = None
        ga4_purchased = None
        ga4_revenue = None
        ga4_trend = ()
        t_reasons.append(f"GA4 unavailable for {date_from}..{date_to}: {ga4_prop_status.note}")
    elif t_ga4.matched_rows == 0:
        prod_ga4_avail = SourceAvailabilityStatus(
            state="no_observations_in_window",
            source_kind=ga4_prop_status.source_kind,
            property_code=ga4_prop_status.property_code,
            last_import_at=ga4_prop_status.last_import_at,
            last_import_status=ga4_prop_status.last_import_status,
            latest_data_date=ga4_prop_status.latest_data_date,
            note="No GA4 observations recorded for this product in the selected window.",
            external_property_id=ga4_prop_status.external_property_id,
            lifecycle_status=ga4_prop_status.lifecycle_status,
            is_preferred=ga4_prop_status.is_preferred,
        )
        ga4_viewed = None
        ga4_atc = None
        ga4_purchased = None
        ga4_revenue = None
        ga4_trend = ()
        t_reasons.append(f"No GA4 item rows recorded in {date_from}..{date_to}.")
    else:
        prod_ga4_avail = ga4_prop_status
        ga4_viewed = t_ga4.viewed
        ga4_atc = t_ga4.atc
        if not property_has_purchase_inst:
            ga4_purchased = None
            ga4_revenue = None
            t_reasons.append(
                f"Selected GA4 property '{ga4_prop_status.property_code}' has zero "
                "recorded item purchases; purchase/revenue metrics are withheld."
            )
        elif not currency_compatible:
            ga4_purchased = t_ga4.purchased
            ga4_revenue = None
            t_reasons.append(
                f"Currency mismatch ({commercial.currency} vs {ga4_currency_code}); "
                "GA4 revenue withheld."
            )
        else:
            ga4_purchased = t_ga4.purchased
            ga4_revenue = t_ga4.revenue
        ga4_trend = tuple(
            ProductGa4DailyPoint(
                report_date=d_key,
                items_viewed=int(vals[0]),
                items_added_to_cart=int(vals[1]),
                items_purchased=(int(vals[2]) if property_has_purchase_inst else None),
                item_revenue=(
                    Decimal(str(vals[3]))
                    if (property_has_purchase_inst and currency_compatible)
                    else None
                ),
            )
            for d_key, vals in sorted((t_ga4.daily or {}).items())
        )

    if t_gsc.ambiguous_urls > 0:
        msg = (
            f"{t_gsc.ambiguous_urls} localized GSC URL row(s) excluded due to "
            "multi-product collision."
        )
        t_reasons.append(msg)
        ambig_withheld = True
        ambig_note = f"{ambig_note} {msg}".strip() if ambig_note else msg

    ads_ambig_withheld = False
    ads_ambig_note: str | None = None
    t_ads_ambig_skus = t_ads.ambiguous_skus or set()
    has_ads_metrics_requested = any(m.startswith("ads_") for m in metric_ids)
    if t_ads_ambig_skus:
        ads_ambig_withheld = True
        sku_txt = ", ".join(sorted(t_ads_ambig_skus))
        ads_ambig_note = (
            f"Google Ads Shopping observations exist for SKU ({sku_txt}), but "
            "attribution is withheld because multiple catalog products share that SKU."
        )
        t_reasons.append(ads_ambig_note)
        prod_ads_avail = SourceAvailabilityStatus(
            state="observations_unmatched",
            source_kind=ads_prop_status.source_kind,
            property_code=ads_prop_status.property_code,
            last_import_at=ads_prop_status.last_import_at,
            last_import_status=ads_prop_status.last_import_status,
            latest_data_date=ads_prop_status.latest_data_date,
            note=ads_ambig_note,
            external_property_id=ads_prop_status.external_property_id,
            lifecycle_status=ads_prop_status.lifecycle_status,
            is_preferred=ads_prop_status.is_preferred,
        )
        ads_impr: int | None = None
        ads_clicks: int | None = None
        ads_cost: Decimal | None = None
        ads_conv: Decimal | None = None
        ads_conv_val: Decimal | None = None
        ads_ctr: float | None = None
        ads_cpc: float | None = None
        ads_roas: float | None = None
        ads_trend: tuple[ProductAdsDailyPoint, ...] = ()
    elif ads_prop_status.state != "matched_available":
        prod_ads_avail = ads_prop_status
        ads_impr = None
        ads_clicks = None
        ads_cost = None
        ads_conv = None
        ads_conv_val = None
        ads_ctr = None
        ads_cpc = None
        ads_roas = None
        ads_trend = ()
        if ads_prop_status.state != "not_configured" or has_ads_metrics_requested:
            t_reasons.append(
                f"Google Ads unavailable for {date_from}..{date_to}: {ads_prop_status.note}"
            )
    elif t_ads.matched_rows == 0:
        prod_ads_avail = SourceAvailabilityStatus(
            state="no_observations_in_window",
            source_kind=ads_prop_status.source_kind,
            property_code=ads_prop_status.property_code,
            last_import_at=ads_prop_status.last_import_at,
            last_import_status=ads_prop_status.last_import_status,
            latest_data_date=ads_prop_status.latest_data_date,
            note=(
                "No Google Ads Shopping observations recorded for this product "
                "in the selected window."
            ),
            external_property_id=ads_prop_status.external_property_id,
            lifecycle_status=ads_prop_status.lifecycle_status,
            is_preferred=ads_prop_status.is_preferred,
        )
        ads_impr = None
        ads_clicks = None
        ads_cost = None
        ads_conv = None
        ads_conv_val = None
        ads_ctr = None
        ads_cpc = None
        ads_roas = None
        ads_trend = ()
        if has_ads_metrics_requested:
            t_reasons.append(
                f"No Google Ads Shopping observations recorded in {date_from}..{date_to}; "
                "missing is not zero."
            )
    else:
        prod_ads_avail = ads_prop_status
        ads_impr = t_ads.impressions
        ads_clicks = t_ads.clicks
        ads_conv = t_ads.conversions
        ads_ctr = compute_ads_ctr(t_ads.clicks, t_ads.impressions)
        if not ads_currency_compatible:
            ads_cost = None
            ads_conv_val = None
            ads_cpc = None
            ads_roas = None
            t_reasons.append(
                f"Currency mismatch ({commercial.currency} vs {ads_currency_code}); "
                "Google Ads currency metrics withheld."
            )
        else:
            ads_cost = micros_to_currency_decimal(t_ads.cost_micros)
            ads_conv_val = t_ads.conversion_value
            ads_cpc = compute_cpc_decimal(t_ads.cost_micros, t_ads.clicks)
            ads_roas = compute_roas(t_ads.conversion_value, t_ads.cost_micros)
        ads_trend = tuple(
            ProductAdsDailyPoint(
                report_date=d_key,
                impressions=int(vals[0]),
                clicks=int(vals[1]),
                cost=(
                    micros_to_currency_decimal(int(vals[2])) if ads_currency_compatible else None
                ),
                conversions=Decimal(str(vals[3])),
                conversion_value=(Decimal(str(vals[4])) if ads_currency_compatible else None),
            )
            for d_key, vals in sorted((t_ads.daily or {}).items())
        )

    metrics_map: dict[str, Decimal | float | int | str | None] = {
        "woo_price": commercial.price_amount,
        "woo_stock_status": commercial.stock_status,
        "woo_stock_quantity": commercial.stock_quantity,
        "gsc_clicks": gsc_clicks,
        "gsc_impressions": gsc_impr,
        "gsc_ctr": gsc_ctr,
        "gsc_avg_position": gsc_pos,
        "ga4_items_viewed": ga4_viewed,
        "ga4_items_added_to_cart": ga4_atc,
        "ga4_items_purchased": ga4_purchased,
        "ga4_item_revenue": ga4_revenue,
        "ads_impressions": ads_impr,
        "ads_clicks": ads_clicks,
        "ads_cost": ads_cost,
        "ads_conversions": ads_conv,
        "ads_conversion_value": ads_conv_val,
        "ads_ctr": ads_ctr,
        "ads_cpc": ads_cpc,
        "ads_roas": ads_roas,
    }
    filtered_metrics = {m_id: metrics_map[m_id] for m_id in metric_ids}
    return ComparisonPeriodSliceMetrics(
        date_from=date_from,
        date_to=date_to,
        metrics=filtered_metrics,
        gsc_availability=prod_gsc_avail,
        ga4_availability=prod_ga4_avail,
        gsc_daily_trend=gsc_trend,
        ga4_daily_trend=ga4_trend,
        ambiguous_sku_withheld=ambig_withheld,
        ambiguous_note=ambig_note,
        insufficient_evidence_reasons=tuple(t_reasons),
        ads_availability=prod_ads_avail,
        ads_daily_trend=ads_trend,
        ads_ambiguous_sku_withheld=ads_ambig_withheld,
        ads_ambiguous_note=ads_ambig_note,
    )


def compute_cohort_analysis(
    *,
    peers: Sequence[CohortPeerInput],
    target_currency: str,
    target_slice: ComparisonPeriodSliceMetrics,
    metric_ids: tuple[str, ...],
    gsc_avail: SourceAvailabilityStatus,
    ga4_avail: SourceAvailabilityStatus,
    ads_avail: SourceAvailabilityStatus,
    gsc_by_sp: dict[int, GscSpAgg],
    gsc_ambig_sp: set[int],
    ga4_by_sp: dict[int, Ga4SpAgg],
    ga4_ambig_sp: set[int],
    ads_by_sp: dict[int, AdsSpAgg],
    ads_ambig_sp: set[int],
    has_purchase_inst: bool,
    ga4_currency: str | None,
    slice_ga4_currency_ok: bool,
    ads_currency: str | None,
    slice_ads_currency_ok: bool,
    base_insufficient_reasons: tuple[str, ...],
) -> CohortAnalysisOutput:
    """Aggregate deduplicated peer metrics and compute percentile distributions for a cohort."""
    stock_status_counts: dict[str, int] = defaultdict(int)
    woo_prices: list[Decimal | float | int] = []
    woo_stock_qtys: list[Decimal | float | int] = []
    cohort_currencies: set[str] = {target_currency.upper()}

    gsc_clicks_vals: list[Decimal | float | int] = []
    gsc_impr_vals: list[Decimal | float | int] = []
    gsc_ctr_vals: list[Decimal | float | int] = []
    gsc_pos_vals: list[Decimal | float | int] = []
    gsc_ambig_withheld_products = 0
    gsc_agg_clicks = 0
    gsc_agg_impr = 0
    gsc_agg_pos_sum = Decimal("0")
    gsc_observed_products = 0

    ga4_view_vals: list[Decimal | float | int] = []
    ga4_atc_vals: list[Decimal | float | int] = []
    ga4_purch_vals: list[Decimal | float | int] = []
    ga4_rev_vals: list[Decimal | float | int] = []
    ga4_ambig_withheld_products = 0
    ga4_agg_viewed = 0
    ga4_agg_atc = 0
    ga4_agg_purchased = 0
    ga4_agg_revenue = Decimal("0.00")
    ga4_observed_products = 0

    ads_impr_vals: list[Decimal | float | int] = []
    ads_clicks_vals: list[Decimal | float | int] = []
    ads_cost_vals: list[Decimal | float | int] = []
    ads_conv_vals: list[Decimal | float | int] = []
    ads_conv_val_vals: list[Decimal | float | int] = []
    ads_ctr_vals: list[Decimal | float | int] = []
    ads_cpc_vals: list[Decimal | float | int] = []
    ads_roas_vals: list[Decimal | float | int] = []
    ads_ambig_withheld_products = 0
    ads_agg_impr = 0
    ads_agg_clicks = 0
    ads_agg_cost_micros = 0
    ads_agg_conv = Decimal("0.000000")
    ads_agg_conv_val = Decimal("0.000000")
    ads_observed_products = 0

    for peer in peers:
        cohort_currencies.add(peer.currency.upper())
        stock_status_counts[peer.stock_status] += 1
        if peer.price_amount is not None:
            woo_prices.append(Decimal(str(peer.price_amount)))
        if peer.stock_quantity is not None:
            woo_stock_qtys.append(int(peer.stock_quantity))

        peer_sp_ids = peer.source_product_ids

        if gsc_avail.state == "matched_available":
            if peer_sp_ids & gsc_ambig_sp:
                gsc_ambig_withheld_products += 1
            else:
                matched_gsc = [gsc_by_sp[sp] for sp in peer_sp_ids if sp in gsc_by_sp]
                if matched_gsc:
                    c_clicks = sum(g.clicks for g in matched_gsc)
                    c_impr = sum(g.impressions for g in matched_gsc)
                    c_psum = sum((g.pos_sum for g in matched_gsc), Decimal("0"))
                    gsc_observed_products += 1
                    gsc_agg_clicks += c_clicks
                    gsc_agg_impr += c_impr
                    gsc_agg_pos_sum += c_psum
                    gsc_clicks_vals.append(c_clicks)
                    gsc_impr_vals.append(c_impr)
                    ctr_val = compute_ctr(c_clicks, c_impr)
                    if ctr_val is not None:
                        gsc_ctr_vals.append(ctr_val)
                    pos_val = compute_weighted_position(c_psum, c_impr)
                    if pos_val is not None:
                        gsc_pos_vals.append(pos_val)

        if ga4_avail.state == "matched_available":
            if peer_sp_ids & ga4_ambig_sp:
                ga4_ambig_withheld_products += 1
            else:
                matched_ga4 = [ga4_by_sp[sp] for sp in peer_sp_ids if sp in ga4_by_sp]
                if matched_ga4:
                    v_sum = sum(g.viewed for g in matched_ga4)
                    a_sum = sum(g.atc for g in matched_ga4)
                    p_sum = sum(g.purchased for g in matched_ga4)
                    r_sum = sum((g.revenue for g in matched_ga4), Decimal("0.00"))
                    ga4_observed_products += 1
                    ga4_agg_viewed += v_sum
                    ga4_agg_atc += a_sum
                    ga4_agg_purchased += p_sum
                    ga4_agg_revenue += r_sum
                    ga4_view_vals.append(v_sum)
                    ga4_atc_vals.append(a_sum)
                    if has_purchase_inst:
                        ga4_purch_vals.append(p_sum)
                        ga4_rev_vals.append(r_sum)

        if ads_avail.state == "matched_available":
            if peer_sp_ids & ads_ambig_sp:
                ads_ambig_withheld_products += 1
            else:
                matched_ads = [ads_by_sp[sp] for sp in peer_sp_ids if sp in ads_by_sp]
                if matched_ads:
                    ad_impr_sum = sum(a.impressions for a in matched_ads)
                    ad_click_sum = sum(a.clicks for a in matched_ads)
                    ad_cost_micros_sum = sum(a.cost_micros for a in matched_ads)
                    ad_conv_sum = sum((a.conversions for a in matched_ads), Decimal("0.000000"))
                    ad_cval_sum = sum(
                        (a.conversion_value for a in matched_ads), Decimal("0.000000")
                    )
                    ads_observed_products += 1
                    ads_agg_impr += ad_impr_sum
                    ads_agg_clicks += ad_click_sum
                    ads_agg_cost_micros += ad_cost_micros_sum
                    ads_agg_conv += ad_conv_sum
                    ads_agg_conv_val += ad_cval_sum
                    ads_impr_vals.append(ad_impr_sum)
                    ads_clicks_vals.append(ad_click_sum)
                    ads_cost_vals.append(micros_to_currency_decimal(ad_cost_micros_sum))
                    ads_conv_vals.append(ad_conv_sum)
                    ads_conv_val_vals.append(ad_cval_sum)
                    ad_ctr_val = compute_ads_ctr(ad_click_sum, ad_impr_sum)
                    if ad_ctr_val is not None:
                        ads_ctr_vals.append(ad_ctr_val)
                    ad_cpc_val = compute_cpc_decimal(ad_cost_micros_sum, ad_click_sum)
                    if ad_cpc_val is not None:
                        ads_cpc_vals.append(ad_cpc_val)
                    ad_roas_val = compute_roas(ad_cval_sum, ad_cost_micros_sum)
                    if ad_roas_val is not None:
                        ads_roas_vals.append(ad_roas_val)

    eligible_cohort_size = len(peers)
    uniform_woo_currency = len(cohort_currencies) == 1
    ga4_currency_ok = (
        uniform_woo_currency
        and slice_ga4_currency_ok
        and (ga4_currency is None or ga4_currency.upper() == target_currency.upper())
    )
    ads_currency_ok = (
        uniform_woo_currency
        and slice_ads_currency_ok
        and (ads_currency is None or ads_currency.upper() == target_currency.upper())
    )

    agg_gsc_clicks: int | None = gsc_agg_clicks if gsc_observed_products > 0 else None
    agg_gsc_impr: int | None = gsc_agg_impr if gsc_observed_products > 0 else None
    agg_gsc_ctr: float | None = (
        compute_ctr(gsc_agg_clicks, gsc_agg_impr) if gsc_observed_products > 0 else None
    )
    agg_gsc_pos: float | None = (
        compute_weighted_position(gsc_agg_pos_sum, gsc_agg_impr)
        if gsc_observed_products > 0
        else None
    )

    agg_ga4_viewed: int | None = ga4_agg_viewed if ga4_observed_products > 0 else None
    agg_ga4_atc: int | None = ga4_agg_atc if ga4_observed_products > 0 else None
    agg_ga4_purchased: int | None = (
        ga4_agg_purchased if (ga4_observed_products > 0 and has_purchase_inst) else None
    )
    agg_ga4_revenue: Decimal | None = (
        ga4_agg_revenue
        if (ga4_observed_products > 0 and has_purchase_inst and ga4_currency_ok)
        else None
    )

    agg_ads_impr: int | None = ads_agg_impr if ads_observed_products > 0 else None
    agg_ads_clicks: int | None = ads_agg_clicks if ads_observed_products > 0 else None
    agg_ads_cost: Decimal | None = (
        micros_to_currency_decimal(ads_agg_cost_micros)
        if (ads_observed_products > 0 and ads_currency_ok)
        else None
    )
    agg_ads_conv: Decimal | None = ads_agg_conv if ads_observed_products > 0 else None
    agg_ads_conv_val: Decimal | None = (
        ads_agg_conv_val if (ads_observed_products > 0 and ads_currency_ok) else None
    )
    agg_ads_ctr: float | None = (
        compute_ads_ctr(ads_agg_clicks, ads_agg_impr) if ads_observed_products > 0 else None
    )
    agg_ads_cpc: float | None = (
        compute_cpc_decimal(ads_agg_cost_micros, ads_agg_clicks)
        if (ads_observed_products > 0 and ads_currency_ok)
        else None
    )
    agg_ads_roas: float | None = (
        compute_roas(ads_agg_conv_val, ads_agg_cost_micros)
        if (ads_observed_products > 0 and ads_currency_ok)
        else None
    )

    cohort_aggregates = CohortAggregateSummary(
        gsc_clicks=agg_gsc_clicks,
        gsc_impressions=agg_gsc_impr,
        gsc_ctr=agg_gsc_ctr,
        gsc_avg_position=agg_gsc_pos,
        gsc_observed_products=gsc_observed_products,
        ga4_items_viewed=agg_ga4_viewed,
        ga4_items_added_to_cart=agg_ga4_atc,
        ga4_items_purchased=agg_ga4_purchased,
        ga4_item_revenue=agg_ga4_revenue,
        ga4_currency_code=ga4_currency,
        ga4_observed_products=ga4_observed_products,
        ga4_ambiguous_withheld_products=ga4_ambig_withheld_products,
        stock_status_counts=dict(sorted(stock_status_counts.items())),
        ads_impressions=agg_ads_impr,
        ads_clicks=agg_ads_clicks,
        ads_cost=agg_ads_cost,
        ads_conversions=agg_ads_conv,
        ads_conversion_value=agg_ads_conv_val,
        ads_ctr=agg_ads_ctr,
        ads_cpc=agg_ads_cpc,
        ads_roas=agg_ads_roas,
        ads_currency_code=ads_currency,
        ads_observed_products=ads_observed_products,
        ads_ambiguous_withheld_products=ads_ambig_withheld_products,
    )

    gsc_unavail_reason = gsc_avail.note if gsc_avail.state != "matched_available" else None
    ga4_unavail_reason = ga4_avail.note if ga4_avail.state != "matched_available" else None
    ads_unavail_reason = ads_avail.note if ads_avail.state != "matched_available" else None
    ads_currency_reason = ads_unavail_reason or (
        None if ads_currency_ok else "Incompatible Google Ads/catalog currency."
    )
    ga4_purch_reason = ga4_unavail_reason or (
        None
        if has_purchase_inst
        else (
            f"GA4 property '{ga4_avail.property_code}' has zero recorded "
            "purchases; purchase benchmarks withheld."
        )
    )
    ga4_rev_reason = ga4_unavail_reason or (
        "Incompatible GA4/catalog currency."
        if not ga4_currency_ok
        else (
            None
            if has_purchase_inst
            else (
                f"GA4 property '{ga4_avail.property_code}' has zero recorded "
                "purchases; revenue benchmarks withheld."
            )
        )
    )

    metric_inputs: dict[
        str,
        tuple[list[Decimal | float | int], int, Decimal | float | int | None, bool, str | None],
    ] = {
        "woo_price": (
            woo_prices,
            0,
            None,
            uniform_woo_currency,
            None if uniform_woo_currency else "Cohort spans mixed catalog currencies.",
        ),
        "woo_stock_quantity": (woo_stock_qtys, 0, None, True, None),
        "gsc_clicks": (
            gsc_clicks_vals,
            gsc_ambig_withheld_products,
            agg_gsc_clicks,
            gsc_avail.state == "matched_available",
            gsc_unavail_reason,
        ),
        "gsc_impressions": (
            gsc_impr_vals,
            gsc_ambig_withheld_products,
            agg_gsc_impr,
            gsc_avail.state == "matched_available",
            gsc_unavail_reason,
        ),
        "gsc_ctr": (
            gsc_ctr_vals,
            gsc_ambig_withheld_products,
            agg_gsc_ctr,
            gsc_avail.state == "matched_available",
            gsc_unavail_reason,
        ),
        "gsc_avg_position": (
            gsc_pos_vals,
            gsc_ambig_withheld_products,
            agg_gsc_pos,
            gsc_avail.state == "matched_available",
            gsc_unavail_reason,
        ),
        "ga4_items_viewed": (
            ga4_view_vals,
            ga4_ambig_withheld_products,
            agg_ga4_viewed,
            ga4_avail.state == "matched_available",
            ga4_unavail_reason,
        ),
        "ga4_items_added_to_cart": (
            ga4_atc_vals,
            ga4_ambig_withheld_products,
            agg_ga4_atc,
            ga4_avail.state == "matched_available",
            ga4_unavail_reason,
        ),
        "ga4_items_purchased": (
            ga4_purch_vals,
            ga4_ambig_withheld_products,
            agg_ga4_purchased,
            ga4_avail.state == "matched_available" and has_purchase_inst,
            ga4_purch_reason,
        ),
        "ga4_item_revenue": (
            ga4_rev_vals if ga4_currency_ok else [],
            ga4_ambig_withheld_products,
            agg_ga4_revenue,
            ga4_avail.state == "matched_available" and has_purchase_inst and ga4_currency_ok,
            ga4_rev_reason,
        ),
        "ads_impressions": (
            ads_impr_vals,
            ads_ambig_withheld_products,
            agg_ads_impr,
            ads_avail.state == "matched_available",
            ads_unavail_reason,
        ),
        "ads_clicks": (
            ads_clicks_vals,
            ads_ambig_withheld_products,
            agg_ads_clicks,
            ads_avail.state == "matched_available",
            ads_unavail_reason,
        ),
        "ads_cost": (
            ads_cost_vals if ads_currency_ok else [],
            ads_ambig_withheld_products,
            agg_ads_cost,
            ads_avail.state == "matched_available" and ads_currency_ok,
            ads_currency_reason,
        ),
        "ads_conversions": (
            ads_conv_vals,
            ads_ambig_withheld_products,
            agg_ads_conv,
            ads_avail.state == "matched_available",
            ads_unavail_reason,
        ),
        "ads_conversion_value": (
            ads_conv_val_vals if ads_currency_ok else [],
            ads_ambig_withheld_products,
            agg_ads_conv_val,
            ads_avail.state == "matched_available" and ads_currency_ok,
            ads_currency_reason,
        ),
        "ads_ctr": (
            ads_ctr_vals,
            ads_ambig_withheld_products,
            agg_ads_ctr,
            ads_avail.state == "matched_available",
            ads_unavail_reason,
        ),
        "ads_cpc": (
            ads_cpc_vals if ads_currency_ok else [],
            ads_ambig_withheld_products,
            agg_ads_cpc,
            ads_avail.state == "matched_available" and ads_currency_ok,
            ads_currency_reason,
        ),
        "ads_roas": (
            ads_roas_vals if ads_currency_ok else [],
            ads_ambig_withheld_products,
            agg_ads_roas,
            ads_avail.state == "matched_available" and ads_currency_ok,
            ads_currency_reason,
        ),
    }

    distributions: list[MetricDistributionStats] = []
    for m_id in metric_ids:
        if m_id == "woo_stock_status":
            continue
        vals, amb_cnt, agg_v, is_comp, nc_reason = metric_inputs[m_id]
        distributions.append(
            compute_metric_distribution(
                metric_id=m_id,
                eligible_count=eligible_cohort_size,
                observed_values=vals,
                ambiguous_withheld_count=amb_cnt,
                cohort_aggregate_value=agg_v,
                target_value=target_slice.metrics.get(m_id),
                comparable=is_comp and eligible_cohort_size > 0,
                non_comparable_reason=(
                    "Cohort contains zero eligible peer products."
                    if eligible_cohort_size == 0
                    else nc_reason
                ),
            )
        )

    cohort_reasons: list[str] = list(base_insufficient_reasons)
    if eligible_cohort_size == 0:
        cohort_reasons.append(
            "Eligible cohort contains zero peer products matching the selected criteria."
        )
    elif eligible_cohort_size < MIN_BENCHMARK_OBSERVED_SIZE:
        cohort_reasons.append(
            f"Small eligible cohort size ({eligible_cohort_size} product(s)); "
            "distribution quartiles are sensitive to individual items."
        )
    unconfigured_sources: set[str] = set()
    if gsc_avail.state == "not_configured":
        unconfigured_sources.add("gsc")
    if ga4_avail.state == "not_configured":
        unconfigured_sources.add("ga4")
    if ads_avail.state == "not_configured":
        unconfigured_sources.add("google_ads")

    low_obs_metrics = [
        f"{d.display_name} ({d.observed_count} of {d.eligible_count} eligible)"
        for d in distributions
        if d.source_system not in unconfigured_sources
        and d.observed_count < MIN_BENCHMARK_OBSERVED_SIZE
        and d.eligible_count > 0
        and d.insufficient_evidence
    ]
    if low_obs_metrics:
        cohort_reasons.append(
            "Small or zero observed peer sample (< 3 observed products; missing is not zero): "
            + "; ".join(low_obs_metrics[:4])
            + ("…" if len(low_obs_metrics) > 4 else ".")
        )
    if ga4_ambig_withheld_products > 0:
        cohort_reasons.append(
            f"{ga4_ambig_withheld_products} cohort product(s) excluded from GA4 "
            "distributions due to duplicate-SKU ambiguity."
        )
    if ads_ambig_withheld_products > 0:
        cohort_reasons.append(
            f"{ads_ambig_withheld_products} cohort product(s) excluded from Google Ads "
            "distributions due to duplicate-SKU ambiguity."
        )

    return CohortAnalysisOutput(
        cohort_aggregates=cohort_aggregates,
        distributions=tuple(distributions),
        insufficient_evidence_reasons=tuple(cohort_reasons),
    )
