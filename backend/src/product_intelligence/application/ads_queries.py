"""Read-only application query service for Google Ads campaign and product observations."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from product_intelligence.domain.ads import (
    ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
    ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
    AdsAccountConfig,
    AdsAccountView,
    AdsImportRunView,
    AdsMatchStatus,
    AdsNotFoundError,
    AdsQueryRepository,
    AdsSkuResolution,
    AdsValidationError,
    build_ads_sku_index,
    compute_cpc_decimal,
    compute_ctr,
    compute_roas,
    micros_to_currency_decimal,
    resolve_ads_product_sku,
)
from product_intelligence.domain.auth import AnalyticalAuthorizationError, PrincipalContext
from product_intelligence.domain.policies import (
    AnalyticalWindowPolicy,
    validate_inclusive_date_window,
)

AdsProductSortField = Literal[
    "cost",
    "clicks",
    "impressions",
    "conversions",
    "conversion_value",
    "roas",
]
AdsSortDirection = Literal["asc", "desc"]


@dataclass(frozen=True, slots=True)
class AdsChannelTotals:
    """Aggregated campaign metrics per advertising channel type."""

    advertising_channel_type: str
    observation_rows: int
    impressions: int
    clicks: int
    cost_micros: int
    cost_eur: Decimal
    ctr: float | None
    cpc_eur: float | None
    conversions: Decimal
    conversions_value: Decimal
    roas: float | None


@dataclass(frozen=True, slots=True)
class AdsMarketCoverageTotals:
    """Identity match coverage grouped by normalized feed language and market label."""

    product_language: str
    product_feed_label: str
    observation_rows: int
    clicks: int
    matched_clicks: int
    matched_click_share: float | None
    cost_eur: Decimal
    matched_cost_eur: Decimal
    matched_cost_share: float | None
    conversions_value: Decimal
    matched_conversions_value: Decimal
    matched_conversions_value_share: float | None


@dataclass(frozen=True, slots=True)
class AdsIdentityCoverageSummary:
    """Product-to-WooCommerce SKU attribution quality metrics for queried product rows."""

    distinct_product_item_ids: int
    exact_matched_ids: int
    ambiguous_ids: int
    ambiguous_skus: tuple[str, ...]
    unmatched_ids: int
    blank_identifier_rows: int
    total_clicks: int
    matched_clicks: int
    matched_click_share: float | None
    total_cost_micros: int
    total_cost_eur: Decimal
    matched_cost_micros: int
    matched_cost_eur: Decimal
    matched_cost_share: float | None
    total_conversions_value: Decimal
    matched_conversions_value: Decimal
    matched_conversions_value_share: float | None
    by_language_market: tuple[AdsMarketCoverageTotals, ...]


@dataclass(frozen=True, slots=True)
class AdsSummaryView:
    """Account-scoped summary combining campaign totals, product totals, and quality notes."""

    account_code: str
    customer_id: str
    display_name: str
    currency_code: str
    date_from: date
    date_to: date
    available_campaign_date_min: date | None
    available_campaign_date_max: date | None
    available_product_date_min: date | None
    available_product_date_max: date | None
    campaign_rows: int
    campaign_impressions: int
    campaign_clicks: int
    campaign_cost_micros: int
    campaign_cost_eur: Decimal
    campaign_ctr: float | None
    campaign_cpc_eur: float | None
    campaign_conversions: Decimal
    campaign_conversions_value: Decimal
    campaign_roas: float | None
    channel_breakdown: tuple[AdsChannelTotals, ...]
    product_rows: int
    product_impressions: int
    product_clicks: int
    product_cost_micros: int
    product_cost_eur: Decimal
    product_conversions: Decimal
    product_conversions_value: Decimal
    non_search_campaign_cost_eur: Decimal
    product_cost_share_of_non_search: float | None
    identity_coverage: AdsIdentityCoverageSummary
    limitations: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AdsCampaignPerformanceRow:
    """Aggregated campaign metrics within the queried window."""

    campaign_id: str
    campaign_name: str
    campaign_status: str
    advertising_channel_type: str
    observation_rows: int
    impressions: int
    clicks: int
    cost_micros: int
    cost_eur: Decimal
    ctr: float | None
    cpc_eur: float | None
    conversions: Decimal
    conversions_value: Decimal
    roas: float | None


@dataclass(frozen=True, slots=True)
class AdsProductObservationRow:
    """Product-feed aggregated Ads observation paired with deterministic SKU match status."""

    merchant_id: str
    product_item_id: str
    raw_product_item_id: str | None
    normalized_sku: str | None
    product_language: str
    raw_product_language: str | None
    product_feed_label: str
    raw_feed_label: str | None
    match_status: AdsMatchStatus
    matched_source_code: str | None
    source_product_id: int | None
    canonical_product_id: int | None
    canonical_title: str | None
    identity_provenance: str | None
    explanation: str
    observation_rows: int
    impressions: int
    clicks: int
    cost_micros: int
    cost_eur: Decimal
    ctr: float | None
    cpc_eur: float | None
    conversions: Decimal
    conversions_value: Decimal
    roas: float | None


@dataclass(frozen=True, slots=True)
class AdsProductObservationPage:
    """Paginated product-level Ads observations."""

    items: tuple[AdsProductObservationRow, ...]
    total: int
    page: int
    page_size: int
    total_pages: int


def _share(num: int | Decimal, den: int | Decimal) -> float | None:
    if Decimal(den) <= Decimal("0"):
        return None
    return float((Decimal(num) / Decimal(den)).quantize(Decimal("0.0001")))


@dataclass(slots=True)
class _MarketCoverageAcc:
    rows: int = 0
    clicks: int = 0
    matched_clicks: int = 0
    cost_micros: int = 0
    matched_cost_micros: int = 0
    conversions_value: Decimal = Decimal("0")
    matched_conversions_value: Decimal = Decimal("0")


class AdsQueryService:
    """Read-only service for inspecting Google Ads accounts, runs, totals, and SKU coverage."""

    def __init__(
        self,
        repository: AdsQueryRepository,
        window_policy: AnalyticalWindowPolicy | None = None,
        default_principal: PrincipalContext | None = None,
    ) -> None:
        self._repository = repository
        self._window_policy = window_policy or AnalyticalWindowPolicy()
        self._default_principal = default_principal

    def _require_principal(self, principal: PrincipalContext | None) -> PrincipalContext:
        caller = principal if principal is not None else self._default_principal
        if caller is None:
            raise AnalyticalAuthorizationError("Caller PrincipalContext is required.")
        return caller

    async def list_accounts(
        self,
        *,
        principal: PrincipalContext | None = None,
    ) -> tuple[AdsAccountView, ...]:
        caller = self._require_principal(principal)
        accounts = tuple(await self._repository.list_accounts())
        if caller.allow_all_scopes:
            return accounts
        return tuple(a for a in accounts if caller.allows_ads_account(a.account_code))

    async def list_import_runs(
        self,
        *,
        account_code: str | None = None,
        limit: int = 20,
        principal: PrincipalContext | None = None,
    ) -> tuple[AdsImportRunView, ...]:
        caller = self._require_principal(principal)
        if limit < 1 or limit > 100:
            raise AdsValidationError("limit must be between 1 and 100.")
        if account_code is not None:
            caller.require_ads_account(account_code)
            runs = await self._repository.list_import_runs(
                account_code=account_code,
                limit=limit,
            )
            return tuple(runs)
        runs = tuple(await self._repository.list_import_runs(account_code=None, limit=limit))
        if caller.allow_all_scopes:
            return runs
        return tuple(r for r in runs if caller.allows_ads_account(r.account_code))

    async def _require_account_config(self, account_code: str) -> AdsAccountConfig:
        account = await self._repository.get_account_config(account_code)
        if account is None:
            raise AdsNotFoundError(f"Google Ads account '{account_code}' does not exist.")
        return account

    async def get_summary(
        self,
        *,
        account_code: str,
        date_from: date,
        date_to: date,
        principal: PrincipalContext | None = None,
    ) -> AdsSummaryView:
        caller = self._require_principal(principal)
        caller.require_ads_account(account_code)
        validate_inclusive_date_window(
            date_from=date_from,
            date_to=date_to,
            max_days=self._window_policy.max_overview_days,
            scope_label="Google Ads overview",
            error_cls=AdsValidationError,
        )
        inputs = await self._repository.get_summary_inputs(
            account_code=account_code,
            campaign_report_definition=ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
            product_report_definition=ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
            date_from=date_from,
            date_to=date_to,
        )
        account = inputs.account
        c_min = inputs.available_campaign_date_min
        c_max = inputs.available_campaign_date_max
        p_min = inputs.available_product_date_min
        p_max = inputs.available_product_date_max

        channel_aggs = inputs.channel_aggregates
        c_rows = sum(c.observation_rows for c in channel_aggs)
        c_impr = sum(c.impressions for c in channel_aggs)
        c_clicks = sum(c.clicks for c in channel_aggs)
        c_micros = sum(c.cost_micros for c in channel_aggs)
        c_conv = sum((c.conversions for c in channel_aggs), Decimal("0")).quantize(
            Decimal("0.000001")
        )
        c_val = sum((c.conversions_value for c in channel_aggs), Decimal("0")).quantize(
            Decimal("0.000001")
        )
        non_search_micros = sum(
            c.cost_micros for c in channel_aggs if c.advertising_channel_type != "SEARCH"
        )

        channel_totals = tuple(
            AdsChannelTotals(
                advertising_channel_type=c.advertising_channel_type,
                observation_rows=c.observation_rows,
                impressions=c.impressions,
                clicks=c.clicks,
                cost_micros=c.cost_micros,
                cost_eur=micros_to_currency_decimal(c.cost_micros),
                ctr=compute_ctr(c.clicks, c.impressions),
                cpc_eur=compute_cpc_decimal(c.cost_micros, c.clicks),
                conversions=c.conversions,
                conversions_value=c.conversions_value,
                roas=compute_roas(c.conversions_value, c.cost_micros),
            )
            for c in sorted(channel_aggs, key=lambda item: item.cost_micros, reverse=True)
        )

        product_aggs = inputs.product_aggregates
        p_rows = sum(p.observation_rows for p in product_aggs)
        p_impr = sum(p.impressions for p in product_aggs)
        p_clicks = sum(p.clicks for p in product_aggs)
        p_micros = sum(p.cost_micros for p in product_aggs)
        p_conv = sum((p.conversions for p in product_aggs), Decimal("0")).quantize(
            Decimal("0.000001")
        )
        p_val = sum((p.conversions_value for p in product_aggs), Decimal("0")).quantize(
            Decimal("0.000001")
        )

        sku_index = build_ads_sku_index(inputs.catalog_candidates, account.eligible_source_codes)
        res_cache: dict[str, AdsSkuResolution] = {}

        distinct_items: set[str] = set()
        matched_ids: set[str] = set()
        ambiguous_ids: set[str] = set()
        unmatched_ids: set[str] = set()
        blank_rows = 0
        m_clicks = 0
        m_micros = 0
        m_val = Decimal("0")

        market_acc: dict[tuple[str, str], _MarketCoverageAcc] = {}
        for agg in product_aggs:
            res = res_cache.get(agg.product_item_id)
            if res is None:
                res = resolve_ads_product_sku(agg.product_item_id, sku_index)
                res_cache[agg.product_item_id] = res

            if agg.normalized_sku is not None:
                distinct_items.add(agg.normalized_sku)
            if res.match_status == "blank":
                blank_rows += agg.observation_rows
            elif res.match_status == "matched" and agg.normalized_sku is not None:
                matched_ids.add(agg.normalized_sku)
                m_clicks += agg.clicks
                m_micros += agg.cost_micros
                m_val += agg.conversions_value
            elif res.match_status == "ambiguous" and agg.normalized_sku is not None:
                ambiguous_ids.add(agg.normalized_sku)
            elif agg.normalized_sku is not None:
                unmatched_ids.add(agg.normalized_sku)

            mk = (agg.product_language, agg.product_feed_label)
            mb = market_acc.get(mk)
            if mb is None:
                mb = _MarketCoverageAcc()
                market_acc[mk] = mb
            mb.rows += agg.observation_rows
            mb.clicks += agg.clicks
            mb.cost_micros += agg.cost_micros
            mb.conversions_value += agg.conversions_value
            if res.match_status == "matched":
                mb.matched_clicks += agg.clicks
                mb.matched_cost_micros += agg.cost_micros
                mb.matched_conversions_value += agg.conversions_value

        market_cov = tuple(
            AdsMarketCoverageTotals(
                product_language=lang,
                product_feed_label=lbl,
                observation_rows=mb.rows,
                clicks=mb.clicks,
                matched_clicks=mb.matched_clicks,
                matched_click_share=_share(mb.matched_clicks, mb.clicks),
                cost_eur=micros_to_currency_decimal(mb.cost_micros),
                matched_cost_eur=micros_to_currency_decimal(mb.matched_cost_micros),
                matched_cost_share=_share(mb.matched_cost_micros, mb.cost_micros),
                conversions_value=mb.conversions_value.quantize(Decimal("0.000001")),
                matched_conversions_value=mb.matched_conversions_value.quantize(
                    Decimal("0.000001")
                ),
                matched_conversions_value_share=_share(
                    mb.matched_conversions_value, mb.conversions_value
                ),
            )
            for (lang, lbl), mb in sorted(market_acc.items())
        )

        identity_coverage = AdsIdentityCoverageSummary(
            distinct_product_item_ids=len(distinct_items),
            exact_matched_ids=len(matched_ids),
            ambiguous_ids=len(ambiguous_ids),
            ambiguous_skus=tuple(sorted(ambiguous_ids)),
            unmatched_ids=len(unmatched_ids),
            blank_identifier_rows=blank_rows,
            total_clicks=p_clicks,
            matched_clicks=m_clicks,
            matched_click_share=_share(m_clicks, p_clicks),
            total_cost_micros=p_micros,
            total_cost_eur=micros_to_currency_decimal(p_micros),
            matched_cost_micros=m_micros,
            matched_cost_eur=micros_to_currency_decimal(m_micros),
            matched_cost_share=_share(m_micros, p_micros),
            total_conversions_value=p_val,
            matched_conversions_value=m_val.quantize(Decimal("0.000001")),
            matched_conversions_value_share=_share(m_val, p_val),
            by_language_market=market_cov,
        )

        limitations = [
            "Primary Google Ads conversions use Data-Driven Attribution (e.g. RDG - Purchase) "
            "and must not be merged with GA4 items_purchased or WooCommerce revenue.",
            "shopping_performance_view reflects Shopping product offer facts and omits Search "
            "campaigns and other campaign spend not represented in Shopping offer facts; "
            "product impressions reflect per-tile carousel views and may exceed campaign "
            "impressions.",
        ]
        if unmatched_ids or ambiguous_ids or blank_rows:
            sources_label = ", ".join(account.eligible_source_codes) or "configured sources"
            ambiguous_detail = f" ({', '.join(sorted(ambiguous_ids))})" if ambiguous_ids else ""
            limitations.append(
                f"Identity limitations against {sources_label}: "
                f"{len(unmatched_ids)} unmatched SKUs, {len(ambiguous_ids)} ambiguous SKUs"
                f"{ambiguous_detail}, {blank_rows} blank-ID rows excluded from "
                "catalog attribution."
            )

        return AdsSummaryView(
            account_code=account.account_code,
            customer_id=account.customer_id,
            display_name=account.display_name,
            currency_code=account.currency_code,
            date_from=date_from,
            date_to=date_to,
            available_campaign_date_min=c_min,
            available_campaign_date_max=c_max,
            available_product_date_min=p_min,
            available_product_date_max=p_max,
            campaign_rows=c_rows,
            campaign_impressions=c_impr,
            campaign_clicks=c_clicks,
            campaign_cost_micros=c_micros,
            campaign_cost_eur=micros_to_currency_decimal(c_micros),
            campaign_ctr=compute_ctr(c_clicks, c_impr),
            campaign_cpc_eur=compute_cpc_decimal(c_micros, c_clicks),
            campaign_conversions=c_conv,
            campaign_conversions_value=c_val,
            campaign_roas=compute_roas(c_val, c_micros),
            channel_breakdown=channel_totals,
            product_rows=p_rows,
            product_impressions=p_impr,
            product_clicks=p_clicks,
            product_cost_micros=p_micros,
            product_cost_eur=micros_to_currency_decimal(p_micros),
            product_conversions=p_conv,
            product_conversions_value=p_val,
            non_search_campaign_cost_eur=micros_to_currency_decimal(non_search_micros),
            product_cost_share_of_non_search=_share(p_micros, non_search_micros),
            identity_coverage=identity_coverage,
            limitations=tuple(limitations),
        )

    async def list_campaigns(
        self,
        *,
        account_code: str,
        date_from: date,
        date_to: date,
        principal: PrincipalContext | None = None,
    ) -> tuple[AdsCampaignPerformanceRow, ...]:
        caller = self._require_principal(principal)
        caller.require_ads_account(account_code)
        validate_inclusive_date_window(
            date_from=date_from,
            date_to=date_to,
            max_days=self._window_policy.max_overview_days,
            scope_label="Google Ads overview",
            error_cls=AdsValidationError,
        )
        await self._require_account_config(account_code)
        facts = await self._repository.list_campaign_facts(
            account_code=account_code,
            report_definition=ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
            date_from=date_from,
            date_to=date_to,
        )
        grouped: dict[str, dict[str, object]] = {}
        for f in facts:
            bucket = grouped.setdefault(
                f.campaign_id,
                {
                    "campaign_name": f.campaign_name,
                    "campaign_status": f.campaign_status,
                    "channel": f.advertising_channel_type,
                    "rows": 0,
                    "impr": 0,
                    "clicks": 0,
                    "micros": 0,
                    "conv": Decimal("0"),
                    "val": Decimal("0"),
                },
            )
            bucket["campaign_name"] = f.campaign_name
            bucket["campaign_status"] = f.campaign_status
            bucket["rows"] = int(bucket["rows"]) + 1  # type: ignore[arg-type]
            bucket["impr"] = int(bucket["impr"]) + f.impressions  # type: ignore[arg-type]
            bucket["clicks"] = int(bucket["clicks"]) + f.clicks  # type: ignore[arg-type]
            bucket["micros"] = int(bucket["micros"]) + f.cost_micros  # type: ignore[arg-type]
            bucket["conv"] = Decimal(str(bucket["conv"])) + f.conversions
            bucket["val"] = Decimal(str(bucket["val"])) + f.conversions_value

        rows = [
            AdsCampaignPerformanceRow(
                campaign_id=cid,
                campaign_name=str(b["campaign_name"]),
                campaign_status=str(b["campaign_status"]),
                advertising_channel_type=str(b["channel"]),
                observation_rows=int(b["rows"]),  # type: ignore[arg-type]
                impressions=int(b["impr"]),  # type: ignore[arg-type]
                clicks=int(b["clicks"]),  # type: ignore[arg-type]
                cost_micros=int(b["micros"]),  # type: ignore[arg-type]
                cost_eur=micros_to_currency_decimal(int(b["micros"])),  # type: ignore[arg-type]
                ctr=compute_ctr(int(b["clicks"]), int(b["impr"])),  # type: ignore[arg-type]
                cpc_eur=compute_cpc_decimal(int(b["micros"]), int(b["clicks"])),  # type: ignore[arg-type]
                conversions=Decimal(str(b["conv"])).quantize(Decimal("0.000001")),
                conversions_value=Decimal(str(b["val"])).quantize(Decimal("0.000001")),
                roas=compute_roas(Decimal(str(b["val"])), int(b["micros"])),  # type: ignore[arg-type]
            )
            for cid, b in grouped.items()
        ]
        rows.sort(key=lambda r: r.cost_micros, reverse=True)
        return tuple(rows)

    async def list_products(
        self,
        *,
        account_code: str,
        date_from: date,
        date_to: date,
        match_status: AdsMatchStatus | None = None,
        product_language: str | None = None,
        product_feed_label: str | None = None,
        q: str | None = None,
        sort_by: AdsProductSortField = "cost",
        sort_dir: AdsSortDirection = "desc",
        page: int = 1,
        page_size: int = 25,
        principal: PrincipalContext | None = None,
    ) -> AdsProductObservationPage:
        caller = self._require_principal(principal)
        caller.require_ads_account(account_code)
        validate_inclusive_date_window(
            date_from=date_from,
            date_to=date_to,
            max_days=self._window_policy.max_overview_days,
            scope_label="Google Ads overview",
            error_cls=AdsValidationError,
        )
        if page < 1 or page_size < 1 or page_size > 100:
            raise AdsValidationError("Invalid pagination parameters.")
        account = await self._require_account_config(account_code)
        aggs = await self._repository.list_product_feed_aggregates(
            account_code=account_code,
            report_definition=ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
            date_from=date_from,
            date_to=date_to,
            product_language=product_language,
            product_feed_label=product_feed_label,
        )
        candidates = await self._repository.list_eligible_catalog_candidates(
            account.eligible_source_codes
        )
        sku_index = build_ads_sku_index(candidates, account.eligible_source_codes)
        res_cache: dict[str, AdsSkuResolution] = {}

        q_clean = q.strip().lower() if q and q.strip() else None
        rows: list[AdsProductObservationRow] = []
        for agg in aggs:
            res = res_cache.get(agg.product_item_id)
            if res is None:
                res = resolve_ads_product_sku(agg.product_item_id, sku_index)
                res_cache[agg.product_item_id] = res
            if match_status is not None and res.match_status != match_status:
                continue
            if q_clean is not None:
                haystack = " ".join(
                    filter(
                        None,
                        [
                            agg.product_item_id.lower(),
                            res.normalized_sku.lower() if res.normalized_sku else None,
                            res.canonical_title.lower() if res.canonical_title else None,
                        ],
                    )
                )
                if q_clean not in haystack:
                    continue
            rows.append(
                AdsProductObservationRow(
                    merchant_id=agg.merchant_id,
                    product_item_id=agg.product_item_id,
                    raw_product_item_id=agg.raw_product_item_id,
                    normalized_sku=agg.normalized_sku,
                    product_language=agg.product_language,
                    raw_product_language=agg.raw_product_language,
                    product_feed_label=agg.product_feed_label,
                    raw_feed_label=agg.raw_feed_label,
                    match_status=res.match_status,
                    matched_source_code=res.matched_source_code,
                    source_product_id=res.source_product_id,
                    canonical_product_id=res.canonical_product_id,
                    canonical_title=res.canonical_title,
                    identity_provenance=res.identity_provenance,
                    explanation=res.explanation,
                    observation_rows=agg.observation_rows,
                    impressions=agg.impressions,
                    clicks=agg.clicks,
                    cost_micros=agg.cost_micros,
                    cost_eur=micros_to_currency_decimal(agg.cost_micros),
                    ctr=compute_ctr(agg.clicks, agg.impressions),
                    cpc_eur=compute_cpc_decimal(agg.cost_micros, agg.clicks),
                    conversions=agg.conversions,
                    conversions_value=agg.conversions_value,
                    roas=compute_roas(agg.conversions_value, agg.cost_micros),
                )
            )

        reverse = sort_dir == "desc"
        if sort_by == "roas":
            non_null = [r for r in rows if r.roas is not None]
            nulls = [r for r in rows if r.roas is None]
            non_null.sort(
                key=lambda r: (
                    r.roas if r.roas is not None else 0.0,
                    r.cost_micros,
                    r.clicks,
                    r.product_item_id,
                ),
                reverse=reverse,
            )
            nulls.sort(
                key=lambda r: (r.cost_micros, r.clicks, r.product_item_id),
                reverse=True,
            )
            rows = non_null + nulls
        elif sort_by == "clicks":
            rows.sort(
                key=lambda r: (r.clicks, r.cost_micros, r.product_item_id),
                reverse=reverse,
            )
        elif sort_by == "impressions":
            rows.sort(
                key=lambda r: (r.impressions, r.cost_micros, r.product_item_id),
                reverse=reverse,
            )
        elif sort_by == "conversions":
            rows.sort(
                key=lambda r: (r.conversions, r.cost_micros, r.product_item_id),
                reverse=reverse,
            )
        elif sort_by == "conversion_value":
            rows.sort(
                key=lambda r: (r.conversions_value, r.cost_micros, r.product_item_id),
                reverse=reverse,
            )
        else:
            rows.sort(
                key=lambda r: (r.cost_micros, r.clicks, r.product_item_id),
                reverse=reverse,
            )
        total = len(rows)
        total_pages = math.ceil(total / page_size) if total > 0 else 0
        start = (page - 1) * page_size
        return AdsProductObservationPage(
            items=tuple(rows[start : start + page_size]),
            total=total,
            page=page,
            page_size=page_size,
            total_pages=total_pages,
        )
