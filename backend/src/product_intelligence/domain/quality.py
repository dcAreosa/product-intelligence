"""Pure reusable analytical quality contracts (explicit dimensions, no universal score)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime


@dataclass(frozen=True, slots=True)
class SourceFreshnessInput:
    """Raw catalog and WPML localization freshness metadata feeding quality assembly."""

    catalog_last_import_at: datetime | None
    catalog_latest_source_modified_at: datetime | None
    catalog_last_run_mode: str | None
    catalog_complete_scan: bool | None
    localization_snapshot_id: str | None
    localization_snapshot_mode: str | None
    localization_last_sync_at: datetime | None
    localization_primary_validated: int | None
    catalog_currency: str = "EUR"


@dataclass(frozen=True, slots=True)
class GscQualityStats:
    """Property-level GSC completeness and attribution coverage statistics."""

    pagination_complete: bool | None = None
    data_state: str | None = None
    matched_click_share: float | None = None
    matched_impression_share: float | None = None
    ambiguous_url_count: int = 0
    unmatched_product_url_count: int = 0


@dataclass(frozen=True, slots=True)
class Ga4QualityStats:
    """Property-level GA4 truncation, instrumentation, currency, and coverage statistics."""

    data_loss_from_other_row: bool = False
    subject_to_thresholding: bool = False
    has_sampling: bool = False
    truncation_reasons: tuple[str, ...] = ()
    view_coverage: float | None = None
    cart_coverage: float | None = None
    purchase_coverage: float | None = None
    revenue_coverage: float | None = None
    ambiguous_item_count: int = 0
    unmatched_item_count: int = 0
    purchase_tracking_observed: bool | None = None
    currency_code: str | None = None
    product_ambiguous_skus: tuple[str, ...] = ()
    has_purchase_inst: bool = False


@dataclass(frozen=True, slots=True)
class AdsQualityStats:
    """Account-level Google Ads SKU coverage and provenance statistics."""

    matched_click_share: float | None = None
    matched_cost_share: float | None = None
    matched_conv_value_share: float | None = None
    distinct_item_count: int = 0
    matched_item_count: int = 0
    ambiguous_item_count: int = 0
    unmatched_item_count: int = 0
    blank_row_count: int = 0
    account_code: str | None = None
    customer_id: str | None = None
    currency_code: str | None = None
    time_zone: str | None = None
    import_status: str | None = None
    campaign_vs_product_cost_note: str | None = None
    product_ambiguous_skus: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SourceFreshnessDimension:
    """Freshness and historical-vs-current context across catalog, WPML, GSC, GA4, and Ads."""

    catalog_last_import_at: datetime | None
    catalog_latest_source_modified_at: datetime | None
    catalog_last_run_mode: str | None
    localization_snapshot_id: str | None
    localization_snapshot_mode: str | None
    localization_last_sync_at: datetime | None
    gsc_last_import_at: datetime | None
    gsc_latest_data_date: date | None
    ga4_last_import_at: datetime | None
    ga4_latest_data_date: date | None
    is_historical_commercial_context: bool
    freshness_note: str
    ads_last_import_at: datetime | None = None
    ads_latest_data_date: date | None = None


@dataclass(frozen=True, slots=True)
class ImportCompletenessDimension:
    """Completeness and truncation flags across imported source snapshots."""

    catalog_complete_scan: bool | None
    localization_primary_validated: int | None
    gsc_pagination_complete: bool | None
    gsc_data_state: str | None
    ga4_data_loss_from_other_row: bool
    ga4_subject_to_thresholding: bool
    ga4_has_sampling: bool
    ga4_truncation_reasons: tuple[str, ...]
    ads_import_status: str | None = None
    ads_campaign_vs_product_cost_note: str | None = None


@dataclass(frozen=True, slots=True)
class IdentityCoverageDimension:
    """Explicit attribution coverage and ambiguity counts for GSC, GA4, and Google Ads."""

    gsc_matched_click_share: float | None
    gsc_matched_impression_share: float | None
    gsc_ambiguous_url_count: int
    gsc_unmatched_product_url_count: int
    gsc_fallback_only_language_count: int
    ga4_view_coverage: float | None
    ga4_cart_coverage: float | None
    ga4_purchase_coverage: float | None
    ga4_revenue_coverage: float | None
    ga4_ambiguous_item_count: int
    ga4_unmatched_item_count: int
    ads_matched_click_share: float | None = None
    ads_matched_cost_share: float | None = None
    ads_matched_conv_value_share: float | None = None
    ads_distinct_item_count: int = 0
    ads_matched_item_count: int = 0
    ads_ambiguous_item_count: int = 0
    ads_unmatched_item_count: int = 0
    ads_blank_row_count: int = 0


@dataclass(frozen=True, slots=True)
class AnalyticalQualityMetadata:
    """Inspectable multi-dimensional data-quality contract for unified intelligence queries."""

    freshness: SourceFreshnessDimension
    completeness: ImportCompletenessDimension
    identity_coverage: IdentityCoverageDimension
    ambiguous_identities_present: bool
    ambiguous_identity_notes: tuple[str, ...]
    ga4_purchase_tracking_observed: bool | None
    ga4_property_id: str | None
    ga4_lifecycle_status: str | None
    currency_compatible: bool
    catalog_currency: str
    ga4_currency: str | None
    grain_limitations: tuple[str, ...]
    insufficient_evidence_reasons: tuple[str, ...]
    warnings: tuple[str, ...]
    ads_account_code: str | None = None
    ads_customer_id: str | None = None
    ads_currency: str | None = None
    ads_currency_compatible: bool = True
    ads_time_zone: str | None = None
