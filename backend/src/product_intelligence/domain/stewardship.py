from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal, Protocol, cast

from product_intelligence.domain.analytics import (
    Ga4ItemClassificationKind,
    Ga4ParentResolutionStatus,
)

IntraStoreIdentifierKind = Literal["sku", "dcatalogo_id"]
IntraStoreIdentifierFilter = Literal["all", "sku", "dcatalogo_id"]
DuplicateStructuralPattern = Literal[
    "suspected_localization_anomaly",
    "duplicate_same_language_listing",
    "unclassified_duplicate",
]
ChannelDiagnosticAvailability = Literal["configured", "not_configured", "unauthorized"]


class StewardshipNotFoundError(LookupError):
    """Raised when a requested source system or channel property does not exist."""


class StewardshipValidationError(ValueError):
    """Raised when stewardship diagnostic query parameters fail validation."""


def normalize_intra_store_identifier(raw: str | None) -> str | None:
    """Normalize a SKU or external catalogue identifier for intra-store collision grouping."""
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    return cleaned.upper()


def extract_translation_map_languages(raw_translations: object) -> tuple[str, ...]:
    """Extract sorted language codes from an imported WPML translations mapping if present."""
    if not isinstance(raw_translations, Mapping):
        return ()
    mapping = cast(Mapping[object, object], raw_translations)
    langs: list[str] = []
    for key, val in mapping.items():
        if isinstance(key, str) and key.strip() and val is not None and str(val).strip():
            langs.append(key.strip().lower())
    return tuple(sorted(set(langs)))


@dataclass(frozen=True, slots=True)
class LocalizedAliasEvidence:
    """Active localized URL alias attached to a source product."""

    language_code: str
    normalized_path: str
    alias_type: str


@dataclass(frozen=True, slots=True)
class IntraStoreDuplicateMember:
    """Member-level catalogue identity evidence inside a duplicate identifier group."""

    source_product_id: int
    canonical_product_id: int
    external_id: str
    sku: str | None
    dcatalogo_id: str | None
    title: str
    primary_thumbnail_url: str | None
    status: str
    stock_status: str
    stock_quantity: int | None
    is_active: bool
    language_code: str | None
    permalink: str | None
    active_alias_count: int
    localized_aliases: tuple[LocalizedAliasEvidence, ...]
    translation_map_languages: tuple[str, ...]
    translation_map_size: int
    reconciliation_decision_count: int


@dataclass(frozen=True, slots=True)
class GroupAttributionImpact:
    """Windowed GA4 and Ads ambiguous-attribution impact linked to a duplicate SKU group."""

    ga4_ambiguous_fact_rows: int = 0
    ga4_items_viewed: int = 0
    ga4_items_added_to_cart: int = 0
    ga4_items_purchased: int = 0
    ga4_withheld_revenue: Decimal = Decimal("0.00")
    ads_ambiguous_fact_rows: int = 0
    ads_distinct_offers: int = 0
    ads_impressions: int = 0
    ads_clicks: int = 0
    ads_withheld_cost: Decimal = Decimal("0.00")
    ads_conversions: Decimal = Decimal("0.000000")
    ads_conversions_value: Decimal = Decimal("0.000000")


@dataclass(frozen=True, slots=True)
class IntraStoreDuplicateGroup:
    """Source-scoped duplicate SKU or external catalogue identifier group with evidence."""

    source_code: str
    identifier_kind: IntraStoreIdentifierKind
    normalized_value: str
    observed_values: tuple[str, ...]
    member_count: int
    in_stock_member_count: int
    structural_pattern: DuplicateStructuralPattern
    pattern_explanation: str
    co_occurring_identifier_kinds: tuple[IntraStoreIdentifierKind, ...]
    members: tuple[IntraStoreDuplicateMember, ...]
    attribution_impact: GroupAttributionImpact


@dataclass(frozen=True, slots=True)
class IntraStoreIdentityDiagnostics:
    """Source-scoped intra-store catalogue identity anomaly summary and paginated groups."""

    source_code: str
    source_name: str
    total_source_products: int
    external_id_unique_enforced: bool
    duplicate_external_id_groups: int
    duplicate_sku_group_count: int
    duplicate_sku_product_count: int
    duplicate_dcatalogo_id_group_count: int
    duplicate_dcatalogo_id_product_count: int
    suspected_localization_anomaly_groups: int
    duplicate_same_language_groups: int
    date_from: date | None
    date_to: date | None
    ga4_property_code: str | None
    ads_account_code: str | None
    ga4_currency_code: str | None
    ads_currency_code: str | None
    total_ga4_withheld_revenue: Decimal
    total_ads_withheld_cost: Decimal
    total_groups: int
    limit: int
    offset: int
    groups: tuple[IntraStoreDuplicateGroup, ...]


def classify_duplicate_structural_pattern(
    members: Sequence[IntraStoreDuplicateMember],
) -> tuple[DuplicateStructuralPattern, str]:
    """Classify duplicate-group structure without claiming conclusive upstream root cause."""
    if not members:
        return (
            "unclassified_duplicate",
            "No member metadata available to classify structural pattern.",
        )
    has_multilang = any(m.translation_map_size >= 2 or m.active_alias_count > 0 for m in members)
    has_singleton_no_alias = any(
        m.translation_map_size <= 1 and m.active_alias_count == 0 for m in members
    )
    has_any_translation_map = any(m.translation_map_size > 0 for m in members)

    if has_multilang and has_singleton_no_alias:
        return (
            "suspected_localization_anomaly",
            "Imported translation-map evidence shows a multi-language record alongside "
            "singleton-map records with no active localized aliases. This pattern suggests "
            "a possible upstream localization/WPML linking anomaly, though imported metadata "
            "alone does not conclusively establish the upstream WordPress/WPML root cause.",
        )
    if has_any_translation_map or any(m.language_code for m in members):
        return (
            "duplicate_same_language_listing",
            "Members do not exhibit a multi-language-versus-singleton localization split; "
            "this pattern indicates duplicate catalogue listings within the same language scope.",
        )
    return (
        "unclassified_duplicate",
        "Imported records do not include translation-map metadata to distinguish "
        "localization anomalies from duplicate listings.",
    )


@dataclass(frozen=True, slots=True)
class GscUnresolvedUrlDiagnostic:
    """Unresolved product-like GSC URL with aggregated window materiality."""

    raw_page_url: str
    normalized_path: str
    observation_rows: int
    clicks: int
    impressions: int
    explanation: str


@dataclass(frozen=True, slots=True)
class GscAttributionDiagnostics:
    """GSC attribution quality summary and top unresolved product-like URLs."""

    availability: ChannelDiagnosticAvailability
    property_code: str | None = None
    display_name: str | None = None
    fallback_matching_enabled: bool = False
    matched_url_count: int = 0
    non_product_url_count: int = 0
    unresolved_product_url_count: int = 0
    unresolved_fact_rows: int = 0
    unresolved_clicks: int = 0
    unresolved_impressions: int = 0
    unresolved_urls: tuple[GscUnresolvedUrlDiagnostic, ...] = ()


@dataclass(frozen=True, slots=True)
class Ga4DiagnosticMetricTotals:
    """Aggregated GA4 diagnostic materiality metrics."""

    items_viewed: int = 0
    items_added_to_cart: int = 0
    items_purchased: int = 0
    item_revenue: Decimal = Decimal("0.00")


@dataclass(frozen=True, slots=True)
class Ga4DiagnosticItem:
    """Aggregated GA4 diagnostic item grouped by item_id with classification & parent evidence."""

    item_id: str
    attribution_status: Literal["ambiguous", "unmatched", "invalid"]
    item_classification: Ga4ItemClassificationKind
    classification_rule_name: str | None
    classification_label: str | None
    classification_provenance: str | None
    observation_rows: int
    items_viewed: int
    items_added_to_cart: int
    items_purchased: int
    item_revenue: Decimal
    observed_parent_skus: tuple[str, ...]
    parent_resolution_status: Ga4ParentResolutionStatus
    resolved_parent_canonical_id: int | None
    resolved_parent_title: str | None
    explanation: str


@dataclass(frozen=True, slots=True)
class Ga4AttributionDiagnostics:
    """GA4 attribution quality summary separating ambiguous, supplementary, and unmatched items."""

    availability: ChannelDiagnosticAvailability
    property_code: str | None = None
    display_name: str | None = None
    currency_code: str | None = None
    configured_classification_rules: int = 0
    ambiguous_distinct_item_ids: int = 0
    ambiguous_fact_rows: int = 0
    ambiguous_totals: Ga4DiagnosticMetricTotals = Ga4DiagnosticMetricTotals()
    supplementary_distinct_item_ids: int = 0
    supplementary_fact_rows: int = 0
    supplementary_totals: Ga4DiagnosticMetricTotals = Ga4DiagnosticMetricTotals()
    unmatched_unclassified_distinct_item_ids: int = 0
    unmatched_unclassified_fact_rows: int = 0
    unmatched_unclassified_totals: Ga4DiagnosticMetricTotals = Ga4DiagnosticMetricTotals()
    invalid_distinct_item_ids: int = 0
    invalid_fact_rows: int = 0
    invalid_totals: Ga4DiagnosticMetricTotals = Ga4DiagnosticMetricTotals()
    ambiguous_items: tuple[Ga4DiagnosticItem, ...] = ()
    supplementary_items: tuple[Ga4DiagnosticItem, ...] = ()
    unmatched_items: tuple[Ga4DiagnosticItem, ...] = ()


@dataclass(frozen=True, slots=True)
class AdsDiagnosticMetricTotals:
    """Aggregated Google Ads Shopping diagnostic materiality metrics."""

    impressions: int = 0
    clicks: int = 0
    cost: Decimal = Decimal("0.00")
    conversions: Decimal = Decimal("0.000000")
    conversions_value: Decimal = Decimal("0.000000")


@dataclass(frozen=True, slots=True)
class AdsDiagnosticItem:
    """Aggregated Ads Shopping ambiguous or unmatched identifier with distinct offer count."""

    identifier: str
    attribution_status: Literal["ambiguous", "unmatched"]
    distinct_offers: int
    feed_labels: tuple[str, ...]
    observation_rows: int
    impressions: int
    clicks: int
    cost: Decimal
    conversions: Decimal
    conversions_value: Decimal
    explanation: str


@dataclass(frozen=True, slots=True)
class AdsBlankIdentifierSummary:
    """Aggregated Ads Shopping observations with blank product_item_id."""

    observation_rows: int
    impressions: int
    clicks: int
    cost: Decimal
    conversions: Decimal
    conversions_value: Decimal


@dataclass(frozen=True, slots=True)
class AdsAttributionDiagnostics:
    """Google Ads Shopping attribution quality summary and unresolved identifier lists."""

    availability: ChannelDiagnosticAvailability
    account_code: str | None = None
    display_name: str | None = None
    currency_code: str | None = None
    ambiguous_distinct_identifiers: int = 0
    ambiguous_distinct_offers: int = 0
    ambiguous_fact_rows: int = 0
    ambiguous_totals: AdsDiagnosticMetricTotals = AdsDiagnosticMetricTotals()
    unmatched_distinct_identifiers: int = 0
    unmatched_distinct_offers: int = 0
    unmatched_fact_rows: int = 0
    unmatched_totals: AdsDiagnosticMetricTotals = AdsDiagnosticMetricTotals()
    blank_item_id_summary: AdsBlankIdentifierSummary | None = None
    ambiguous_items: tuple[AdsDiagnosticItem, ...] = ()
    unmatched_items: tuple[AdsDiagnosticItem, ...] = ()


@dataclass(frozen=True, slots=True)
class CrossChannelIdentifierCorroboration:
    """Exact normalized identifier corroboration across catalogue, GA4, and Ads diagnostics."""

    normalized_identifier: str
    channels: tuple[str, ...]
    catalogue_duplicate_sku: bool
    ga4_status: str | None
    ads_status: str | None
    ga4_revenue: Decimal | None
    ads_cost: Decimal | None
    note: str


@dataclass(frozen=True, slots=True)
class AttributionQualityDiagnostics:
    """Unified source-scoped cross-channel attribution quality diagnostics."""

    source_code: str
    source_name: str
    date_from: date
    date_to: date
    gsc: GscAttributionDiagnostics
    ga4: Ga4AttributionDiagnostics
    ads: AdsAttributionDiagnostics
    cross_channel_corroborations: tuple[CrossChannelIdentifierCorroboration, ...]


@dataclass(frozen=True, slots=True)
class SourceSystemIdentityMetadata:
    """Basic source metadata and product count for intra-store diagnostics."""

    source_id: int
    source_code: str
    source_name: str
    total_source_products: int


class StewardshipQueryRepository(Protocol):
    """Read-only repository port for intra-store catalogue identity diagnostics."""

    async def get_source_metadata(self, source_code: str) -> SourceSystemIdentityMetadata | None:
        """Fetch source metadata and total product count for one store."""
        ...

    async def list_intra_store_duplicate_groups(
        self,
        *,
        source_code: str,
    ) -> tuple[
        tuple[tuple[str, tuple[IntraStoreDuplicateMember, ...]], ...],
        tuple[tuple[str, tuple[IntraStoreDuplicateMember, ...]], ...],
    ]:
        """Return (duplicate_sku_groups, duplicate_dcatalogo_id_groups) for one source."""
        ...
