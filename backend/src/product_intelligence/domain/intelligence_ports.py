"""Domain read-adapter contracts and boundary ports for Unified Product Intelligence.

Keeps read-session lifecycles, catalog/source read records, and query ports pure
so ``application`` orchestrates analytics without importing SQLAlchemy or ORM models.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Protocol, runtime_checkable

from product_intelligence.domain.intelligence import (
    CategoryOption,
    CohortFilterCriteria,
    CohortKind,
    ComparisonProductTarget,
    IntelligencePropertyOption,
    IntelligenceSourceOption,
    ProductAdsPerformance,
    ProductGa4Performance,
    ProductGscPerformance,
    ProductScopeKind,
    SourceAvailabilityStatus,
    UnifiedProductDetail,
)
from product_intelligence.domain.intelligence_calculations import (
    AdsSpAgg,
    CohortPeerInput,
    Ga4SpAgg,
    GscSpAgg,
    TargetAdsSliceInput,
    TargetGa4SliceInput,
    TargetGscSliceInput,
)
from product_intelligence.domain.quality import (
    AdsQualityStats,
    Ga4QualityStats,
    GscQualityStats,
    SourceFreshnessInput,
)


@runtime_checkable
class AnalyticalReadContext(Protocol):
    """Opaque read-transaction and request-local lookup cache handle."""


class AnalyticalReadScopeProvider(Protocol):
    """Provides bounded read-only sessions spanning multi-step analytical queries."""

    def open_readonly(self) -> AbstractAsyncContextManager[AnalyticalReadContext]:
        """Enter a bounded read-only analytical scope for one request."""
        ...


@dataclass(frozen=True, slots=True)
class SourceSystemInfo:
    """Minimal verified catalog source identity."""

    id: int
    code: str
    name: str
    source_type: str


@dataclass(frozen=True, slots=True)
class ExplorerCatalogProduct:
    """Lightweight commercial catalog row projected for Product Explorer."""

    sp_id: int
    canonical_product_id: int
    canonical_title: str
    canonical_slug: str
    external_id: str
    sku: str | None
    category_name: str | None
    status: str
    stock_status: str
    stock_quantity: int | None
    price_amount: Decimal | None
    currency: str
    permalink: str | None
    last_seen_at: datetime
    source_modified_at: datetime | None
    primary_image_url: str | None = None
    primary_thumbnail_url: str | None = None
    primary_image_alt: str | None = None
    primary_image_external_id: str | None = None


@dataclass(frozen=True, slots=True)
class ResolvedComparisonTarget:
    """Resolved product/canonical comparison target without exposing ORM models."""

    target_idx: int
    canonical_product_id: int
    canonical_title: str
    canonical_slug: str
    confirmed_member_count: int
    source_code: str
    source_name: str
    source_product_id: int | None
    representative_sp_id: int
    scope_kind: ProductScopeKind
    target_sp_ids: frozenset[int]
    external_id: str
    sku: str | None
    category_name: str | None
    status: str
    stock_status: str
    stock_quantity: int | None
    price_amount: Decimal | None
    regular_price_amount: Decimal | None
    sale_price_amount: Decimal | None
    currency: str
    permalink: str | None
    source_modified_at: datetime | None
    last_seen_at: datetime
    localized_url_count: int
    genuine_translation_languages: tuple[str, ...]
    fallback_only_languages: tuple[str, ...]
    primary_image_url: str | None = None
    primary_thumbnail_url: str | None = None
    primary_image_alt: str | None = None
    primary_image_external_id: str | None = None


@dataclass(frozen=True, slots=True)
class ProductPerformanceScope:
    """Resolved product scope metadata for single-product performance queries."""

    source_system_id: int
    scope_kind: ProductScopeKind
    target_sp_ids: set[int]
    catalog_currency: str


@dataclass(frozen=True, slots=True)
class CohortResolvedContext:
    """Resolved category metadata and lightweight commercial peers for cohort benchmarks."""

    selected_category: str | None
    selected_external_category_id: str | None
    selected_category_slug: str | None
    selected_category_is_authoritative_id: bool | None
    target_available_categories: tuple[str, ...]
    target_available_category_options: tuple[CategoryOption, ...]
    eligible_before_exclusion: int
    target_excluded: bool
    deduplicated_members_removed: int
    peers: tuple[CohortPeerInput, ...]


@dataclass(frozen=True, slots=True)
class GscSourceAggregation:
    """GSC property availability, per-product metrics, and quality stats for one source."""

    availability: SourceAvailabilityStatus
    by_sp: dict[int, GscSpAgg]
    quality_stats: GscQualityStats


@dataclass(frozen=True, slots=True)
class GscDetailReadResult:
    """Single-product GSC breakdown and property run-quality statistics."""

    performance: ProductGscPerformance
    quality_stats: GscQualityStats


@dataclass(frozen=True, slots=True)
class GscSliceReadResult:
    """Target-scoped GSC comparison slice totals, trends, and optional source-wide maps."""

    property_code: str | None
    availability: SourceAvailabilityStatus
    imported_min_date: date | None
    imported_max_date: date | None
    quality_stats: GscQualityStats
    per_target: dict[int, TargetGscSliceInput]
    source_by_sp: dict[int, GscSpAgg] | None
    source_ambiguous_sp_ids: set[int] | None


@dataclass(frozen=True, slots=True)
class Ga4SourceAggregation:
    """GA4 property availability, per-product metrics, ambiguities, and quality stats."""

    availability: SourceAvailabilityStatus
    by_sp: dict[int, Ga4SpAgg]
    ambiguous_sp_ids: set[int]
    quality_stats: Ga4QualityStats


@dataclass(frozen=True, slots=True)
class Ga4DetailReadResult:
    """Single-product GA4 breakdown and property quality statistics."""

    performance: ProductGa4Performance
    quality_stats: Ga4QualityStats


@dataclass(frozen=True, slots=True)
class Ga4SliceReadResult:
    """Target-scoped GA4 comparison slice totals, trends, and optional source-wide maps."""

    property_code: str | None
    time_zone: str | None
    currency_code: str | None
    availability: SourceAvailabilityStatus
    imported_min_date: date | None
    imported_max_date: date | None
    has_purchase_inst: bool
    quality_stats: Ga4QualityStats
    per_target: dict[int, TargetGa4SliceInput]
    source_by_sp: dict[int, Ga4SpAgg] | None
    source_ambiguous_sp_ids: set[int] | None


@dataclass(frozen=True, slots=True)
class AdsSourceAggregation:
    """Google Ads account availability, per-product metrics, ambiguities, and quality."""

    availability: SourceAvailabilityStatus
    by_sp: dict[int, AdsSpAgg]
    ambiguous_sp_ids: set[int]
    quality_stats: AdsQualityStats


@dataclass(frozen=True, slots=True)
class AdsDetailReadResult:
    """Single-product Google Ads breakdown and account quality statistics."""

    performance: ProductAdsPerformance
    quality_stats: AdsQualityStats


@dataclass(frozen=True, slots=True)
class AdsSliceReadResult:
    """Target-scoped Ads comparison slice totals, trends, and optional source-wide maps."""

    account_code: str | None
    time_zone: str | None
    currency_code: str | None
    availability: SourceAvailabilityStatus
    imported_min_date: date | None
    imported_max_date: date | None
    quality_stats: AdsQualityStats
    per_target: dict[int, TargetAdsSliceInput]
    source_by_sp: dict[int, AdsSpAgg] | None
    source_ambiguous_sp_ids: set[int] | None


class CatalogIntelligenceReader(Protocol):
    """Read port for catalog identity, commercial rows, categories, and localization meta."""

    async def load_context_sources_and_categories(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_code: str | None,
    ) -> tuple[
        tuple[IntelligenceSourceOption, ...],
        tuple[str, ...],
        tuple[CategoryOption, ...],
    ]: ...

    async def load_source_system(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_code: str,
    ) -> SourceSystemInfo: ...

    async def list_filtered_source_products(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_system_id: int,
        source_code: str,
        q: str | None,
        category: str | None,
        external_category_id: str | None,
        status: str | None,
        stock_status: str | None,
    ) -> tuple[ExplorerCatalogProduct, ...]: ...

    async def load_canonical_member_counts(
        self,
        ctx: AnalyticalReadContext,
        *,
        canonical_ids: Sequence[int],
    ) -> dict[int, int]: ...

    async def get_product_detail(
        self,
        ctx: AnalyticalReadContext,
        *,
        canonical_product_id: int,
        source_code: str,
    ) -> UnifiedProductDetail: ...

    async def resolve_product_performance_scope(
        self,
        ctx: AnalyticalReadContext,
        *,
        canonical_product_id: int,
        source_code: str,
        source_product_id: int | None,
    ) -> ProductPerformanceScope: ...

    async def resolve_comparison_targets(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_code: str,
        targets: tuple[ComparisonProductTarget, ...],
    ) -> tuple[SourceSystemInfo, tuple[ResolvedComparisonTarget, ...]]: ...

    async def load_cohort_context_and_peers(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_system_id: int,
        source_code: str,
        target_canonical_product_id: int,
        target_sp_id: int,
        cohort_type: CohortKind,
        cohort_targets: tuple[ComparisonProductTarget, ...],
        filters: CohortFilterCriteria,
        exclude_target: bool,
    ) -> CohortResolvedContext: ...

    async def load_source_freshness_meta(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_system_id: int,
        default_currency: str,
    ) -> SourceFreshnessInput: ...


class GscIntelligenceReader(Protocol):
    """Read port for Google Search Console properties and URL-attributed observations."""

    async def list_property_options(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_code: str | None,
    ) -> tuple[IntelligencePropertyOption, ...]: ...

    async def aggregate_for_source(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_code: str,
        gsc_property_code: str | None,
        date_from: date,
        date_to: date,
    ) -> GscSourceAggregation: ...

    async def get_product_detail_performance(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_code: str,
        target_sp_ids: set[int],
        gsc_property_code: str | None,
        date_from: date,
        date_to: date,
    ) -> GscDetailReadResult: ...

    async def fetch_comparison_slice(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_code: str,
        gsc_property_code: str | None,
        date_from: date,
        date_to: date,
        all_target_sp_ids: set[int],
        sp_to_target_indices: Mapping[int, list[int]],
        target_indices: Sequence[int],
        collect_source_maps: bool,
    ) -> GscSliceReadResult: ...


class Ga4IntelligenceReader(Protocol):
    """Read port for GA4 properties, item attribution, and instrumentation checks."""

    async def list_property_options(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_code: str | None,
    ) -> tuple[IntelligencePropertyOption, ...]: ...

    async def aggregate_for_source(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_code: str,
        ga4_property_code: str | None,
        date_from: date,
        date_to: date,
    ) -> Ga4SourceAggregation: ...

    async def get_product_detail_performance(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_code: str,
        target_sp_ids: set[int],
        ga4_property_code: str | None,
        date_from: date,
        date_to: date,
        catalog_currency: str | None,
    ) -> Ga4DetailReadResult: ...

    async def fetch_comparison_slice(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_code: str,
        ga4_property_code: str | None,
        date_from: date,
        date_to: date,
        all_target_sp_ids: set[int],
        sp_to_target_indices: Mapping[int, list[int]],
        target_indices: Sequence[int],
        collect_source_maps: bool,
    ) -> Ga4SliceReadResult: ...


class AdsIntelligenceReader(Protocol):
    """Read port for Google Ads accounts, SKU attribution, and Shopping daily facts."""

    async def list_account_options(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_code: str | None,
    ) -> tuple[IntelligencePropertyOption, ...]: ...

    async def aggregate_for_source(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_code: str,
        ads_account_code: str | None,
        date_from: date,
        date_to: date,
    ) -> AdsSourceAggregation: ...

    async def get_product_detail_performance(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_code: str,
        target_sp_ids: set[int],
        ads_account_code: str | None,
        date_from: date,
        date_to: date,
        catalog_currency: str,
    ) -> AdsDetailReadResult: ...

    async def fetch_comparison_slice(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_code: str,
        ads_account_code: str | None,
        date_from: date,
        date_to: date,
        all_target_sp_ids: set[int],
        sp_to_target_indices: Mapping[int, list[int]],
        target_indices: Sequence[int],
        collect_source_maps: bool,
    ) -> AdsSliceReadResult: ...
