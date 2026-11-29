"""Unit tests for application-layer intelligence coordination and layer boundaries."""

from __future__ import annotations

import ast
from collections.abc import AsyncGenerator, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from product_intelligence.application.intelligence_service import UnifiedIntelligenceService
from product_intelligence.domain.auth import PrincipalContext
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
from product_intelligence.domain.intelligence_ports import (
    AdsDetailReadResult,
    AdsIntelligenceReader,
    AdsSliceReadResult,
    AdsSourceAggregation,
    AnalyticalReadContext,
    AnalyticalReadScopeProvider,
    CatalogIntelligenceReader,
    CohortResolvedContext,
    ExplorerCatalogProduct,
    Ga4DetailReadResult,
    Ga4IntelligenceReader,
    Ga4SliceReadResult,
    Ga4SourceAggregation,
    GscDetailReadResult,
    GscIntelligenceReader,
    GscSliceReadResult,
    GscSourceAggregation,
    ProductPerformanceScope,
    ResolvedComparisonTarget,
    SourceSystemInfo,
)
from product_intelligence.domain.quality import (
    AdsQualityStats,
    Ga4QualityStats,
    GscQualityStats,
    SourceFreshnessInput,
)

_TS = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)


def _avail(code: str | None, state: str = "matched_available") -> SourceAvailabilityStatus:
    return SourceAvailabilityStatus(
        state=state,  # type: ignore[arg-type]
        source_kind="real" if code else None,
        property_code=code,
        last_import_at=_TS if code else None,
        last_import_status="succeeded" if code else None,
        latest_data_date=date(2026, 11, 20) if code else None,
        note="ok",
    )


class _FakeReadCtx:
    def __init__(self, session_idx: int) -> None:
        self.session_idx = session_idx


class _FakeReadScope(AnalyticalReadScopeProvider):
    def __init__(self) -> None:
        self.entered_count = 0

    @asynccontextmanager
    async def open_readonly(self) -> AsyncGenerator[AnalyticalReadContext]:
        self.entered_count += 1
        yield _FakeReadCtx(self.entered_count)


class _FakeCatalogReader(CatalogIntelligenceReader):
    async def load_context_sources_and_categories(
        self, ctx: AnalyticalReadContext, *, source_code: str | None
    ) -> tuple[tuple[IntelligenceSourceOption, ...], tuple[str, ...], tuple[CategoryOption, ...]]:
        return (
            (IntelligenceSourceOption("zoca_woocommerce", "Zoca", "woocommerce", 2, _TS),),
            ("Tablets",),
            (CategoryOption("3110", "Tablets", "tablets", 2, True),),
        )

    async def load_source_system(
        self, ctx: AnalyticalReadContext, *, source_code: str
    ) -> SourceSystemInfo:
        return SourceSystemInfo(id=1, code=source_code, name="Zoca", source_type="woocommerce")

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
    ) -> tuple[ExplorerCatalogProduct, ...]:
        return (
            ExplorerCatalogProduct(
                sp_id=101,
                canonical_product_id=10,
                canonical_title="Product A",
                canonical_slug="product-a",
                external_id="1001",
                sku="SKU-A",
                category_name="Tablets",
                status="publish",
                stock_status="instock",
                stock_quantity=4,
                price_amount=Decimal("200.00"),
                currency="EUR",
                permalink="https://zoca.es/product-a/",
                last_seen_at=_TS,
                source_modified_at=_TS,
            ),
            ExplorerCatalogProduct(
                sp_id=102,
                canonical_product_id=20,
                canonical_title="Product B",
                canonical_slug="product-b",
                external_id="1002",
                sku="SKU-B",
                category_name="Tablets",
                status="publish",
                stock_status="instock",
                stock_quantity=2,
                price_amount=Decimal("100.00"),
                currency="EUR",
                permalink="https://zoca.es/product-b/",
                last_seen_at=_TS,
                source_modified_at=_TS,
            ),
        )

    async def load_canonical_member_counts(
        self, ctx: AnalyticalReadContext, *, canonical_ids: Sequence[int]
    ) -> dict[int, int]:
        return {cid: 1 for cid in canonical_ids}

    async def get_product_detail(
        self, ctx: AnalyticalReadContext, *, canonical_product_id: int, source_code: str
    ) -> UnifiedProductDetail:
        raise NotImplementedError

    async def resolve_product_performance_scope(
        self,
        ctx: AnalyticalReadContext,
        *,
        canonical_product_id: int,
        source_code: str,
        source_product_id: int | None,
    ) -> ProductPerformanceScope:
        raise NotImplementedError

    async def resolve_comparison_targets(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_code: str,
        targets: tuple[ComparisonProductTarget, ...],
    ) -> tuple[SourceSystemInfo, tuple[ResolvedComparisonTarget, ...]]:
        src = SourceSystemInfo(id=1, code=source_code, name="Zoca", source_type="woocommerce")
        resolved = tuple(
            ResolvedComparisonTarget(
                target_idx=idx,
                canonical_product_id=t.canonical_product_id,
                canonical_title=f"Product {t.canonical_product_id}",
                canonical_slug=f"product-{t.canonical_product_id}",
                confirmed_member_count=1,
                source_code=source_code,
                source_name="Zoca",
                source_product_id=t.source_product_id,
                representative_sp_id=100 + idx,
                scope_kind="source_product",
                target_sp_ids=frozenset({100 + idx}),
                external_id=str(1000 + idx),
                sku=f"SKU-{idx}",
                category_name="Tablets",
                status="publish",
                stock_status="instock",
                stock_quantity=5,
                price_amount=Decimal("150.00"),
                regular_price_amount=Decimal("150.00"),
                sale_price_amount=None,
                currency="EUR",
                permalink=f"https://zoca.es/p-{idx}/",
                source_modified_at=_TS,
                last_seen_at=_TS,
                localized_url_count=1,
                genuine_translation_languages=("es",),
                fallback_only_languages=(),
            )
            for idx, t in enumerate(targets)
        )
        return src, resolved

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
    ) -> CohortResolvedContext:
        return CohortResolvedContext(
            selected_category="Tablets",
            selected_external_category_id="3110",
            selected_category_slug="tablets",
            selected_category_is_authoritative_id=True,
            target_available_categories=("Tablets",),
            target_available_category_options=(
                CategoryOption("3110", "Tablets", "tablets", 2, True),
            ),
            eligible_before_exclusion=2,
            target_excluded=exclude_target,
            deduplicated_members_removed=0,
            peers=(
                CohortPeerInput(
                    canonical_product_id=20,
                    currency="EUR",
                    stock_status="instock",
                    price_amount=Decimal("100.00"),
                    stock_quantity=2,
                    source_product_ids=frozenset({102}),
                ),
            ),
        )

    async def load_source_freshness_meta(
        self, ctx: AnalyticalReadContext, *, source_system_id: int, default_currency: str
    ) -> SourceFreshnessInput:
        return SourceFreshnessInput(
            catalog_last_import_at=_TS,
            catalog_latest_source_modified_at=_TS,
            catalog_last_run_mode="complete",
            catalog_complete_scan=True,
            catalog_currency=default_currency,
            localization_snapshot_id=None,
            localization_snapshot_mode=None,
            localization_last_sync_at=None,
            localization_primary_validated=None,
        )


class _FakeGscReader(GscIntelligenceReader):
    def __init__(self) -> None:
        self.slice_session_ids: list[int] = []

    async def list_property_options(
        self, ctx: AnalyticalReadContext, *, source_code: str | None
    ) -> tuple[IntelligencePropertyOption, ...]:
        return (IntelligencePropertyOption("zoca-gsc", "Zoca GSC", "real", ("zoca_woocommerce",)),)

    async def aggregate_for_source(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_code: str,
        gsc_property_code: str | None,
        date_from: date,
        date_to: date,
    ) -> GscSourceAggregation:
        return GscSourceAggregation(
            availability=_avail("zoca-gsc"),
            by_sp={
                101: GscSpAgg(clicks=5, impressions=100, pos_sum=Decimal("400")),
                102: GscSpAgg(clicks=15, impressions=300, pos_sum=Decimal("600")),
            },
            quality_stats=GscQualityStats(pagination_complete=True, data_state="final"),
        )

    async def get_product_detail_performance(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_code: str,
        target_sp_ids: set[int],
        gsc_property_code: str | None,
        date_from: date,
        date_to: date,
    ) -> GscDetailReadResult:
        return GscDetailReadResult(
            performance=ProductGscPerformance(
                availability=_avail("zoca-gsc"),
                clicks=5,
                impressions=100,
                ctr=0.05,
                avg_position=4.0,
                daily_trend=(),
                language_breakdown=(),
                observed_urls=(),
            ),
            quality_stats=GscQualityStats(),
        )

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
    ) -> GscSliceReadResult:
        assert isinstance(ctx, _FakeReadCtx)
        self.slice_session_ids.append(ctx.session_idx)
        return GscSliceReadResult(
            property_code="zoca-gsc",
            availability=_avail("zoca-gsc"),
            imported_min_date=date(2026, 10, 1),
            imported_max_date=date(2026, 11, 20),
            quality_stats=GscQualityStats(pagination_complete=True, data_state="final"),
            per_target={
                t_idx: TargetGscSliceInput(clicks=10, impressions=100, pos_sum=Decimal("500"))
                for t_idx in target_indices
            },
            source_by_sp=(
                {102: GscSpAgg(clicks=15, impressions=300, pos_sum=Decimal("600"))}
                if collect_source_maps
                else None
            ),
            source_ambiguous_sp_ids=set() if collect_source_maps else None,
        )


class _FakeGa4Reader(Ga4IntelligenceReader):
    async def list_property_options(
        self, ctx: AnalyticalReadContext, *, source_code: str | None
    ) -> tuple[IntelligencePropertyOption, ...]:
        return (
            IntelligencePropertyOption(
                "zoca-ga4", "Zoca GA4", "real", ("zoca_woocommerce",), currency_code="EUR"
            ),
        )

    async def aggregate_for_source(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_code: str,
        ga4_property_code: str | None,
        date_from: date,
        date_to: date,
    ) -> Ga4SourceAggregation:
        return Ga4SourceAggregation(
            availability=_avail("zoca-ga4"),
            by_sp={101: Ga4SpAgg(viewed=20, purchased=1, revenue=Decimal("200.00"))},
            ambiguous_sp_ids={102},
            quality_stats=Ga4QualityStats(has_purchase_inst=True, currency_code="EUR"),
        )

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
    ) -> Ga4DetailReadResult:
        return Ga4DetailReadResult(
            performance=ProductGa4Performance(
                availability=_avail("zoca-ga4"),
                is_synthetic=False,
                currency_code="EUR",
                items_viewed=20,
                items_added_to_cart=1,
                items_purchased=1,
                item_revenue=Decimal("200.00"),
                daily_trend=(),
            ),
            quality_stats=Ga4QualityStats(),
        )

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
    ) -> Ga4SliceReadResult:
        return Ga4SliceReadResult(
            property_code="zoca-ga4",
            time_zone="Europe/Madrid",
            currency_code="EUR",
            availability=_avail("zoca-ga4"),
            imported_min_date=date(2026, 10, 1),
            imported_max_date=date(2026, 11, 20),
            has_purchase_inst=True,
            quality_stats=Ga4QualityStats(has_purchase_inst=True, currency_code="EUR"),
            per_target={
                t_idx: TargetGa4SliceInput(viewed=20, matched_rows=1) for t_idx in target_indices
            },
            source_by_sp=(
                {102: Ga4SpAgg(viewed=10, purchased=0, revenue=Decimal("0.00"))}
                if collect_source_maps
                else None
            ),
            source_ambiguous_sp_ids=set() if collect_source_maps else None,
        )


class _FakeAdsReader(AdsIntelligenceReader):
    async def list_account_options(
        self, ctx: AnalyticalReadContext, *, source_code: str | None
    ) -> tuple[IntelligencePropertyOption, ...]:
        return (
            IntelligencePropertyOption(
                "zoca-ads", "Zoca Ads", "real", ("zoca_woocommerce",), currency_code="EUR"
            ),
        )

    async def aggregate_for_source(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_code: str,
        ads_account_code: str | None,
        date_from: date,
        date_to: date,
    ) -> AdsSourceAggregation:
        return AdsSourceAggregation(
            availability=_avail("zoca-ads"),
            by_sp={
                101: AdsSpAgg(
                    impressions=100,
                    clicks=10,
                    cost_micros=5_000_000,
                    conversions=Decimal("1.0"),
                    conversion_value=Decimal("200.0"),
                )
            },
            ambiguous_sp_ids=set(),
            quality_stats=AdsQualityStats(currency_code="EUR"),
        )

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
    ) -> AdsDetailReadResult:
        return AdsDetailReadResult(
            performance=ProductAdsPerformance(
                availability=_avail("zoca-ads"),
                currency_code="EUR",
                time_zone="Europe/Madrid",
                impressions=100,
                clicks=10,
                cost=Decimal("5.000000"),
                conversions=Decimal("1.0"),
                conversion_value=Decimal("200.0"),
                ctr=0.1,
                cpc=0.5,
                roas=40.0,
                daily_trend=(),
                feed_breakdown=(),
                matched_skus=("SKU-A",),
            ),
            quality_stats=AdsQualityStats(),
        )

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
    ) -> AdsSliceReadResult:
        return AdsSliceReadResult(
            account_code="zoca-ads",
            time_zone="Europe/Madrid",
            currency_code="EUR",
            availability=_avail("zoca-ads"),
            imported_min_date=date(2026, 10, 1),
            imported_max_date=date(2026, 11, 20),
            quality_stats=AdsQualityStats(currency_code="EUR"),
            per_target={
                t_idx: TargetAdsSliceInput(impressions=100, clicks=10, cost_micros=5_000_000)
                for t_idx in target_indices
            },
            source_by_sp=({102: AdsSpAgg(impressions=50)} if collect_source_maps else None),
            source_ambiguous_sp_ids=set() if collect_source_maps else None,
        )


@pytest.mark.asyncio
async def test_coordinator_explorer_comparison_single_session_and_cohort() -> None:
    scope = _FakeReadScope()
    gsc = _FakeGscReader()
    svc = UnifiedIntelligenceService.from_readers(
        read_scope=scope,
        catalog_reader=_FakeCatalogReader(),
        gsc_reader=gsc,
        ga4_reader=_FakeGa4Reader(),
        ads_reader=_FakeAdsReader(),
        default_principal=PrincipalContext.full_readonly_for_tests(),
    )

    page = await svc.list_products(
        source_code="zoca_woocommerce",
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 10),
        sort_by="ads_cost",
        sort_dir="desc",
    )
    assert page.total == 2
    assert page.items[0].sku == "SKU-A"
    assert page.items[0].ads_cost == Decimal("5.000000")
    assert page.items[1].ga4_availability == "observations_unmatched"

    cmp_res = await svc.compare_products(
        source_code="zoca_woocommerce",
        targets=(
            ComparisonProductTarget(canonical_product_id=10),
            ComparisonProductTarget(canonical_product_id=20),
        ),
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 10),
        metric_ids=("gsc_clicks", "ga4_items_viewed", "ads_cost"),
        include_previous_period=True,
    )
    assert len(cmp_res.products) == 2
    # Both current & previous slices execute inside one single read session
    assert gsc.slice_session_ids == [2, 2]

    coh = await svc.compare_cohort(
        source_code="zoca_woocommerce",
        target=ComparisonProductTarget(canonical_product_id=10),
        cohort_type="same_category",
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 10),
        metric_ids=("gsc_clicks", "ads_impressions"),
    )
    assert coh.cohort_selection.eligible_cohort_size == 1


def test_layer_dependencies_for_domain_and_application_intelligence_modules() -> None:
    """Verify domain and application intelligence modules have zero infrastructure/SQL imports."""
    src_root = Path(__file__).resolve().parents[2] / "src" / "product_intelligence"
    checked = [
        src_root / "domain" / "intelligence.py",
        src_root / "domain" / "intelligence_ports.py",
        src_root / "domain" / "intelligence_calculations.py",
        src_root / "domain" / "quality.py",
        src_root / "domain" / "comparison.py",
        src_root / "application" / "intelligence_service.py",
        src_root / "application" / "intelligence_coordinator.py",
    ]
    for path in checked:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("sqlalchemy"), f"{path}: {node.module}"
                assert ".infrastructure" not in node.module, f"{path}: {node.module}"
                if path.parent.name == "domain":
                    assert ".application" not in node.module, f"{path}: {node.module}"
                    assert ".api" not in node.module, f"{path}: {node.module}"
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("sqlalchemy"), f"{path}: {alias.name}"
