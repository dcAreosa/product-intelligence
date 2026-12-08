import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Protocol

from product_intelligence.domain.products import (
    IngestionStatus,
    ProductType,
    SkuNormalizationPolicy,
    normalize_sku_with_policy,
)
from product_intelligence.domain.sync import SyncExecutionFence

ItemIdStrategy = Literal["external_id", "sku", "sku_then_external_id"]
PropertySourceKind = Literal["synthetic", "ga4_data_api"]
PropertyLifecycleStatus = Literal["active", "legacy"]
AttributionStatus = Literal["matched", "unmatched", "ambiguous", "invalid"]
Ga4ItemClassificationKind = Literal["supplementary_addon", "unclassified"]
Ga4ParentSkuSource = Literal["item_variant", "none"]
Ga4ParentResolutionStatus = Literal["resolved", "ambiguous", "unmatched", "not_applicable"]

MAX_GA4_CLASSIFICATION_RULES_PER_PROPERTY = 10
MAX_GA4_CLASSIFICATION_PATTERN_LEN = 128
MAX_GA4_CLASSIFICATION_INPUT_LEN = 255
_UNSAFE_REGEX_NESTED_QUANTIFIER_RE = re.compile(r"\([^)]*[+*][^)]*\)[+*?{]")

ACTIVE_GA4_REPORT_DEFINITION: str = "daily_item_performance_v1"

_INVALID_GA4_IDENTIFIERS = frozenset({"", "(not set)", "not set", "null", "none", "n/a", "(other)"})


class AnalyticsValidationError(ValueError):
    """Raised when a GA4 property or report payload fails validation."""


class AnalyticsNotFoundError(LookupError):
    """Raised when a requested GA4 property does not exist."""


def normalize_ga4_item_variant(raw: str | None) -> str:
    """Normalize GA4 itemVariant to a non-null string key (empty string when absent)."""
    if raw is None:
        return ""
    return raw.strip()


def compute_ga4_fact_content_hash(
    *,
    report_date: date,
    item_id: str,
    normalized_item_variant: str,
    currency_code: str,
    items_viewed: int,
    items_added_to_cart: int,
    items_purchased: int,
    item_revenue: Decimal,
) -> str:
    """Compute a deterministic SHA-256 hash over a normalized GA4 daily fact."""
    payload = {
        "report_date": report_date.isoformat(),
        "item_id": item_id,
        "normalized_item_variant": normalized_item_variant,
        "currency_code": currency_code,
        "items_viewed": items_viewed,
        "items_added_to_cart": items_added_to_cart,
        "items_purchased": items_purchased,
        "item_revenue": f"{item_revenue:.2f}",
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True, slots=True)
class AnalyticsPropertyConfig:
    """Domain representation of a configured GA4 property."""

    property_code: str
    display_name: str
    time_zone: str
    currency_code: str
    eligible_source_codes: tuple[str, ...]
    item_id_strategy: ItemIdStrategy
    config_version: int = 1
    source_kind: PropertySourceKind = "synthetic"
    ga4_property_id: str | None = None
    lifecycle_status: PropertyLifecycleStatus = "active"
    is_preferred: bool = False
    sku_normalization_policy: SkuNormalizationPolicy = "exact_trimmed"


@dataclass(frozen=True, slots=True)
class AnalyticsPropertyView:
    """Property overview including latest import metadata."""

    property_code: str
    display_name: str
    time_zone: str
    currency_code: str
    eligible_source_codes: tuple[str, ...]
    item_id_strategy: ItemIdStrategy
    config_version: int
    last_import_status: IngestionStatus | None
    last_import_at: datetime | None
    total_fact_rows: int
    source_kind: PropertySourceKind = "synthetic"
    ga4_property_id: str | None = None
    lifecycle_status: PropertyLifecycleStatus = "active"
    is_preferred: bool = False
    sku_normalization_policy: SkuNormalizationPolicy = "exact_trimmed"


@dataclass(frozen=True, slots=True)
class NormalizedGa4FactInput:
    """Validated and normalized GA4 daily item fact ready for persistence."""

    report_date: date
    item_id: str
    item_variant: str | None
    normalized_item_variant: str
    currency_code: str
    items_viewed: int
    items_added_to_cart: int
    items_purchased: int
    item_revenue: Decimal
    content_hash: str


@dataclass(frozen=True, slots=True)
class Ga4ImportSummary:
    """Result summary of a GA4 report import run."""

    run_id: int
    property_code: str
    status: IngestionStatus
    records_total: int
    records_created: int
    records_updated: int
    records_unchanged: int
    records_removed: int
    error_summary: str | None = None


@dataclass(frozen=True, slots=True)
class CatalogAttributionCandidate:
    """Eligible source product projection used by the attribution resolver."""

    source_product_id: int
    canonical_product_id: int
    canonical_title: str
    source_code: str
    external_id: str
    sku: str | None
    product_type: ProductType
    variant_attributes: dict[str, str] | None
    title: str
    is_active: bool = True


@dataclass(frozen=True, slots=True)
class Ga4FactRecord:
    """Persisted GA4 daily item observation."""

    id: int
    property_code: str
    report_definition: str
    report_date: date
    item_id: str
    item_variant: str | None
    normalized_item_variant: str
    currency_code: str
    items_viewed: int
    items_added_to_cart: int
    items_purchased: int
    item_revenue: Decimal
    imported_at: datetime


@dataclass(frozen=True, slots=True)
class Ga4ItemAggregateRow:
    """SQL-aggregated GA4 metrics per distinct (item_id, item_variant, normalized_item_variant)."""

    item_id: str
    item_variant: str | None
    normalized_item_variant: str
    currency_code: str
    report_definition: str
    observation_rows: int
    items_viewed: int
    items_added_to_cart: int
    items_purchased: int
    item_revenue: Decimal


@dataclass(frozen=True, slots=True)
class Ga4DailyItemAggregateRow:
    """Lightweight daily GA4 item projection for daily trend aggregation without ORM hydration."""

    report_date: date
    item_id: str
    item_variant: str | None
    normalized_item_variant: str
    currency_code: str
    report_definition: str
    items_viewed: int
    items_added_to_cart: int
    items_purchased: int
    item_revenue: Decimal


def build_ga4_candidate_index(
    candidates: Sequence[CatalogAttributionCandidate],
    *,
    sku_normalization_policy: SkuNormalizationPolicy = "exact_trimmed",
) -> tuple[
    dict[str, list[CatalogAttributionCandidate]],
    dict[str, list[CatalogAttributionCandidate]],
]:
    """Index eligible GA4 catalog candidates by normalized SKU and external_id for O(1) lookup."""
    by_sku: dict[str, list[CatalogAttributionCandidate]] = {}
    by_ext: dict[str, list[CatalogAttributionCandidate]] = {}
    for cand in candidates:
        norm_sku = normalize_sku_with_policy(cand.sku, sku_normalization_policy)
        if norm_sku is not None:
            by_sku.setdefault(norm_sku, []).append(cand)
        if cand.external_id:
            by_ext.setdefault(cand.external_id, []).append(cand)
    return by_sku, by_ext


def lookup_ga4_candidates(
    item_id: str,
    *,
    by_sku: dict[str, list[CatalogAttributionCandidate]],
    by_ext: dict[str, list[CatalogAttributionCandidate]],
    sku_normalization_policy: SkuNormalizationPolicy = "exact_trimmed",
) -> list[CatalogAttributionCandidate]:
    """Return deduplicated candidate subset matching item_id by SKU or external_id."""
    cleaned_id = item_id.strip()
    if not cleaned_id:
        return []
    target_sku = normalize_sku_with_policy(cleaned_id, sku_normalization_policy)
    matched: dict[int, CatalogAttributionCandidate] = {}
    if target_sku is not None:
        for cand in by_sku.get(target_sku, ()):
            matched[cand.source_product_id] = cand
    for cand in by_ext.get(cleaned_id, ()):
        matched[cand.source_product_id] = cand
    return list(matched.values())


@dataclass(frozen=True, slots=True)
class AttributionResolution:
    """Deterministic explanation of how a GA4 observation maps to a catalog product."""

    status: AttributionStatus
    source_product_id: int | None
    canonical_product_id: int | None
    canonical_title: str | None
    source_code: str | None
    external_id: str | None
    sku: str | None
    rule: str
    explanation: str


@dataclass(frozen=True, slots=True)
class AnalyticsImportRunView:
    """Read-model projection of an analytics import run."""

    id: int
    property_code: str
    display_name: str
    report_definition: str
    fixture_name: str
    currency_code: str
    date_start: date
    date_end: date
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


def _variant_matches_attributes(
    item_variant: str,
    variant_attributes: dict[str, str] | None,
) -> bool:
    if not variant_attributes:
        return False
    norm = item_variant.strip().lower()
    for key, val in variant_attributes.items():
        if norm == val.strip().lower() or norm == f"{key.lower()}={val.strip().lower()}":
            return True
    return False


def _dedupe_candidates_by_source_product(
    matches: Sequence[CatalogAttributionCandidate],
) -> list[CatalogAttributionCandidate]:
    by_sp: dict[int, CatalogAttributionCandidate] = {}
    for candidate in matches:
        existing = by_sp.get(candidate.source_product_id)
        if existing is None or (not existing.is_active and candidate.is_active):
            by_sp[candidate.source_product_id] = candidate
    return list(by_sp.values())


def resolve_ga4_item_identity(
    *,
    item_id: str,
    item_variant: str | None,
    strategy: ItemIdStrategy,
    eligible_candidates: Sequence[CatalogAttributionCandidate],
    sku_normalization_policy: SkuNormalizationPolicy = "exact_trimmed",
) -> AttributionResolution:
    """Deterministically resolve a GA4 (itemId, itemVariant) against eligible catalog records."""
    cleaned_id = item_id.strip()
    if cleaned_id.lower() in _INVALID_GA4_IDENTIFIERS:
        return AttributionResolution(
            status="invalid",
            source_product_id=None,
            canonical_product_id=None,
            canonical_title=None,
            source_code=None,
            external_id=None,
            sku=None,
            rule="invalid_identifier",
            explanation="Identifier is empty or a reserved GA4 placeholder.",
        )

    target_sku = normalize_sku_with_policy(cleaned_id, sku_normalization_policy)
    matched_strategy: Literal["external_id", "sku"]
    if strategy == "external_id":
        matches = _dedupe_candidates_by_source_product(
            [c for c in eligible_candidates if c.external_id == cleaned_id]
        )
        matched_strategy = "external_id"
    elif strategy == "sku":
        matches = _dedupe_candidates_by_source_product(
            [
                c
                for c in eligible_candidates
                if target_sku is not None
                and normalize_sku_with_policy(c.sku, sku_normalization_policy) == target_sku
            ]
        )
        matched_strategy = "sku"
    else:
        sku_matches = _dedupe_candidates_by_source_product(
            [
                c
                for c in eligible_candidates
                if target_sku is not None
                and normalize_sku_with_policy(c.sku, sku_normalization_policy) == target_sku
            ]
        )
        ext_matches = _dedupe_candidates_by_source_product(
            [c for c in eligible_candidates if c.external_id == cleaned_id]
        )
        if sku_matches and ext_matches:
            sku_ids = {c.source_product_id for c in sku_matches}
            ext_ids = {c.source_product_id for c in ext_matches}
            if sku_ids != ext_ids:
                return AttributionResolution(
                    status="ambiguous",
                    source_product_id=None,
                    canonical_product_id=None,
                    canonical_title=None,
                    source_code=None,
                    external_id=None,
                    sku=None,
                    rule="sku_external_id_collision",
                    explanation=(
                        f"Identifier '{cleaned_id}' matched both a SKU and a different "
                        "product's external_id."
                    ),
                )
        if sku_matches:
            matches = sku_matches
            matched_strategy = "sku"
        else:
            matches = ext_matches
            matched_strategy = "external_id"

    if not matches:
        return AttributionResolution(
            status="unmatched",
            source_product_id=None,
            canonical_product_id=None,
            canonical_title=None,
            source_code=None,
            external_id=None,
            sku=None,
            rule=f"{strategy}_no_match",
            explanation=f"No eligible source product matched {strategy}='{cleaned_id}'.",
        )

    norm_variant = normalize_ga4_item_variant(item_variant)
    if len(matches) > 1:
        if norm_variant:
            variant_narrowed = [
                m
                for m in matches
                if m.product_type != "variable"
                and _variant_matches_attributes(norm_variant, m.variant_attributes)
            ]
            if len(variant_narrowed) == 1:
                match = variant_narrowed[0]
                return AttributionResolution(
                    status="matched",
                    source_product_id=match.source_product_id,
                    canonical_product_id=match.canonical_product_id,
                    canonical_title=match.canonical_title,
                    source_code=match.source_code,
                    external_id=match.external_id,
                    sku=match.sku,
                    rule=f"exact_{matched_strategy}_with_variant",
                    explanation=(
                        f"Matched {match.source_code} #{match.external_id} via "
                        f"{matched_strategy}='{cleaned_id}' and variant='{norm_variant}'."
                    ),
                )
        return AttributionResolution(
            status="ambiguous",
            source_product_id=None,
            canonical_product_id=None,
            canonical_title=None,
            source_code=None,
            external_id=None,
            sku=None,
            rule=f"{matched_strategy}_ambiguous",
            explanation=(
                f"Multiple ({len(matches)}) eligible source products matched "
                f"{matched_strategy}='{cleaned_id}'."
            ),
        )

    match = matches[0]
    if norm_variant:
        if match.product_type == "variable":
            return AttributionResolution(
                status="ambiguous",
                source_product_id=None,
                canonical_product_id=None,
                canonical_title=None,
                source_code=None,
                external_id=None,
                sku=None,
                rule="variant_on_variable_parent",
                explanation=(
                    f"GA4 itemVariant='{norm_variant}' was reported for variable parent "
                    f"{match.source_code} #{match.external_id}; "
                    "refusing speculative variation link."
                ),
            )
        if match.variant_attributes and not _variant_matches_attributes(
            norm_variant, match.variant_attributes
        ):
            return AttributionResolution(
                status="ambiguous",
                source_product_id=None,
                canonical_product_id=None,
                canonical_title=None,
                source_code=None,
                external_id=None,
                sku=None,
                rule="variant_mismatch",
                explanation=(
                    f"GA4 itemVariant='{norm_variant}' conflicts with catalog attributes "
                    f"{match.variant_attributes} on {match.source_code} #{match.external_id}."
                ),
            )

    return AttributionResolution(
        status="matched",
        source_product_id=match.source_product_id,
        canonical_product_id=match.canonical_product_id,
        canonical_title=match.canonical_title,
        source_code=match.source_code,
        external_id=match.external_id,
        sku=match.sku,
        rule=f"exact_{matched_strategy}",
        explanation=(
            f"Matched {match.source_code} #{match.external_id} via "
            f"{matched_strategy}='{cleaned_id}'."
        ),
    )


class AnalyticsIngestionRepository(Protocol):
    """Persistence port for GA4 properties and atomic report imports."""

    async def upsert_property(self, config: AnalyticsPropertyConfig) -> AnalyticsPropertyConfig:
        """Create or update an analytics property configuration."""
        ...

    async def get_property(self, property_code: str) -> AnalyticsPropertyConfig | None:
        """Fetch property configuration by code."""
        ...

    async def import_report_snapshot(
        self,
        *,
        property_code: str,
        report_definition: str,
        fixture_name: str,
        currency_code: str,
        date_start: date,
        date_end: date,
        quality_metadata: dict[str, object],
        facts: Sequence[NormalizedGa4FactInput],
        fence: SyncExecutionFence | None = None,
    ) -> Ga4ImportSummary:
        """Persist a complete GA4 report snapshot atomically with replacement semantics."""
        ...

    async def record_failed_import(
        self,
        *,
        property_code: str,
        report_definition: str,
        fixture_name: str,
        currency_code: str,
        date_start: date,
        date_end: date,
        total_records: int,
        quality_metadata: dict[str, object],
        error_summary: str,
    ) -> int:
        """Persist a failed import run in an independent transaction."""
        ...


class AnalyticsQueryRepository(Protocol):
    """Read-only query port for GA4 analytical facts, catalog candidates, and import history."""

    async def list_properties(self) -> Sequence[AnalyticsPropertyView]:
        """List configured GA4 properties with latest import status."""
        ...

    async def get_property(self, property_code: str) -> AnalyticsPropertyConfig | None:
        """Fetch a single property configuration."""
        ...

    async def list_facts_for_window(
        self,
        *,
        property_code: str,
        date_from: date,
        date_to: date,
        report_definition: str = ACTIVE_GA4_REPORT_DEFINITION,
    ) -> Sequence[Ga4FactRecord]:
        """Load GA4 daily facts for a property, active currency, report definition, and window."""
        ...

    async def list_item_aggregates_for_window(
        self,
        *,
        property_code: str,
        date_from: date,
        date_to: date,
        report_definition: str = ACTIVE_GA4_REPORT_DEFINITION,
    ) -> tuple[Ga4ItemAggregateRow, ...]:
        """Return SQL-aggregated GA4 metrics grouped by distinct item identity."""
        ...

    async def list_daily_item_aggregates_for_window(
        self,
        *,
        property_code: str,
        date_from: date,
        date_to: date,
        report_definition: str = ACTIVE_GA4_REPORT_DEFINITION,
    ) -> tuple[Ga4DailyItemAggregateRow, ...]:
        """Return lightweight daily GA4 item projections without full ORM hydration."""
        ...

    async def list_facts_page_for_window(
        self,
        *,
        property_code: str,
        date_from: date,
        date_to: date,
        report_definition: str = ACTIVE_GA4_REPORT_DEFINITION,
        item_id_contains: str | None = None,
        report_date: date | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[tuple[Ga4FactRecord, ...], int]:
        """Return a SQL-paginated page of GA4 daily facts and total row count."""
        ...

    async def list_quality_warnings_for_window(
        self,
        *,
        property_code: str,
        date_from: date,
        date_to: date,
        report_definition: str = ACTIVE_GA4_REPORT_DEFINITION,
    ) -> Sequence[dict[str, object]]:
        """Load quality metadata from succeeded import runs matching property currency and def."""
        ...

    async def list_eligible_catalog_candidates(
        self,
        source_codes: Sequence[str],
    ) -> Sequence[CatalogAttributionCandidate]:
        """Batch-load all source products for eligible source codes."""
        ...

    async def list_import_runs(
        self,
        *,
        property_code: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[Sequence[AnalyticsImportRunView], int]:
        """List paginated analytics import runs ordered newest first."""
        ...


def validate_ga4_classification_pattern(pattern: str) -> re.Pattern[str]:
    """Validate and compile an anchored, bounded GA4 item classification regex."""
    cleaned = pattern.strip()
    if not cleaned:
        raise AnalyticsValidationError("GA4 classification item_id_pattern must not be blank.")
    if len(cleaned) > MAX_GA4_CLASSIFICATION_PATTERN_LEN:
        raise AnalyticsValidationError(
            f"GA4 item_id_pattern exceeds max {MAX_GA4_CLASSIFICATION_PATTERN_LEN} chars."
        )
    if not (cleaned.startswith("^") and cleaned.endswith("$")):
        raise AnalyticsValidationError(
            "GA4 classification item_id_pattern must be explicitly anchored with '^' and '$'."
        )
    if _UNSAFE_REGEX_NESTED_QUANTIFIER_RE.search(cleaned):
        raise AnalyticsValidationError(
            "GA4 classification item_id_pattern must not contain nested quantifiers."
        )
    try:
        return re.compile(cleaned)
    except re.error as exc:
        raise AnalyticsValidationError(
            f"Invalid GA4 classification item_id_pattern regex: {exc}"
        ) from exc


@dataclass(frozen=True, slots=True)
class Ga4ItemClassificationRule:
    """Property-scoped deterministic classification rule for GA4 item identifiers."""

    property_code: str
    rule_name: str
    classification: Literal["supplementary_addon"]
    item_id_pattern: str
    label: str
    provenance: str
    parent_sku_source: Ga4ParentSkuSource = "none"
    _compiled: re.Pattern[str] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not self.property_code.strip():
            raise AnalyticsValidationError("GA4 classification rule requires a property_code.")
        if not self.rule_name.strip():
            raise AnalyticsValidationError("GA4 classification rule requires a rule_name.")
        if not self.label.strip():
            raise AnalyticsValidationError("GA4 classification rule requires a label.")
        if not self.provenance.strip():
            raise AnalyticsValidationError("GA4 classification rule requires provenance.")
        compiled = validate_ga4_classification_pattern(self.item_id_pattern)
        object.__setattr__(self, "_compiled", compiled)

    def matches(self, item_id: str) -> bool:
        """Return True when trimmed item_id matches this rule's anchored pattern."""
        cleaned = item_id.strip()
        if not cleaned or len(cleaned) > MAX_GA4_CLASSIFICATION_INPUT_LEN:
            return False
        return self._compiled.fullmatch(cleaned) is not None


@dataclass(frozen=True, slots=True)
class Ga4ItemClassificationConfig:
    """Bounded, property-scoped registry of GA4 item classification rules."""

    rules_by_property: Mapping[str, tuple[Ga4ItemClassificationRule, ...]]

    @classmethod
    def empty(cls) -> "Ga4ItemClassificationConfig":
        """Return an empty classification configuration (zero configured rules)."""
        return cls(rules_by_property={})

    @classmethod
    def from_rules(
        cls, rules: Sequence[Ga4ItemClassificationRule]
    ) -> "Ga4ItemClassificationConfig":
        """Group and validate classification rules by explicit property_code."""
        grouped: dict[str, list[Ga4ItemClassificationRule]] = {}
        seen_names: dict[str, set[str]] = {}
        for rule in rules:
            prop = rule.property_code.strip()
            bucket = grouped.setdefault(prop, [])
            names = seen_names.setdefault(prop, set())
            if rule.rule_name in names:
                raise AnalyticsValidationError(
                    f"Duplicate GA4 classification rule_name '{rule.rule_name}' "
                    f"for property '{prop}'."
                )
            if len(bucket) >= MAX_GA4_CLASSIFICATION_RULES_PER_PROPERTY:
                raise AnalyticsValidationError(
                    f"Property '{prop}' exceeds maximum of "
                    f"{MAX_GA4_CLASSIFICATION_RULES_PER_PROPERTY} GA4 classification rules."
                )
            names.add(rule.rule_name)
            bucket.append(rule)
        return cls(rules_by_property={k: tuple(v) for k, v in grouped.items()})

    def rules_for_property(self, property_code: str) -> tuple[Ga4ItemClassificationRule, ...]:
        """Return ordered rules explicitly scoped to property_code (never global)."""
        return self.rules_by_property.get(property_code, ())


@dataclass(frozen=True, slots=True)
class Ga4ParentSkuEvidence:
    """Read-only parent SKU observation extracted from item_variant without attribution rollup."""

    observed_parent_sku: str
    resolution_status: Ga4ParentResolutionStatus
    canonical_product_id: int | None = None
    canonical_title: str | None = None
    matching_source_product_count: int = 0


@dataclass(frozen=True, slots=True)
class Ga4ItemClassificationResult:
    """Deterministic classification result independent of catalog attribution status."""

    classification: Ga4ItemClassificationKind
    rule_name: str | None = None
    label: str | None = None
    provenance: str | None = None
    parent_sku_evidence: Ga4ParentSkuEvidence | None = None


def resolve_observed_parent_sku_evidence(
    raw_item_variant: str | None,
    *,
    by_sku: Mapping[str, Sequence[CatalogAttributionCandidate]],
    sku_normalization_policy: SkuNormalizationPolicy = "exact_trimmed",
) -> Ga4ParentSkuEvidence | None:
    """Inspect observed item_variant as a potential parent SKU without asserting false links."""
    if raw_item_variant is None:
        return None
    cleaned = raw_item_variant.strip()
    if not cleaned or cleaned.lower() in _INVALID_GA4_IDENTIFIERS:
        return None
    target_sku = normalize_sku_with_policy(cleaned, sku_normalization_policy)
    if target_sku is None:
        return Ga4ParentSkuEvidence(
            observed_parent_sku=cleaned,
            resolution_status="unmatched",
            matching_source_product_count=0,
        )
    candidates = _dedupe_candidates_by_source_product(by_sku.get(target_sku, ()))
    if not candidates:
        return Ga4ParentSkuEvidence(
            observed_parent_sku=cleaned,
            resolution_status="unmatched",
            matching_source_product_count=0,
        )
    canonical_ids = {c.canonical_product_id for c in candidates}
    if len(canonical_ids) == 1 and len(candidates) == 1:
        only = candidates[0]
        return Ga4ParentSkuEvidence(
            observed_parent_sku=cleaned,
            resolution_status="resolved",
            canonical_product_id=only.canonical_product_id,
            canonical_title=only.canonical_title,
            matching_source_product_count=1,
        )
    return Ga4ParentSkuEvidence(
        observed_parent_sku=cleaned,
        resolution_status="ambiguous",
        canonical_product_id=None,
        canonical_title=None,
        matching_source_product_count=len(candidates),
    )


def classify_ga4_item_observation(
    *,
    property_code: str,
    item_id: str,
    item_variant: str | None,
    config: Ga4ItemClassificationConfig,
    by_sku: Mapping[str, Sequence[CatalogAttributionCandidate]] | None = None,
    sku_normalization_policy: SkuNormalizationPolicy = "exact_trimmed",
) -> Ga4ItemClassificationResult:
    """Deterministically classify a GA4 item observation under property-scoped rules.

    Classification is strictly independent from AttributionResolution and never
    changes catalog attribution status or allocates metrics to parent products.
    """
    rules = config.rules_for_property(property_code)
    if not rules:
        return Ga4ItemClassificationResult(classification="unclassified")
    for rule in rules:
        if rule.matches(item_id):
            parent_evidence: Ga4ParentSkuEvidence | None = None
            if rule.parent_sku_source == "item_variant" and by_sku is not None:
                parent_evidence = resolve_observed_parent_sku_evidence(
                    item_variant,
                    by_sku=by_sku,
                    sku_normalization_policy=sku_normalization_policy,
                )
            elif rule.parent_sku_source == "item_variant" and item_variant:
                cleaned_var = item_variant.strip()
                if cleaned_var and cleaned_var.lower() not in _INVALID_GA4_IDENTIFIERS:
                    parent_evidence = Ga4ParentSkuEvidence(
                        observed_parent_sku=cleaned_var,
                        resolution_status="not_applicable",
                    )
            return Ga4ItemClassificationResult(
                classification=rule.classification,
                rule_name=rule.rule_name,
                label=rule.label,
                provenance=rule.provenance,
                parent_sku_evidence=parent_evidence,
            )
    return Ga4ItemClassificationResult(classification="unclassified")
