import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Protocol

from product_intelligence.domain.products import (
    IngestionStatus,
    ProductType,
    SkuNormalizationPolicy,
    normalize_sku_with_policy,
)

ItemIdStrategy = Literal["external_id", "sku", "sku_then_external_id"]
PropertySourceKind = Literal["synthetic", "ga4_data_api"]
PropertyLifecycleStatus = Literal["active", "legacy"]
AttributionStatus = Literal["matched", "unmatched", "ambiguous", "invalid"]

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
