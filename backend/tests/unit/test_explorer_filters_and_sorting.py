"""Unit tests for Product Explorer assortment scopes, composable filters, and GA4 sorting."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from product_intelligence.application.intelligence_coordinator import (
    UnifiedIntelligenceCoordinator,
)
from product_intelligence.application.intelligence_service import UnifiedIntelligenceService
from product_intelligence.domain.auth import AnalyticalAuthorizationError, PrincipalContext
from product_intelligence.domain.explorer_filters import (
    ExplorerMetricFilter,
    matches_assortment_scope,
    matches_explorer_filters,
    parse_and_validate_explorer_filters,
)
from product_intelligence.domain.gsc import GscValidationError
from product_intelligence.domain.intelligence import SourceAvailabilityStatus
from product_intelligence.domain.intelligence_calculations import (
    AdsSpAgg,
    Ga4SpAgg,
    GscSpAgg,
)
from product_intelligence.domain.intelligence_ports import (
    AdsSourceAggregation,
    AnalyticalReadContext,
    ExplorerCatalogProduct,
    Ga4SourceAggregation,
    GscSourceAggregation,
    SourceSystemInfo,
)
from product_intelligence.domain.quality import (
    AdsQualityStats,
    Ga4QualityStats,
    GscQualityStats,
    SourceFreshnessInput,
)


def _avail(
    state: str = "matched_available", code: str | None = "prop-1"
) -> SourceAvailabilityStatus:
    return SourceAvailabilityStatus(
        state=state,  # type: ignore[arg-type]
        source_kind="test",
        property_code=code,
        last_import_at=datetime(2026, 11, 28, 10, 0, tzinfo=UTC),
        last_import_status="succeeded",
        latest_data_date=date(2026, 11, 28),
        note="ok",
    )


def test_parse_and_validate_explorer_filters_rejects_invalid_and_contradictory_inputs() -> None:
    # Valid multi-metric combination
    valid = parse_and_validate_explorer_filters(
        [
            "woo_price:gte:100",
            "woo_price:lte:500",
            "gsc_ctr:gte:0.02",
            "gsc_ctr:lte:0.5",
            "ads_roas:has_value",
            "gsc_impressions:no_value",
        ]
    )
    assert len(valid) == 6
    assert valid[0] == ExplorerMetricFilter("woo_price", "gte", Decimal("100"))

    # Unsupported metric names (including ads_cpa and enum woo_stock_status)
    for bad in ("ads_cpa:lte:20", "woo_stock_status:gte:1", "unknown_metric:gte:5"):
        with pytest.raises(GscValidationError, match="Unsupported filter metric"):
            parse_and_validate_explorer_filters([bad])

    # Unsupported operator (including deprecated observed/not_observed)
    for bad_op in ("woo_price:eq:100", "ads_roas:observed", "ads_roas:not_observed"):
        with pytest.raises(GscValidationError, match="Unsupported filter operator"):
            parse_and_validate_explorer_filters([bad_op])

    # Invalid / missing / negative / non-finite / out-of-range bounds
    for bad in (
        "woo_price:gte:",
        "woo_price:gte:abc",
        "woo_price:gte:-5",
        "woo_price:gte:NaN",
        "woo_price:gte:Infinity",
        "gsc_ctr:lte:1.5",
        "ads_ctr:gte:2",
        "ads_roas:has_value:5",
    ):
        with pytest.raises(GscValidationError):
            parse_and_validate_explorer_filters([bad])

    # Contradictory ranges (min > max)
    with pytest.raises(GscValidationError, match="Contradictory range"):
        parse_and_validate_explorer_filters(["woo_price:gte:300", "woo_price:lte:100"])

    # Contradictory has_value + no_value
    with pytest.raises(GscValidationError, match="Contradictory filter conditions"):
        parse_and_validate_explorer_filters(["ads_cost:has_value", "ads_cost:no_value"])

    # Contradictory no_value + numeric bound
    with pytest.raises(GscValidationError, match="Contradictory filter conditions"):
        parse_and_validate_explorer_filters(["ads_roas:no_value", "ads_roas:lte:2"])

    # Excess conditions rejected
    too_many = [f"woo_price:gte:{i}" for i in range(25)]
    with pytest.raises(GscValidationError, match="At most 24"):
        parse_and_validate_explorer_filters(too_many)


def test_assortment_scope_and_missing_vs_observed_zero_semantics() -> None:
    # in_stock_now uses current stock_status enum, not stock_quantity > 0
    assert matches_assortment_scope(
        assortment_scope="in_stock_now",
        stock_status="instock",
        has_gsc_observation=False,
        has_ga4_observation=False,
        has_ads_observation=False,
    )
    assert not matches_assortment_scope(
        assortment_scope="in_stock_now",
        stock_status="outofstock",
        has_gsc_observation=True,
        has_ga4_observation=True,
        has_ads_observation=True,
    )

    # observed_in_period preserves historical out-of-stock products with observations
    assert matches_assortment_scope(
        assortment_scope="observed_in_period",
        stock_status="outofstock",
        has_gsc_observation=False,
        has_ga4_observation=False,
        has_ads_observation=True,
    )
    assert not matches_assortment_scope(
        assortment_scope="observed_in_period",
        stock_status="instock",
        has_gsc_observation=False,
        has_ga4_observation=False,
        has_ads_observation=False,
    )

    # Undefined ROAS / CPC (None) MUST NOT match max bound
    metrics_undefined_roas: dict[str, Decimal | int | float | None] = {
        "ads_cost": Decimal("0"),
        "ads_roas": None,
        "ads_cpc": None,
        "gsc_clicks": 0,
        "ga4_items_viewed": None,
    }
    assert not matches_explorer_filters(
        metric_values=metrics_undefined_roas,
        filters=parse_and_validate_explorer_filters(["ads_roas:lte:2.0"]),
    )
    assert not matches_explorer_filters(
        metric_values=metrics_undefined_roas,
        filters=parse_and_validate_explorer_filters(["ads_cpc:lte:1.0"]),
    )
    # Observed zero (0) matches lte:0 and has_value, does NOT match no_value
    assert matches_explorer_filters(
        metric_values=metrics_undefined_roas,
        filters=parse_and_validate_explorer_filters(["gsc_clicks:lte:0", "gsc_clicks:has_value"]),
    )
    assert not matches_explorer_filters(
        metric_values=metrics_undefined_roas,
        filters=parse_and_validate_explorer_filters(["gsc_clicks:no_value"]),
    )
    # Null (missing/undefined) matches no_value, does NOT match lte:0 or has_value
    assert matches_explorer_filters(
        metric_values=metrics_undefined_roas,
        filters=parse_and_validate_explorer_filters(["ga4_items_viewed:no_value"]),
    )
    assert matches_explorer_filters(
        metric_values=metrics_undefined_roas,
        filters=parse_and_validate_explorer_filters(["ads_roas:no_value", "ads_cpc:no_value"]),
    )
    assert not matches_explorer_filters(
        metric_values=metrics_undefined_roas,
        filters=parse_and_validate_explorer_filters(["ga4_items_viewed:lte:0"]),
    )


class _FakeReadScope:
    @asynccontextmanager
    async def open_readonly(self) -> AsyncGenerator[AnalyticalReadContext]:
        yield object()  # type: ignore[misc]


def _make_catalog_row(
    sp_id: int,
    title: str,
    *,
    stock_status: str = "instock",
    stock_quantity: int | None = 5,
    price: Decimal | None = Decimal("100.00"),
) -> ExplorerCatalogProduct:
    return ExplorerCatalogProduct(
        sp_id=sp_id,
        canonical_product_id=sp_id * 10,
        canonical_title=title,
        canonical_slug=f"slug-{sp_id}",
        external_id=str(sp_id),
        sku=f"SKU-{sp_id}",
        category_name="Laptops",
        status="publish",
        stock_status=stock_status,
        stock_quantity=stock_quantity,
        price_amount=price,
        currency="EUR",
        permalink=f"https://example.test/p/{sp_id}",
        last_seen_at=datetime(2026, 11, 28, 10, 0, tzinfo=UTC),
        source_modified_at=None,
    )


class _FakeCatalogReader:
    def __init__(self, rows: list[ExplorerCatalogProduct]) -> None:
        self._rows = rows

    async def load_source_system(
        self, ctx: AnalyticalReadContext, *, source_code: str
    ) -> SourceSystemInfo:
        del ctx
        return SourceSystemInfo(
            id=1, code=source_code, name="Demo Store", source_type="woocommerce"
        )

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
    ) -> list[ExplorerCatalogProduct]:
        del ctx, source_system_id, source_code, q, category, external_category_id, status
        if stock_status:
            return [r for r in self._rows if r.stock_status == stock_status]
        return list(self._rows)

    async def load_canonical_member_counts(
        self, ctx: AnalyticalReadContext, *, canonical_ids: list[int]
    ) -> dict[int, int]:
        del ctx
        return {cid: 1 for cid in canonical_ids}

    async def load_source_freshness_meta(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_system_id: int,
        default_currency: str,
    ) -> SourceFreshnessInput:
        del ctx, source_system_id
        return SourceFreshnessInput(
            catalog_last_import_at=datetime(2026, 11, 28, 10, 0, tzinfo=UTC),
            catalog_latest_source_modified_at=None,
            catalog_last_run_mode="full",
            catalog_complete_scan=True,
            localization_snapshot_id=None,
            localization_snapshot_mode=None,
            localization_last_sync_at=None,
            localization_primary_validated=None,
            catalog_currency=default_currency,
        )


class _FakeGscReader:
    def __init__(self, agg: GscSourceAggregation) -> None:
        self._agg = agg

    async def aggregate_for_source(self, *args: object, **kwargs: object) -> GscSourceAggregation:
        del args, kwargs
        return self._agg


class _FakeGa4Reader:
    def __init__(self, agg: Ga4SourceAggregation) -> None:
        self._agg = agg

    async def aggregate_for_source(self, *args: object, **kwargs: object) -> Ga4SourceAggregation:
        del args, kwargs
        return self._agg


class _FakeAdsReader:
    def __init__(self, agg: AdsSourceAggregation) -> None:
        self._agg = agg

    async def aggregate_for_source(self, *args: object, **kwargs: object) -> AdsSourceAggregation:
        del args, kwargs
        return self._agg


@pytest.mark.asyncio
async def test_coordinator_ga4_sorting_null_last_filters_before_pagination_and_ambiguity() -> None:
    rows = [
        _make_catalog_row(
            1, "Alpha", stock_status="instock", stock_quantity=None, price=Decimal("200")
        ),
        _make_catalog_row(
            2, "Beta", stock_status="outofstock", stock_quantity=10, price=Decimal("150")
        ),
        _make_catalog_row(
            3, "Gamma", stock_status="instock", stock_quantity=3, price=Decimal("300")
        ),
        _make_catalog_row(
            4, "Delta (Ambig)", stock_status="instock", stock_quantity=4, price=Decimal("250")
        ),
        _make_catalog_row(
            5, "Epsilon (Zero GA4)", stock_status="instock", stock_quantity=2, price=Decimal("120")
        ),
    ]
    coordinator = UnifiedIntelligenceCoordinator(
        read_scope=_FakeReadScope(),  # type: ignore[arg-type]
        catalog_reader=_FakeCatalogReader(rows),  # type: ignore[arg-type]
        gsc_reader=_FakeGscReader(
            GscSourceAggregation(
                availability=_avail("matched_available", "gsc-1"),
                by_sp={
                    1: GscSpAgg(clicks=50, impressions=1000, pos_sum=Decimal("5000")),
                    2: GscSpAgg(clicks=0, impressions=20, pos_sum=Decimal("200")),
                },
                quality_stats=GscQualityStats(pagination_complete=True, data_state="final"),
            )
        ),  # type: ignore[arg-type]
        ga4_reader=_FakeGa4Reader(
            Ga4SourceAggregation(
                availability=_avail("matched_available", "ga4-1"),
                by_sp={
                    1: Ga4SpAgg(viewed=200, atc=15, purchased=1, revenue=Decimal("200.00")),
                    2: Ga4SpAgg(viewed=50, atc=25, purchased=0, revenue=Decimal("0.00")),
                    4: Ga4SpAgg(viewed=999, atc=99, purchased=9, revenue=Decimal("999.00")),
                    5: Ga4SpAgg(viewed=0, atc=0, purchased=0, revenue=Decimal("0.00")),
                },
                ambiguous_sp_ids={4},
                quality_stats=Ga4QualityStats(
                    currency_code="EUR",
                    purchase_tracking_observed=True,
                    has_purchase_inst=True,
                ),
            )
        ),  # type: ignore[arg-type]
        ads_reader=_FakeAdsReader(
            AdsSourceAggregation(
                availability=_avail("matched_available", "ads-1"),
                by_sp={
                    1: AdsSpAgg(
                        impressions=500,
                        clicks=50,
                        cost_micros=100_000_000,
                        conversions=Decimal("2"),
                        conversion_value=Decimal("400.00"),  # ROAS 4.0
                    ),
                    2: AdsSpAgg(
                        impressions=300,
                        clicks=30,
                        cost_micros=80_000_000,
                        conversions=Decimal("1"),
                        conversion_value=Decimal("120.00"),  # ROAS 1.5
                    ),
                    3: AdsSpAgg(
                        impressions=100,
                        clicks=0,
                        cost_micros=0,
                        conversions=Decimal("0"),
                        conversion_value=Decimal("0.00"),  # ROAS None, CPC None
                    ),
                },
                ambiguous_sp_ids=set(),
                quality_stats=AdsQualityStats(account_code="ads-1", currency_code="EUR"),
            )
        ),  # type: ignore[arg-type]
    )

    service = UnifiedIntelligenceService(
        repository=coordinator,
        default_principal=PrincipalContext.full_readonly_for_tests(),
    )

    # 1. GA4 Add to Cart DESC: Beta (25), Alpha (15), Epsilon (0),
    # then missing/ambiguous (Gamma, Delta).
    desc_page = await service.list_products(
        source_code="demo_store",
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 28),
        sort_by="ga4_items_added_to_cart",
        sort_dir="desc",
        page=1,
        page_size=10,
    )
    assert [i.source_product_id for i in desc_page.items] == [2, 1, 5, 3, 4]
    assert desc_page.items[0].ga4_items_added_to_cart == 25
    assert desc_page.items[4].ga4_items_added_to_cart is None  # ambiguous withheld

    # 2. GA4 Add to Cart ASC: Epsilon (0), Alpha (15), Beta (25), then missing/ambiguous LAST (3, 4)
    asc_page = await service.list_products(
        source_code="demo_store",
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 28),
        sort_by="ga4_items_added_to_cart",
        sort_dir="asc",
        page=1,
        page_size=10,
    )
    assert [i.source_product_id for i in asc_page.items] == [5, 1, 2, 3, 4]

    # 3. Undefined ROAS (sp 3 cost=0) MUST NOT qualify for ads_roas:lte:2.0; Beta (ROAS 1.5) DOES
    roas_page = await service.list_products(
        source_code="demo_store",
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 28),
        metric_filters=["ads_roas:lte:2.0"],
        sort_by="ads_cost",
        sort_dir="desc",
        page=1,
        page_size=10,
    )
    assert roas_page.total == 1
    assert [i.source_product_id for i in roas_page.items] == [2]

    # 4. Assortment in_stock_now uses stock_status (includes sp 1 with stock_quantity=None;
    # excludes sp 2 outofstock even with qty=10).
    in_stock = await service.list_products(
        source_code="demo_store",
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 28),
        assortment_scope="in_stock_now",
        sort_by="title",
        sort_dir="asc",
        page=1,
        page_size=2,
    )
    assert in_stock.total == 4
    assert in_stock.total_pages == 2
    assert 2 not in [i.source_product_id for i in in_stock.items]

    # 5. Assortment observed_in_period includes outofstock sp 2 (observed)
    # and excludes ambiguous-only sp 4.
    obs_page = await service.list_products(
        source_code="demo_store",
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 28),
        assortment_scope="observed_in_period",
        sort_by="title",
        sort_dir="asc",
        page=1,
        page_size=10,
    )
    assert sorted(i.source_product_id for i in obs_page.items) == [1, 2, 3, 5]

    # 6. Cross-channel combined AND filter before pagination
    combo = await service.list_products(
        source_code="demo_store",
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 28),
        assortment_scope="in_stock_now",
        metric_filters=[
            "ga4_items_viewed:gte:100",
            "ga4_items_purchased:lte:1",
            "ads_cost:gte:50",
        ],
        sort_by="ga4_items_viewed",
        sort_dir="desc",
        page=1,
        page_size=10,
    )
    assert combo.total == 1
    assert [i.source_product_id for i in combo.items] == [1]

    # 7. All 5 newly added numerical sort fields (asc & desc, null-last ordering)
    # stock_quantity: sp 2 (10), sp 4 (4), sp 3 (3), sp 5 (2), sp 1 (None -> LAST)
    sq_desc = await service.list_products(
        source_code="demo_store",
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 28),
        sort_by="stock_quantity",
        sort_dir="desc",
        page=1,
        page_size=10,
    )
    assert [i.source_product_id for i in sq_desc.items] == [2, 4, 3, 5, 1]
    sq_asc = await service.list_products(
        source_code="demo_store",
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 28),
        sort_by="stock_quantity",
        sort_dir="asc",
        page=1,
        page_size=10,
    )
    assert [i.source_product_id for i in sq_asc.items] == [5, 3, 4, 2, 1]

    # ads_roas: sp 1 (4.0), sp 2 (1.5), then sp 3 (cost=0 -> None), sp 4, sp 5 LAST
    roas_desc = await service.list_products(
        source_code="demo_store",
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 28),
        sort_by="ads_roas",
        sort_dir="desc",
        page=1,
        page_size=10,
    )
    assert [i.source_product_id for i in roas_desc.items] == [1, 2, 3, 4, 5]
    roas_asc = await service.list_products(
        source_code="demo_store",
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 28),
        sort_by="ads_roas",
        sort_dir="asc",
        page=1,
        page_size=10,
    )
    assert [i.source_product_id for i in roas_asc.items] == [2, 1, 3, 4, 5]

    # ads_cpc: sp 2 (2.67), sp 1 (2.00), then sp 3 (clicks=0 -> None), sp 4, sp 5 LAST
    cpc_desc = await service.list_products(
        source_code="demo_store",
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 28),
        sort_by="ads_cpc",
        sort_dir="desc",
        page=1,
        page_size=10,
    )
    assert [i.source_product_id for i in cpc_desc.items] == [2, 1, 3, 4, 5]

    # ads_impressions: sp 1 (500), sp 2 (300), sp 3 (100), then sp 4, sp 5 LAST
    impr_asc = await service.list_products(
        source_code="demo_store",
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 28),
        sort_by="ads_impressions",
        sort_dir="asc",
        page=1,
        page_size=10,
    )
    assert [i.source_product_id for i in impr_asc.items] == [3, 2, 1, 4, 5]

    # ads_ctr: sp 1 (0.10), sp 2 (0.10 -> sp_id tie-break), sp 3 (0.00), then sp 4, sp 5 LAST
    ctr_desc = await service.list_products(
        source_code="demo_store",
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 28),
        sort_by="ads_ctr",
        sort_dir="desc",
        page=1,
        page_size=10,
    )
    assert [i.source_product_id for i in ctr_desc.items] == [1, 2, 3, 4, 5]

    # 8. Authorization still enforced on unauthorized principal
    restricted = PrincipalContext(
        principal_id="viewer-other",
        allowed_source_codes=frozenset({"other_store"}),
    )
    with pytest.raises(AnalyticalAuthorizationError):
        await service.list_products(
            source_code="demo_store",
            date_from=date(2026, 11, 1),
            date_to=date(2026, 11, 28),
            assortment_scope="in_stock_now",
            metric_filters=["woo_price:gte:50"],
            principal=restricted,
        )
