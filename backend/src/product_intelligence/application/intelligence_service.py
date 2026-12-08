"""Application service for Unified Product Intelligence queries."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import date
from typing import Literal

from product_intelligence.application.intelligence_coordinator import (
    UnifiedIntelligenceCoordinator,
)
from product_intelligence.domain.auth import AnalyticalAuthorizationError, PrincipalContext
from product_intelligence.domain.comparison import METRIC_REGISTRY, METRIC_REGISTRY_BY_ID
from product_intelligence.domain.explorer_filters import (
    VALID_ASSORTMENT_SCOPES,
    AssortmentScope,
    ExplorerMetricFilter,
    parse_and_validate_explorer_filters,
)
from product_intelligence.domain.gsc import GscValidationError
from product_intelligence.domain.intelligence import (
    CohortComparisonResult,
    CohortFilterCriteria,
    CohortKind,
    ComparisonProductTarget,
    IntelligenceContext,
    IntelligenceQueryRepository,
    PeriodComparisonResult,
    ProductComparisonResult,
    UnifiedProductDetail,
    UnifiedProductListPage,
    UnifiedProductPerformance,
)
from product_intelligence.domain.intelligence_ports import (
    AdsIntelligenceReader,
    AnalyticalReadScopeProvider,
    CatalogIntelligenceReader,
    Ga4IntelligenceReader,
    GscIntelligenceReader,
)
from product_intelligence.domain.policies import (
    AnalyticalWindowPolicy,
    validate_inclusive_date_window,
)

IntelligenceSortField = Literal[
    "gsc_clicks",
    "gsc_impressions",
    "gsc_ctr",
    "gsc_position",
    "ga4_items_viewed",
    "ga4_items_added_to_cart",
    "ga4_items_purchased",
    "ga4_item_revenue",
    "ads_impressions",
    "ads_cost",
    "ads_clicks",
    "ads_conversions",
    "ads_conversion_value",
    "ads_roas",
    "ads_cpc",
    "ads_ctr",
    "stock_quantity",
    "title",
    "price",
]
SortDirection = Literal["asc", "desc"]


class UnifiedIntelligenceService:
    """Orchestrates unified product explorer, detail, and cross-source performance queries."""

    def __init__(
        self,
        repository: IntelligenceQueryRepository,
        window_policy: AnalyticalWindowPolicy | None = None,
        default_principal: PrincipalContext | None = None,
    ) -> None:
        self._repository = repository
        self._window_policy = window_policy or AnalyticalWindowPolicy()
        self._default_principal = default_principal

    @classmethod
    def from_readers(
        cls,
        *,
        read_scope: AnalyticalReadScopeProvider,
        catalog_reader: CatalogIntelligenceReader,
        gsc_reader: GscIntelligenceReader,
        ga4_reader: Ga4IntelligenceReader,
        ads_reader: AdsIntelligenceReader,
        window_policy: AnalyticalWindowPolicy | None = None,
        default_principal: PrincipalContext | None = None,
    ) -> UnifiedIntelligenceService:
        """Construct the service directly from source-specific read boundary ports."""
        return cls(
            repository=UnifiedIntelligenceCoordinator(
                read_scope=read_scope,
                catalog_reader=catalog_reader,
                gsc_reader=gsc_reader,
                ga4_reader=ga4_reader,
                ads_reader=ads_reader,
            ),
            window_policy=window_policy,
            default_principal=default_principal,
        )

    def _require_principal(self, principal: PrincipalContext | None) -> PrincipalContext:
        caller = principal if principal is not None else self._default_principal
        if caller is None:
            raise AnalyticalAuthorizationError("Caller PrincipalContext is required.")
        return caller

    async def _resolve_and_authorize_scope(
        self,
        *,
        caller: PrincipalContext,
        source_code: str,
        gsc_property_code: str | None,
        ga4_property_code: str | None,
        ads_account_code: str | None,
    ) -> tuple[str | None, str | None, str | None]:
        caller.require_source(source_code)
        if gsc_property_code is not None:
            caller.require_gsc_property(gsc_property_code)
        if ga4_property_code is not None:
            caller.require_ga4_property(ga4_property_code)
        if ads_account_code is not None:
            caller.require_ads_account(ads_account_code)
        if caller.allow_all_scopes or (
            gsc_property_code is not None
            and ga4_property_code is not None
            and ads_account_code is not None
        ):
            return gsc_property_code, ga4_property_code, ads_account_code

        ctx = await self._repository.get_context(source_code=source_code)
        resolved_gsc = gsc_property_code
        if resolved_gsc is None and ctx.gsc_properties:
            allowed = next(
                (
                    p.property_code
                    for p in ctx.gsc_properties
                    if caller.allows_gsc_property(p.property_code)
                ),
                None,
            )
            if allowed is None:
                raise AnalyticalAuthorizationError(
                    f"Principal '{caller.principal_id}' has no authorized GSC property for "
                    f"source '{source_code}'."
                )
            resolved_gsc = allowed

        resolved_ga4 = ga4_property_code
        if resolved_ga4 is None and ctx.ga4_properties:
            allowed = next(
                (
                    p.property_code
                    for p in ctx.ga4_properties
                    if caller.allows_ga4_property(p.property_code)
                ),
                None,
            )
            if allowed is None:
                raise AnalyticalAuthorizationError(
                    f"Principal '{caller.principal_id}' has no authorized GA4 property for "
                    f"source '{source_code}'."
                )
            resolved_ga4 = allowed

        resolved_ads = ads_account_code
        if resolved_ads is None and ctx.ads_accounts:
            allowed = next(
                (
                    a.property_code
                    for a in ctx.ads_accounts
                    if caller.allows_ads_account(a.property_code)
                ),
                None,
            )
            if allowed is None:
                raise AnalyticalAuthorizationError(
                    f"Principal '{caller.principal_id}' has no authorized Google Ads account for "
                    f"source '{source_code}'."
                )
            resolved_ads = allowed

        return resolved_gsc, resolved_ga4, resolved_ads

    async def get_context(
        self,
        *,
        source_code: str | None = None,
        principal: PrincipalContext | None = None,
    ) -> IntelligenceContext:
        """Return selectable catalog sources, compatible GSC/GA4/Ads accounts, and categories."""
        caller = self._require_principal(principal)
        if source_code is not None:
            caller.require_source(source_code)
        ctx = await self._repository.get_context(source_code=source_code)
        if caller.allow_all_scopes:
            return ctx
        allowed_sources = tuple(s for s in ctx.sources if caller.allows_source(s.code))
        if source_code is None:
            if not allowed_sources:
                return IntelligenceContext(
                    sources=(),
                    gsc_properties=(),
                    ga4_properties=(),
                    categories=(),
                    category_options=(),
                    ads_accounts=(),
                )
            ctx = await self._repository.get_context(source_code=allowed_sources[0].code)
            allowed_sources = tuple(s for s in ctx.sources if caller.allows_source(s.code))
        return replace(
            ctx,
            sources=allowed_sources,
            gsc_properties=tuple(
                p for p in ctx.gsc_properties if caller.allows_gsc_property(p.property_code)
            ),
            ga4_properties=tuple(
                p for p in ctx.ga4_properties if caller.allows_ga4_property(p.property_code)
            ),
            ads_accounts=tuple(
                a for a in ctx.ads_accounts if caller.allows_ads_account(a.property_code)
            ),
        )

    async def list_products(
        self,
        *,
        source_code: str,
        gsc_property_code: str | None = None,
        ga4_property_code: str | None = None,
        ads_account_code: str | None = None,
        date_from: date,
        date_to: date,
        q: str | None = None,
        category: str | None = None,
        external_category_id: str | None = None,
        status: str | None = None,
        stock_status: str | None = None,
        assortment_scope: AssortmentScope = "all_catalogue",
        metric_filters: Sequence[str] | Sequence[ExplorerMetricFilter] | None = None,
        sort_by: IntelligenceSortField = "gsc_clicks",
        sort_dir: SortDirection = "desc",
        page: int = 1,
        page_size: int = 25,
        principal: PrincipalContext | None = None,
    ) -> UnifiedProductListPage:
        """Return paginated unified product explorer rows with explicit availability states."""
        caller = self._require_principal(principal)
        validate_inclusive_date_window(
            date_from=date_from,
            date_to=date_to,
            max_days=self._window_policy.max_overview_days,
            scope_label="Product Explorer",
            error_cls=GscValidationError,
        )
        if page < 1 or page_size < 1 or page_size > 100:
            raise GscValidationError("Invalid pagination parameters.")
        if assortment_scope not in VALID_ASSORTMENT_SCOPES:
            raise GscValidationError(
                f"Unsupported assortment_scope '{assortment_scope}'. "
                "Expected one of: all_catalogue, in_stock_now, observed_in_period."
            )
        validated_filters = parse_and_validate_explorer_filters(metric_filters)
        resolved_gsc, resolved_ga4, resolved_ads = await self._resolve_and_authorize_scope(
            caller=caller,
            source_code=source_code,
            gsc_property_code=gsc_property_code,
            ga4_property_code=ga4_property_code,
            ads_account_code=ads_account_code,
        )
        return await self._repository.list_products(
            source_code=source_code,
            gsc_property_code=resolved_gsc,
            ga4_property_code=resolved_ga4,
            ads_account_code=resolved_ads,
            date_from=date_from,
            date_to=date_to,
            q=q,
            category=category,
            external_category_id=external_category_id,
            status=status,
            stock_status=stock_status,
            assortment_scope=assortment_scope,
            metric_filters=validated_filters,
            sort_by=sort_by,
            sort_dir=sort_dir,
            page=page,
            page_size=page_size,
        )

    async def get_product_detail(
        self,
        *,
        canonical_product_id: int,
        source_code: str,
        principal: PrincipalContext | None = None,
    ) -> UnifiedProductDetail:
        """Return verified canonical/source product identity, attributes, and localized URLs."""
        caller = self._require_principal(principal)
        caller.require_source(source_code)
        detail = await self._repository.get_product_detail(
            canonical_product_id=canonical_product_id,
            source_code=source_code,
        )
        if caller.allow_all_scopes:
            return detail
        return replace(
            detail,
            confirmed_members=tuple(
                m for m in detail.confirmed_members if caller.allows_source(m.source_code)
            ),
        )

    async def get_product_performance(
        self,
        *,
        canonical_product_id: int,
        source_code: str,
        source_product_id: int | None = None,
        gsc_property_code: str | None = None,
        ga4_property_code: str | None = None,
        ads_account_code: str | None = None,
        date_from: date,
        date_to: date,
        principal: PrincipalContext | None = None,
    ) -> UnifiedProductPerformance:
        """Return GSC, compatible GA4, and Ads performance for the selected product scope."""
        caller = self._require_principal(principal)
        validate_inclusive_date_window(
            date_from=date_from,
            date_to=date_to,
            max_days=self._window_policy.max_comparison_days,
            scope_label="Product performance",
            error_cls=GscValidationError,
        )
        resolved_gsc, resolved_ga4, resolved_ads = await self._resolve_and_authorize_scope(
            caller=caller,
            source_code=source_code,
            gsc_property_code=gsc_property_code,
            ga4_property_code=ga4_property_code,
            ads_account_code=ads_account_code,
        )
        return await self._repository.get_product_performance(
            canonical_product_id=canonical_product_id,
            source_code=source_code,
            source_product_id=source_product_id,
            gsc_property_code=resolved_gsc,
            ga4_property_code=resolved_ga4,
            ads_account_code=resolved_ads,
            date_from=date_from,
            date_to=date_to,
        )

    async def compare_products(
        self,
        *,
        source_code: str,
        targets: tuple[ComparisonProductTarget, ...],
        gsc_property_code: str | None = None,
        ga4_property_code: str | None = None,
        ads_account_code: str | None = None,
        date_from: date,
        date_to: date,
        metric_ids: tuple[str, ...] | None = None,
        include_previous_period: bool = False,
        principal: PrincipalContext | None = None,
    ) -> ProductComparisonResult:
        """Compare 2-5 verified products within one source store across selected metrics."""
        caller = self._require_principal(principal)
        validate_inclusive_date_window(
            date_from=date_from,
            date_to=date_to,
            max_days=self._window_policy.max_comparison_days,
            scope_label="Product comparison",
            error_cls=GscValidationError,
        )
        if len(targets) < 2 or len(targets) > 5:
            raise GscValidationError(
                f"Product comparison requires between 2 and 5 products (got {len(targets)})."
            )
        _validate_unique_targets(targets)
        resolved_metrics = _validate_metric_ids(metric_ids)
        resolved_gsc, resolved_ga4, resolved_ads = await self._resolve_and_authorize_scope(
            caller=caller,
            source_code=source_code,
            gsc_property_code=gsc_property_code,
            ga4_property_code=ga4_property_code,
            ads_account_code=ads_account_code,
        )
        return await self._repository.compare_products(
            source_code=source_code,
            targets=targets,
            gsc_property_code=resolved_gsc,
            ga4_property_code=resolved_ga4,
            ads_account_code=resolved_ads,
            date_from=date_from,
            date_to=date_to,
            metric_ids=resolved_metrics,
            include_previous_period=include_previous_period,
        )

    async def compare_periods(
        self,
        *,
        source_code: str,
        targets: tuple[ComparisonProductTarget, ...],
        gsc_property_code: str | None = None,
        ga4_property_code: str | None = None,
        ads_account_code: str | None = None,
        date_from: date,
        date_to: date,
        metric_ids: tuple[str, ...] | None = None,
        principal: PrincipalContext | None = None,
    ) -> PeriodComparisonResult:
        """Compare current vs equal-length previous period for 1-5 verified products."""
        caller = self._require_principal(principal)
        validate_inclusive_date_window(
            date_from=date_from,
            date_to=date_to,
            max_days=self._window_policy.max_comparison_days,
            scope_label="Period comparison",
            error_cls=GscValidationError,
        )
        if len(targets) < 1 or len(targets) > 5:
            raise GscValidationError(
                f"Period comparison requires between 1 and 5 products (got {len(targets)})."
            )
        _validate_unique_targets(targets)
        resolved_metrics = _validate_metric_ids(metric_ids)
        resolved_gsc, resolved_ga4, resolved_ads = await self._resolve_and_authorize_scope(
            caller=caller,
            source_code=source_code,
            gsc_property_code=gsc_property_code,
            ga4_property_code=ga4_property_code,
            ads_account_code=ads_account_code,
        )
        return await self._repository.compare_periods(
            source_code=source_code,
            targets=targets,
            gsc_property_code=resolved_gsc,
            ga4_property_code=resolved_ga4,
            ads_account_code=resolved_ads,
            date_from=date_from,
            date_to=date_to,
            metric_ids=resolved_metrics,
        )

    async def compare_cohort(
        self,
        *,
        source_code: str,
        target: ComparisonProductTarget,
        cohort_type: CohortKind,
        cohort_targets: tuple[ComparisonProductTarget, ...] = (),
        filters: CohortFilterCriteria | None = None,
        exclude_target: bool = True,
        gsc_property_code: str | None = None,
        ga4_property_code: str | None = None,
        ads_account_code: str | None = None,
        date_from: date,
        date_to: date,
        metric_ids: tuple[str, ...] | None = None,
        principal: PrincipalContext | None = None,
    ) -> CohortComparisonResult:
        """Compare one product against an explicit peer cohort and return valid benchmarks."""
        caller = self._require_principal(principal)
        validate_inclusive_date_window(
            date_from=date_from,
            date_to=date_to,
            max_days=self._window_policy.max_cohort_days,
            scope_label="Cohort comparison",
            error_cls=GscValidationError,
        )
        applied_filters = filters or CohortFilterCriteria()
        if (
            applied_filters.min_price is not None
            and applied_filters.max_price is not None
            and applied_filters.min_price > applied_filters.max_price
        ):
            raise GscValidationError(
                f"min_price ({applied_filters.min_price}) must be <= "
                f"max_price ({applied_filters.max_price})."
            )
        if cohort_type == "explicit_products":
            if len(cohort_targets) == 0:
                raise GscValidationError(
                    "cohort_type='explicit_products' requires at least 1 peer product in "
                    "cohort_targets."
                )
            if len(cohort_targets) > 100:
                raise GscValidationError(
                    "cohort_type='explicit_products' accepts at most 100 explicit peer targets."
                )
            _validate_unique_targets(cohort_targets)
        resolved_metrics = _validate_metric_ids(metric_ids)
        resolved_gsc, resolved_ga4, resolved_ads = await self._resolve_and_authorize_scope(
            caller=caller,
            source_code=source_code,
            gsc_property_code=gsc_property_code,
            ga4_property_code=ga4_property_code,
            ads_account_code=ads_account_code,
        )
        return await self._repository.compare_cohort(
            source_code=source_code,
            target=target,
            cohort_type=cohort_type,
            cohort_targets=cohort_targets,
            filters=applied_filters,
            exclude_target=exclude_target,
            gsc_property_code=resolved_gsc,
            ga4_property_code=resolved_ga4,
            ads_account_code=resolved_ads,
            date_from=date_from,
            date_to=date_to,
            metric_ids=resolved_metrics,
        )


def _validate_unique_targets(targets: tuple[ComparisonProductTarget, ...]) -> None:
    seen: set[tuple[int, int | None]] = set()
    for t in targets:
        key = (t.canonical_product_id, t.source_product_id)
        if key in seen:
            raise GscValidationError(
                f"Duplicate product target ({t.canonical_product_id}, {t.source_product_id}) "
                "is not allowed."
            )
        seen.add(key)


def _validate_metric_ids(metric_ids: tuple[str, ...] | None) -> tuple[str, ...]:
    if metric_ids is None:
        return tuple(entry.metric_id for entry in METRIC_REGISTRY)
    if len(metric_ids) == 0:
        raise GscValidationError("At least one comparison metric_id must be selected.")
    deduped: list[str] = []
    seen: set[str] = set()
    for m_id in metric_ids:
        if m_id not in METRIC_REGISTRY_BY_ID:
            raise GscValidationError(f"Unsupported comparison metric_id '{m_id}'.")
        if m_id not in seen:
            deduped.append(m_id)
            seen.add(m_id)
    return tuple(deduped)
