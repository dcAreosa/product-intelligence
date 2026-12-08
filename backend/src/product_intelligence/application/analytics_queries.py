import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Literal

from product_intelligence.domain.analytics import (
    ACTIVE_GA4_REPORT_DEFINITION,
    AnalyticsImportRunView,
    AnalyticsNotFoundError,
    AnalyticsPropertyConfig,
    AnalyticsPropertyView,
    AnalyticsQueryRepository,
    AnalyticsValidationError,
    AttributionResolution,
    AttributionStatus,
    Ga4FactRecord,
    Ga4ItemAggregateRow,
    Ga4ItemClassificationConfig,
    Ga4ItemClassificationKind,
    Ga4ItemClassificationResult,
    PropertyLifecycleStatus,
    build_ga4_candidate_index,
    classify_ga4_item_observation,
    lookup_ga4_candidates,
    resolve_ga4_item_identity,
)
from product_intelligence.domain.auth import AnalyticalAuthorizationError, PrincipalContext
from product_intelligence.domain.policies import (
    DEFAULT_MAX_OVERVIEW_DAYS,
    AnalyticalWindowPolicy,
    validate_inclusive_date_window,
)

ProductSortField = Literal[
    "items_viewed",
    "items_added_to_cart",
    "items_purchased",
    "item_revenue",
    "title",
]
SortDirection = Literal["asc", "desc"]


@dataclass(frozen=True, slots=True)
class MetricTotals:
    """Aggregated GA4 item metrics."""

    items_viewed: int
    items_added_to_cart: int
    items_purchased: int
    item_revenue: Decimal


@dataclass(frozen=True, slots=True)
class QualityWarningsSummary:
    """Aggregated GA4 response quality flags across overlapping import runs."""

    data_loss_from_other_row: bool
    subject_to_thresholding: bool
    has_sampling: bool
    data_truncation_reasons: tuple[str, ...]
    zero_purchases_in_window: bool = False
    measurement_notices: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SupplementaryClassificationSummary:
    """Property-scoped supplementary item totals independent of attribution status."""

    configured_rules_count: int
    distinct_item_ids: int
    fact_rows: int
    totals: MetricTotals
    unclassified_unmatched_distinct_item_ids: int
    unclassified_unmatched_fact_rows: int
    unclassified_unmatched_totals: MetricTotals


@dataclass(frozen=True, slots=True)
class AnalyticsSummaryView:
    """Summary KPIs, attribution coverage, and quality warnings for a property/window."""

    property_code: str
    display_name: str
    currency_code: str
    time_zone: str
    date_from: date
    date_to: date
    reported_totals: MetricTotals
    attributed_totals: MetricTotals
    unattributed_totals: MetricTotals
    total_fact_rows: int
    matched_fact_rows: int
    unmatched_fact_rows: int
    ambiguous_fact_rows: int
    invalid_fact_rows: int
    attributed_observation_coverage: float | None
    attributed_view_coverage: float | None
    quality_warnings: QualityWarningsSummary
    ga4_property_id: str | None = None
    lifecycle_status: PropertyLifecycleStatus = "active"
    is_preferred: bool = False
    exact_sku_matched_rows: int = 0
    distinct_item_ids: int = 0
    matched_distinct_item_ids: int = 0
    unmatched_distinct_item_ids: int = 0
    ambiguous_distinct_item_ids: int = 0
    attributed_cart_coverage: float | None = None
    attributed_purchase_coverage: float | None = None
    attributed_revenue_coverage: float | None = None
    supplementary_classification: SupplementaryClassificationSummary | None = None


@dataclass(frozen=True, slots=True)
class ProductPerformanceRow:
    """Canonical-product aggregated GA4 performance row."""

    canonical_product_id: int
    canonical_title: str
    matched_sources: tuple[str, ...]
    matched_skus: tuple[str, ...]
    items_viewed: int
    items_added_to_cart: int
    items_purchased: int
    item_revenue: Decimal
    fact_row_count: int


@dataclass(frozen=True, slots=True)
class ProductPerformancePage:
    """Paginated product performance response."""

    items: tuple[ProductPerformanceRow, ...]
    total: int
    page: int
    page_size: int
    total_pages: int
    currency_code: str


@dataclass(frozen=True, slots=True)
class AttributedItemObservation:
    """Individual GA4 daily fact paired with its deterministic attribution and classification."""

    fact: Ga4FactRecord
    attribution: AttributionResolution
    classification: Ga4ItemClassificationResult = field(
        default_factory=lambda: Ga4ItemClassificationResult(classification="unclassified")
    )


@dataclass(frozen=True, slots=True)
class AttributedItemPage:
    """Paginated attributed item observations."""

    items: tuple[AttributedItemObservation, ...]
    total: int
    page: int
    page_size: int
    total_pages: int
    currency_code: str


@dataclass(frozen=True, slots=True)
class DailyTrendPoint:
    """Daily aggregated reported vs attributed metrics in property-local date."""

    report_date: date
    reported: MetricTotals
    attributed: MetricTotals


@dataclass(frozen=True, slots=True)
class ImportRunsPage:
    """Paginated analytics import history."""

    items: tuple[AnalyticsImportRunView, ...]
    total: int
    page: int
    page_size: int
    total_pages: int


def _validate_window(
    date_from: date,
    date_to: date,
    *,
    max_days: int = DEFAULT_MAX_OVERVIEW_DAYS,
) -> None:
    validate_inclusive_date_window(
        date_from=date_from,
        date_to=date_to,
        max_days=max_days,
        scope_label="GA4 Analytics overview",
        error_cls=AnalyticsValidationError,
    )


@dataclass(slots=True)
class _DailyAccumulator:
    rep_viewed: int = 0
    rep_atc: int = 0
    rep_purchased: int = 0
    rep_revenue: Decimal = Decimal("0.00")
    att_viewed: int = 0
    att_atc: int = 0
    att_purchased: int = 0
    att_revenue: Decimal = Decimal("0.00")


@dataclass(slots=True)
class _ProductAccumulator:
    canonical_title: str
    sources: set[str] = field(default_factory=set[str])
    skus: set[str] = field(default_factory=set[str])
    viewed: int = 0
    atc: int = 0
    purchased: int = 0
    revenue: Decimal = Decimal("0.00")
    count: int = 0


class AnalyticsQueryService:
    """Application service for GA4 analytics aggregation and runtime attribution."""

    def __init__(
        self,
        repository: AnalyticsQueryRepository,
        window_policy: AnalyticalWindowPolicy | None = None,
        default_principal: PrincipalContext | None = None,
        classification_config: Ga4ItemClassificationConfig | None = None,
    ) -> None:
        self._repository = repository
        self._window_policy = window_policy or AnalyticalWindowPolicy()
        self._default_principal = default_principal
        self._classification_config = classification_config or Ga4ItemClassificationConfig.empty()

    def _require_principal(self, principal: PrincipalContext | None) -> PrincipalContext:
        caller = principal if principal is not None else self._default_principal
        if caller is None:
            raise AnalyticalAuthorizationError("Caller PrincipalContext is required.")
        return caller

    async def list_properties(
        self,
        *,
        principal: PrincipalContext | None = None,
    ) -> Sequence[AnalyticsPropertyView]:
        """List configured GA4 properties authorized for caller."""
        caller = self._require_principal(principal)
        props = await self._repository.list_properties()
        if caller.allow_all_scopes:
            return props
        return [p for p in props if caller.allows_ga4_property(p.property_code)]

    async def list_imports(
        self,
        *,
        property_code: str | None = None,
        page: int = 1,
        page_size: int = 20,
        principal: PrincipalContext | None = None,
    ) -> ImportRunsPage:
        """List paginated analytics import runs within caller scope."""
        caller = self._require_principal(principal)
        if property_code is not None:
            caller.require_ga4_property(property_code)
            prop = await self._repository.get_property(property_code)
            if prop is None:
                raise AnalyticsNotFoundError(f"GA4 property '{property_code}' not found.")
        offset = (page - 1) * page_size
        if property_code is None and not caller.allow_all_scopes:
            rows, _ = await self._repository.list_import_runs(
                property_code=None,
                limit=500,
                offset=0,
            )
            scoped = tuple(r for r in rows if caller.allows_ga4_property(r.property_code))
            total = len(scoped)
            total_pages = math.ceil(total / page_size) if total > 0 else 1
            return ImportRunsPage(
                items=scoped[offset : offset + page_size],
                total=total,
                page=page,
                page_size=page_size,
                total_pages=total_pages,
            )
        rows, total = await self._repository.list_import_runs(
            property_code=property_code,
            limit=page_size,
            offset=offset,
        )
        total_pages = math.ceil(total / page_size) if total > 0 else 1
        return ImportRunsPage(
            items=tuple(rows),
            total=total,
            page=page,
            page_size=page_size,
            total_pages=total_pages,
        )

    async def _require_scoped_property(
        self,
        *,
        property_code: str,
        date_from: date,
        date_to: date,
        principal: PrincipalContext | None = None,
    ) -> AnalyticsPropertyConfig:
        caller = self._require_principal(principal)
        caller.require_ga4_property(property_code)
        _validate_window(
            date_from,
            date_to,
            max_days=self._window_policy.max_overview_days,
        )
        prop = await self._repository.get_property(property_code)
        if prop is None:
            raise AnalyticsNotFoundError(f"GA4 property '{property_code}' not found.")
        return prop

    async def _load_item_aggregates_and_attribute(
        self,
        *,
        property_code: str,
        date_from: date,
        date_to: date,
        principal: PrincipalContext | None = None,
    ) -> tuple[AnalyticsPropertyConfig, list[tuple[Ga4ItemAggregateRow, AttributionResolution]]]:
        prop = await self._require_scoped_property(
            property_code=property_code,
            date_from=date_from,
            date_to=date_to,
            principal=principal,
        )
        aggregates = await self._repository.list_item_aggregates_for_window(
            property_code=property_code,
            date_from=date_from,
            date_to=date_to,
            report_definition=ACTIVE_GA4_REPORT_DEFINITION,
        )
        if not aggregates:
            return prop, []

        for agg in aggregates:
            if agg.currency_code != prop.currency_code:
                raise AnalyticsValidationError(
                    f"Incompatible fact currency '{agg.currency_code}' for property "
                    f"'{prop.property_code}' ({prop.currency_code})."
                )
            if agg.report_definition != ACTIVE_GA4_REPORT_DEFINITION:
                raise AnalyticsValidationError(
                    f"Incompatible report_definition '{agg.report_definition}' for active "
                    f"contract '{ACTIVE_GA4_REPORT_DEFINITION}'."
                )

        candidates = await self._repository.list_eligible_catalog_candidates(
            prop.eligible_source_codes
        )
        by_sku, by_ext = build_ga4_candidate_index(candidates)
        resolution_cache: dict[tuple[str, str], AttributionResolution] = {}
        attributed: list[tuple[Ga4ItemAggregateRow, AttributionResolution]] = []
        for agg in aggregates:
            key = (agg.item_id, agg.normalized_item_variant)
            res = resolution_cache.get(key)
            if res is None:
                subset = lookup_ga4_candidates(agg.item_id, by_sku=by_sku, by_ext=by_ext)
                res = resolve_ga4_item_identity(
                    item_id=agg.item_id,
                    item_variant=agg.item_variant,
                    strategy=prop.item_id_strategy,
                    eligible_candidates=subset,
                )
                resolution_cache[key] = res
            attributed.append((agg, res))
        return prop, attributed

    async def _load_and_attribute(
        self,
        *,
        property_code: str,
        date_from: date,
        date_to: date,
        principal: PrincipalContext | None = None,
    ) -> tuple[AnalyticsPropertyConfig, list[AttributedItemObservation]]:
        prop = await self._require_scoped_property(
            property_code=property_code,
            date_from=date_from,
            date_to=date_to,
            principal=principal,
        )

        facts = await self._repository.list_facts_for_window(
            property_code=property_code,
            date_from=date_from,
            date_to=date_to,
            report_definition=ACTIVE_GA4_REPORT_DEFINITION,
        )
        if not facts:
            return prop, []

        for fact in facts:
            if fact.currency_code != prop.currency_code:
                raise AnalyticsValidationError(
                    f"Incompatible fact currency '{fact.currency_code}' for property "
                    f"'{prop.property_code}' ({prop.currency_code})."
                )
            if fact.report_definition != ACTIVE_GA4_REPORT_DEFINITION:
                raise AnalyticsValidationError(
                    f"Incompatible report_definition '{fact.report_definition}' for active "
                    f"contract '{ACTIVE_GA4_REPORT_DEFINITION}'."
                )

        candidates = await self._repository.list_eligible_catalog_candidates(
            prop.eligible_source_codes
        )
        by_sku, by_ext = build_ga4_candidate_index(candidates)
        resolution_cache: dict[tuple[str, str], AttributionResolution] = {}
        classification_cache: dict[tuple[str, str], Ga4ItemClassificationResult] = {}
        attributed: list[AttributedItemObservation] = []
        for fact in facts:
            key = (fact.item_id, fact.normalized_item_variant)
            res = resolution_cache.get(key)
            if res is None:
                subset = lookup_ga4_candidates(fact.item_id, by_sku=by_sku, by_ext=by_ext)
                res = resolve_ga4_item_identity(
                    item_id=fact.item_id,
                    item_variant=fact.item_variant,
                    strategy=prop.item_id_strategy,
                    eligible_candidates=subset,
                )
                resolution_cache[key] = res
            cls_res = classification_cache.get(key)
            if cls_res is None:
                cls_res = classify_ga4_item_observation(
                    property_code=prop.property_code,
                    item_id=fact.item_id,
                    item_variant=fact.item_variant,
                    config=self._classification_config,
                    by_sku=by_sku,
                )
                classification_cache[key] = cls_res
            attributed.append(
                AttributedItemObservation(fact=fact, attribution=res, classification=cls_res)
            )
        return prop, attributed

    async def get_summary(
        self,
        *,
        property_code: str,
        date_from: date,
        date_to: date,
        principal: PrincipalContext | None = None,
    ) -> AnalyticsSummaryView:
        """Compute summary totals, coverage, and data-quality warnings."""
        prop, observations = await self._load_item_aggregates_and_attribute(
            property_code=property_code,
            date_from=date_from,
            date_to=date_to,
            principal=principal,
        )
        quality_rows = await self._repository.list_quality_warnings_for_window(
            property_code=property_code,
            date_from=date_from,
            date_to=date_to,
            report_definition=ACTIVE_GA4_REPORT_DEFINITION,
        )

        rep_v = rep_a = rep_p = 0
        rep_r = Decimal("0.00")
        att_v = att_a = att_p = 0
        att_r = Decimal("0.00")
        unatt_v = unatt_a = unatt_p = 0
        unatt_r = Decimal("0.00")

        total_rows = 0
        matched_rows = 0
        unmatched_rows = 0
        ambiguous_rows = 0
        invalid_rows = 0
        exact_sku_matched_rows = 0
        item_statuses: dict[str, AttributionStatus] = {}
        configured_rules_count = len(
            self._classification_config.rules_for_property(prop.property_code)
        )
        supp_v = supp_a = supp_p = 0
        supp_r = Decimal("0.00")
        supp_rows = 0
        supp_item_ids: set[str] = set()
        uncls_unm_v = uncls_unm_a = uncls_unm_p = 0
        uncls_unm_r = Decimal("0.00")
        uncls_unm_rows = 0
        uncls_unm_item_ids: set[str] = set()
        cls_cache: dict[str, Ga4ItemClassificationKind] = {}

        for agg, res in observations:
            rep_v += agg.items_viewed
            rep_a += agg.items_added_to_cart
            rep_p += agg.items_purchased
            rep_r += agg.item_revenue
            total_rows += agg.observation_rows
            item_statuses.setdefault(agg.item_id, res.status)

            cls_kind = cls_cache.get(agg.item_id)
            if cls_kind is None:
                cls_kind = classify_ga4_item_observation(
                    property_code=prop.property_code,
                    item_id=agg.item_id,
                    item_variant=agg.item_variant,
                    config=self._classification_config,
                ).classification
                cls_cache[agg.item_id] = cls_kind

            if cls_kind == "supplementary_addon":
                supp_v += agg.items_viewed
                supp_a += agg.items_added_to_cart
                supp_p += agg.items_purchased
                supp_r += agg.item_revenue
                supp_rows += agg.observation_rows
                supp_item_ids.add(agg.item_id)

            if res.status == "matched":
                att_v += agg.items_viewed
                att_a += agg.items_added_to_cart
                att_p += agg.items_purchased
                att_r += agg.item_revenue
                matched_rows += agg.observation_rows
                if res.rule == "exact_sku":
                    exact_sku_matched_rows += agg.observation_rows
            else:
                unatt_v += agg.items_viewed
                unatt_a += agg.items_added_to_cart
                unatt_p += agg.items_purchased
                unatt_r += agg.item_revenue
                if res.status == "unmatched":
                    unmatched_rows += agg.observation_rows
                    if cls_kind == "unclassified":
                        uncls_unm_v += agg.items_viewed
                        uncls_unm_a += agg.items_added_to_cart
                        uncls_unm_p += agg.items_purchased
                        uncls_unm_r += agg.item_revenue
                        uncls_unm_rows += agg.observation_rows
                        uncls_unm_item_ids.add(agg.item_id)
                elif res.status == "ambiguous":
                    ambiguous_rows += agg.observation_rows
                elif res.status == "invalid":
                    invalid_rows += agg.observation_rows

        reported = MetricTotals(
            items_viewed=rep_v,
            items_added_to_cart=rep_a,
            items_purchased=rep_p,
            item_revenue=rep_r.quantize(Decimal("0.01")),
        )
        attributed = MetricTotals(
            items_viewed=att_v,
            items_added_to_cart=att_a,
            items_purchased=att_p,
            item_revenue=att_r.quantize(Decimal("0.01")),
        )
        unattributed = MetricTotals(
            items_viewed=unatt_v,
            items_added_to_cart=unatt_a,
            items_purchased=unatt_p,
            item_revenue=unatt_r.quantize(Decimal("0.01")),
        )

        distinct_item_ids = len(item_statuses)
        matched_distinct_item_ids = sum(1 for st in item_statuses.values() if st == "matched")
        unmatched_distinct_item_ids = sum(1 for st in item_statuses.values() if st == "unmatched")
        ambiguous_distinct_item_ids = sum(1 for st in item_statuses.values() if st == "ambiguous")

        obs_coverage = round(matched_rows / total_rows, 4) if total_rows > 0 else None
        view_coverage = (
            round(attributed.items_viewed / reported.items_viewed, 4)
            if reported.items_viewed > 0
            else None
        )
        cart_coverage = (
            round(attributed.items_added_to_cart / reported.items_added_to_cart, 4)
            if reported.items_added_to_cart > 0
            else None
        )
        purchase_coverage = (
            round(attributed.items_purchased / reported.items_purchased, 4)
            if reported.items_purchased > 0
            else None
        )
        revenue_coverage = (
            round(float(attributed.item_revenue / reported.item_revenue), 4)
            if reported.item_revenue > Decimal("0.00")
            else None
        )

        data_loss = any(bool(q.get("dataLossFromOtherRow")) for q in quality_rows)
        thresholding = any(bool(q.get("subjectToThresholding")) for q in quality_rows)
        has_sampling = any(
            isinstance(q.get("samplingMetadatas"), list) and len(q["samplingMetadatas"]) > 0  # type: ignore[arg-type]
            for q in quality_rows
        )
        trunc_reasons: list[str] = []
        for q in quality_rows:
            reasons = q.get("dataTruncationReasons")
            if isinstance(reasons, list):
                for r in reasons:  # type: ignore[reportUnknownVariableType]
                    rs = str(r)  # type: ignore[reportUnknownArgumentType]
                    if rs not in trunc_reasons:
                        trunc_reasons.append(rs)

        zero_purchases = (
            prop.source_kind == "ga4_data_api"
            and reported.items_viewed > 0
            and reported.items_purchased == 0
        )
        notices: list[str] = []
        if prop.lifecycle_status == "legacy":
            id_suffix = f" (ID {prop.ga4_property_id})" if prop.ga4_property_id else ""
            notices.append(
                f"Legacy/historical GA4 property{id_suffix}; preserved for provenance, "
                "not the default store property."
            )
        if prop.source_kind == "synthetic":
            notices.append("Synthetic GA4 dataset — not real customer behavior.")
        elif prop.source_kind == "ga4_data_api":
            if zero_purchases:
                notices.append(
                    "Zero item purchases and zero item revenue recorded on this property in the "
                    "selected window; purchase instrumentation may be absent on this property."
                )
            elif reported.items_purchased > 0:
                notices.append(
                    "Includes verified item purchases and item revenue from GA4; item revenue "
                    "reflects tracked order-item revenue, not settled WooCommerce net revenue "
                    "or profit."
                )

        return AnalyticsSummaryView(
            property_code=prop.property_code,
            display_name=prop.display_name,
            currency_code=prop.currency_code,
            time_zone=prop.time_zone,
            date_from=date_from,
            date_to=date_to,
            reported_totals=reported,
            attributed_totals=attributed,
            unattributed_totals=unattributed,
            total_fact_rows=total_rows,
            matched_fact_rows=matched_rows,
            unmatched_fact_rows=unmatched_rows,
            ambiguous_fact_rows=ambiguous_rows,
            invalid_fact_rows=invalid_rows,
            attributed_observation_coverage=obs_coverage,
            attributed_view_coverage=view_coverage,
            quality_warnings=QualityWarningsSummary(
                data_loss_from_other_row=data_loss,
                subject_to_thresholding=thresholding,
                has_sampling=has_sampling,
                data_truncation_reasons=tuple(trunc_reasons),
                zero_purchases_in_window=zero_purchases,
                measurement_notices=tuple(notices),
            ),
            ga4_property_id=prop.ga4_property_id,
            lifecycle_status=prop.lifecycle_status,
            is_preferred=prop.is_preferred,
            exact_sku_matched_rows=exact_sku_matched_rows,
            distinct_item_ids=distinct_item_ids,
            matched_distinct_item_ids=matched_distinct_item_ids,
            unmatched_distinct_item_ids=unmatched_distinct_item_ids,
            ambiguous_distinct_item_ids=ambiguous_distinct_item_ids,
            attributed_cart_coverage=cart_coverage,
            attributed_purchase_coverage=purchase_coverage,
            attributed_revenue_coverage=revenue_coverage,
            supplementary_classification=SupplementaryClassificationSummary(
                configured_rules_count=configured_rules_count,
                distinct_item_ids=len(supp_item_ids),
                fact_rows=supp_rows,
                totals=MetricTotals(
                    items_viewed=supp_v,
                    items_added_to_cart=supp_a,
                    items_purchased=supp_p,
                    item_revenue=supp_r.quantize(Decimal("0.01")),
                ),
                unclassified_unmatched_distinct_item_ids=len(uncls_unm_item_ids),
                unclassified_unmatched_fact_rows=uncls_unm_rows,
                unclassified_unmatched_totals=MetricTotals(
                    items_viewed=uncls_unm_v,
                    items_added_to_cart=uncls_unm_a,
                    items_purchased=uncls_unm_p,
                    item_revenue=uncls_unm_r.quantize(Decimal("0.01")),
                ),
            ),
        )

    async def list_products(
        self,
        *,
        property_code: str,
        date_from: date,
        date_to: date,
        q: str | None = None,
        sort_by: ProductSortField = "item_revenue",
        sort_dir: SortDirection = "desc",
        page: int = 1,
        page_size: int = 20,
        principal: PrincipalContext | None = None,
    ) -> ProductPerformancePage:
        """Aggregate attributed GA4 metrics by current canonical product."""
        prop, observations = await self._load_item_aggregates_and_attribute(
            property_code=property_code,
            date_from=date_from,
            date_to=date_to,
            principal=principal,
        )

        grouped: dict[int, _ProductAccumulator] = {}
        for agg, res in observations:
            if res.status != "matched" or res.canonical_product_id is None:
                continue
            cid = res.canonical_product_id
            bucket = grouped.get(cid)
            if bucket is None:
                bucket = _ProductAccumulator(
                    canonical_title=res.canonical_title or f"Canonical #{cid}",
                )
                grouped[cid] = bucket
            if res.source_code:
                bucket.sources.add(res.source_code)
            if res.sku:
                bucket.skus.add(res.sku)
            bucket.viewed += agg.items_viewed
            bucket.atc += agg.items_added_to_cart
            bucket.purchased += agg.items_purchased
            bucket.revenue += agg.item_revenue
            bucket.count += agg.observation_rows

        rows: list[ProductPerformanceRow] = [
            ProductPerformanceRow(
                canonical_product_id=cid,
                canonical_title=bucket.canonical_title,
                matched_sources=tuple(sorted(bucket.sources)),
                matched_skus=tuple(sorted(bucket.skus)),
                items_viewed=bucket.viewed,
                items_added_to_cart=bucket.atc,
                items_purchased=bucket.purchased,
                item_revenue=bucket.revenue.quantize(Decimal("0.01")),
                fact_row_count=bucket.count,
            )
            for cid, bucket in grouped.items()
        ]

        if q and q.strip():
            term = q.strip().lower()
            rows = [
                r
                for r in rows
                if term in r.canonical_title.lower()
                or any(term in sku.lower() for sku in r.matched_skus)
                or any(term in src.lower() for src in r.matched_sources)
            ]

        reverse = sort_dir == "desc"

        def _sort_key(r: ProductPerformanceRow) -> tuple[object, int]:
            if sort_by == "title":
                return (r.canonical_title.lower(), r.canonical_product_id)
            if sort_by == "items_viewed":
                return (r.items_viewed, r.canonical_product_id)
            if sort_by == "items_added_to_cart":
                return (r.items_added_to_cart, r.canonical_product_id)
            if sort_by == "items_purchased":
                return (r.items_purchased, r.canonical_product_id)
            return (r.item_revenue, r.canonical_product_id)

        rows.sort(key=_sort_key, reverse=reverse)
        total = len(rows)
        total_pages = math.ceil(total / page_size) if total > 0 else 1
        start = (page - 1) * page_size
        return ProductPerformancePage(
            items=tuple(rows[start : start + page_size]),
            total=total,
            page=page,
            page_size=page_size,
            total_pages=total_pages,
            currency_code=prop.currency_code,
        )

    async def list_items(
        self,
        *,
        property_code: str,
        date_from: date,
        date_to: date,
        status: AttributionStatus | None = None,
        classification: Ga4ItemClassificationKind | None = None,
        item_id: str | None = None,
        report_date: date | None = None,
        page: int = 1,
        page_size: int = 20,
        principal: PrincipalContext | None = None,
    ) -> AttributedItemPage:
        """List individual GA4 observations with attribution status and explanation."""
        if status is None and classification is None:
            prop = await self._require_scoped_property(
                property_code=property_code,
                date_from=date_from,
                date_to=date_to,
                principal=principal,
            )
            start = (page - 1) * page_size
            page_facts, total = await self._repository.list_facts_page_for_window(
                property_code=property_code,
                date_from=date_from,
                date_to=date_to,
                report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                item_id_contains=item_id,
                report_date=report_date,
                limit=page_size,
                offset=start,
            )
            total_pages = math.ceil(total / page_size) if total > 0 else 1
            if not page_facts:
                return AttributedItemPage(
                    items=(),
                    total=total,
                    page=page,
                    page_size=page_size,
                    total_pages=total_pages,
                    currency_code=prop.currency_code,
                )
            for fact in page_facts:
                if fact.currency_code != prop.currency_code:
                    raise AnalyticsValidationError(
                        f"Incompatible fact currency '{fact.currency_code}' for property "
                        f"'{prop.property_code}' ({prop.currency_code})."
                    )
                if fact.report_definition != ACTIVE_GA4_REPORT_DEFINITION:
                    raise AnalyticsValidationError(
                        f"Incompatible report_definition '{fact.report_definition}' for active "
                        f"contract '{ACTIVE_GA4_REPORT_DEFINITION}'."
                    )
            candidates = await self._repository.list_eligible_catalog_candidates(
                prop.eligible_source_codes
            )
            by_sku, by_ext = build_ga4_candidate_index(candidates)
            resolution_cache: dict[tuple[str, str], AttributionResolution] = {}
            classification_cache: dict[tuple[str, str], Ga4ItemClassificationResult] = {}
            attributed_page: list[AttributedItemObservation] = []
            for fact in page_facts:
                key = (fact.item_id, fact.normalized_item_variant)
                res = resolution_cache.get(key)
                if res is None:
                    subset = lookup_ga4_candidates(fact.item_id, by_sku=by_sku, by_ext=by_ext)
                    res = resolve_ga4_item_identity(
                        item_id=fact.item_id,
                        item_variant=fact.item_variant,
                        strategy=prop.item_id_strategy,
                        eligible_candidates=subset,
                    )
                    resolution_cache[key] = res
                cls_res = classification_cache.get(key)
                if cls_res is None:
                    cls_res = classify_ga4_item_observation(
                        property_code=prop.property_code,
                        item_id=fact.item_id,
                        item_variant=fact.item_variant,
                        config=self._classification_config,
                        by_sku=by_sku,
                    )
                    classification_cache[key] = cls_res
                attributed_page.append(
                    AttributedItemObservation(fact=fact, attribution=res, classification=cls_res)
                )
            return AttributedItemPage(
                items=tuple(attributed_page),
                total=total,
                page=page,
                page_size=page_size,
                total_pages=total_pages,
                currency_code=prop.currency_code,
            )

        prop, observations = await self._load_and_attribute(
            property_code=property_code,
            date_from=date_from,
            date_to=date_to,
            principal=principal,
        )
        filtered = observations
        if status is not None:
            filtered = [o for o in filtered if o.attribution.status == status]
        if classification is not None:
            filtered = [o for o in filtered if o.classification.classification == classification]
        if item_id and item_id.strip():
            term = item_id.strip().lower()
            filtered = [o for o in filtered if term in o.fact.item_id.lower()]
        if report_date is not None:
            filtered = [o for o in filtered if o.fact.report_date == report_date]

        filtered.sort(
            key=lambda o: (
                -o.fact.report_date.toordinal(),
                o.fact.item_id,
                o.fact.normalized_item_variant,
                o.fact.id,
            )
        )
        total = len(filtered)
        total_pages = math.ceil(total / page_size) if total > 0 else 1
        start = (page - 1) * page_size
        return AttributedItemPage(
            items=tuple(filtered[start : start + page_size]),
            total=total,
            page=page,
            page_size=page_size,
            total_pages=total_pages,
            currency_code=prop.currency_code,
        )

    async def list_daily(
        self,
        *,
        property_code: str,
        date_from: date,
        date_to: date,
        principal: PrincipalContext | None = None,
    ) -> tuple[str, list[DailyTrendPoint]]:
        """Aggregate reported and attributed metrics by property-local date."""
        prop = await self._require_scoped_property(
            property_code=property_code,
            date_from=date_from,
            date_to=date_to,
            principal=principal,
        )
        daily_rows = await self._repository.list_daily_item_aggregates_for_window(
            property_code=property_code,
            date_from=date_from,
            date_to=date_to,
            report_definition=ACTIVE_GA4_REPORT_DEFINITION,
        )
        if not daily_rows:
            return prop.currency_code, []

        candidates = await self._repository.list_eligible_catalog_candidates(
            prop.eligible_source_codes
        )
        by_sku, by_ext = build_ga4_candidate_index(candidates)
        matched_cache: dict[tuple[str, str], bool] = {}

        by_date: dict[date, _DailyAccumulator] = {}
        for row in daily_rows:
            if row.currency_code != prop.currency_code:
                raise AnalyticsValidationError(
                    f"Incompatible fact currency '{row.currency_code}' for property "
                    f"'{prop.property_code}' ({prop.currency_code})."
                )
            if row.report_definition != ACTIVE_GA4_REPORT_DEFINITION:
                raise AnalyticsValidationError(
                    f"Incompatible report_definition '{row.report_definition}' for active "
                    f"contract '{ACTIVE_GA4_REPORT_DEFINITION}'."
                )
            key = (row.item_id, row.normalized_item_variant)
            is_matched = matched_cache.get(key)
            if is_matched is None:
                subset = lookup_ga4_candidates(row.item_id, by_sku=by_sku, by_ext=by_ext)
                res = resolve_ga4_item_identity(
                    item_id=row.item_id,
                    item_variant=row.item_variant,
                    strategy=prop.item_id_strategy,
                    eligible_candidates=subset,
                )
                is_matched = res.status == "matched"
                matched_cache[key] = is_matched

            bucket = by_date.get(row.report_date)
            if bucket is None:
                bucket = _DailyAccumulator()
                by_date[row.report_date] = bucket
            bucket.rep_viewed += row.items_viewed
            bucket.rep_atc += row.items_added_to_cart
            bucket.rep_purchased += row.items_purchased
            bucket.rep_revenue += row.item_revenue
            if is_matched:
                bucket.att_viewed += row.items_viewed
                bucket.att_atc += row.items_added_to_cart
                bucket.att_purchased += row.items_purchased
                bucket.att_revenue += row.item_revenue

        points: list[DailyTrendPoint] = []
        for day in sorted(by_date):
            b = by_date[day]
            points.append(
                DailyTrendPoint(
                    report_date=day,
                    reported=MetricTotals(
                        items_viewed=b.rep_viewed,
                        items_added_to_cart=b.rep_atc,
                        items_purchased=b.rep_purchased,
                        item_revenue=b.rep_revenue.quantize(Decimal("0.01")),
                    ),
                    attributed=MetricTotals(
                        items_viewed=b.att_viewed,
                        items_added_to_cart=b.att_atc,
                        items_purchased=b.att_purchased,
                        item_revenue=b.att_revenue.quantize(Decimal("0.01")),
                    ),
                )
            )
        return prop.currency_code, points
