from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from product_intelligence.domain.ads import (
    ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
    AdsAccountConfig,
    AdsQueryRepository,
    build_ads_sku_index,
    micros_to_currency_decimal,
    resolve_ads_product_sku,
)
from product_intelligence.domain.analytics import (
    ACTIVE_GA4_REPORT_DEFINITION,
    AnalyticsPropertyConfig,
    AnalyticsQueryRepository,
    Ga4ItemClassificationConfig,
    Ga4ItemClassificationKind,
    Ga4ItemClassificationResult,
    Ga4ParentResolutionStatus,
    build_ga4_candidate_index,
    classify_ga4_item_observation,
    lookup_ga4_candidates,
    resolve_ga4_item_identity,
)
from product_intelligence.domain.auth import AnalyticalAuthorizationError, PrincipalContext
from product_intelligence.domain.gsc import (
    ACTIVE_GSC_REPORT_DEFINITION,
    GscPropertyConfig,
    GscQueryRepository,
    resolve_gsc_page_url,
)
from product_intelligence.domain.policies import (
    AnalyticalWindowPolicy,
    validate_inclusive_date_window,
)
from product_intelligence.domain.stewardship import (
    AdsAttributionDiagnostics,
    AdsBlankIdentifierSummary,
    AdsDiagnosticItem,
    AdsDiagnosticMetricTotals,
    AttributionQualityDiagnostics,
    CrossChannelIdentifierCorroboration,
    Ga4AttributionDiagnostics,
    Ga4DiagnosticItem,
    Ga4DiagnosticMetricTotals,
    GroupAttributionImpact,
    GscAttributionDiagnostics,
    GscUnresolvedUrlDiagnostic,
    IntraStoreDuplicateGroup,
    IntraStoreDuplicateMember,
    IntraStoreIdentifierFilter,
    IntraStoreIdentifierKind,
    IntraStoreIdentityDiagnostics,
    StewardshipNotFoundError,
    StewardshipQueryRepository,
    StewardshipValidationError,
    classify_duplicate_structural_pattern,
    normalize_intra_store_identifier,
)


@dataclass(slots=True)
class _Ga4ItemBucket:
    item_id: str
    status: str
    classification: Ga4ItemClassificationKind = "unclassified"
    rule_name: str | None = None
    label: str | None = None
    provenance: str | None = None
    explanation: str = ""
    rows: int = 0
    views: int = 0
    atc: int = 0
    purchased: int = 0
    revenue: Decimal = Decimal("0.00")
    parent_skus: set[str] = field(default_factory=set[str])
    parent_statuses: set[Ga4ParentResolutionStatus] = field(
        default_factory=set[Ga4ParentResolutionStatus]
    )
    resolved_parent_canonical_ids: set[int] = field(default_factory=set[int])
    resolved_parent_titles: dict[int, str] = field(default_factory=dict[int, str])


@dataclass(slots=True)
class _AdsItemBucket:
    identifier: str
    status: str
    explanation: str = ""
    offers: set[tuple[str, str, str, str]] = field(default_factory=set[tuple[str, str, str, str]])
    feed_labels: set[str] = field(default_factory=set[str])
    rows: int = 0
    impressions: int = 0
    clicks: int = 0
    cost_micros: int = 0
    conversions: Decimal = Decimal("0.000000")
    conversions_value: Decimal = Decimal("0.000000")


class StewardshipQueryService:
    """Read-only application service for intra-store identity & attribution quality diagnostics."""

    def __init__(
        self,
        *,
        stewardship_repo: StewardshipQueryRepository,
        analytics_repo: AnalyticsQueryRepository,
        ads_repo: AdsQueryRepository,
        gsc_repo: GscQueryRepository,
        window_policy: AnalyticalWindowPolicy | None = None,
        classification_config: Ga4ItemClassificationConfig | None = None,
        default_principal: PrincipalContext | None = None,
    ) -> None:
        self._stewardship_repo = stewardship_repo
        self._analytics_repo = analytics_repo
        self._ads_repo = ads_repo
        self._gsc_repo = gsc_repo
        self._window_policy = window_policy or AnalyticalWindowPolicy()
        self._classification_config = classification_config or Ga4ItemClassificationConfig.empty()
        self._default_principal = default_principal

    def _require_principal(self, principal: PrincipalContext | None) -> PrincipalContext:
        caller = principal if principal is not None else self._default_principal
        if caller is None:
            raise AnalyticalAuthorizationError("Caller PrincipalContext is required.")
        return caller

    async def _resolve_ga4_property_for_source(
        self,
        *,
        source_code: str,
        explicit_property_code: str | None,
        caller: PrincipalContext,
    ) -> tuple[str, AnalyticsPropertyConfig | None]:
        if explicit_property_code is not None:
            if not caller.allows_ga4_property(explicit_property_code):
                raise AnalyticalAuthorizationError(
                    f"Caller is not authorized to access GA4 property '{explicit_property_code}'."
                )
            prop = await self._analytics_repo.get_property(explicit_property_code)
            if prop is None:
                raise StewardshipNotFoundError(
                    f"GA4 property '{explicit_property_code}' not found."
                )
            if source_code not in prop.eligible_source_codes:
                raise StewardshipValidationError(
                    f"GA4 property '{explicit_property_code}' is not bound to source "
                    f"'{source_code}'."
                )
            return "configured", prop

        props = await self._analytics_repo.list_properties()
        eligible = [p for p in props if source_code in p.eligible_source_codes]
        if not eligible:
            return "not_configured", None
        authorized = [p for p in eligible if caller.allows_ga4_property(p.property_code)]
        if not authorized:
            return "unauthorized", None
        authorized.sort(
            key=lambda p: (
                0 if (p.is_preferred and p.lifecycle_status == "active") else 1,
                0 if p.lifecycle_status == "active" else 1,
                p.property_code,
            )
        )
        chosen = await self._analytics_repo.get_property(authorized[0].property_code)
        return ("configured", chosen) if chosen is not None else ("not_configured", None)

    async def _resolve_ads_account_for_source(
        self,
        *,
        source_code: str,
        explicit_account_code: str | None,
        caller: PrincipalContext,
    ) -> tuple[str, AdsAccountConfig | None]:
        if explicit_account_code is not None:
            if not caller.allows_ads_account(explicit_account_code):
                raise AnalyticalAuthorizationError(
                    f"Caller is not authorized to access Google Ads account "
                    f"'{explicit_account_code}'."
                )
            acct = await self._ads_repo.get_account_config(explicit_account_code)
            if acct is None:
                raise StewardshipNotFoundError(
                    f"Google Ads account '{explicit_account_code}' not found."
                )
            if source_code not in acct.eligible_source_codes:
                raise StewardshipValidationError(
                    f"Google Ads account '{explicit_account_code}' is not bound to source "
                    f"'{source_code}'."
                )
            return "configured", acct

        accts = await self._ads_repo.list_accounts()
        eligible = [a for a in accts if source_code in a.eligible_source_codes]
        if not eligible:
            return "not_configured", None
        authorized = [a for a in eligible if caller.allows_ads_account(a.account_code)]
        if not authorized:
            return "unauthorized", None
        authorized.sort(key=lambda a: a.account_code)
        chosen = await self._ads_repo.get_account_config(authorized[0].account_code)
        return ("configured", chosen) if chosen is not None else ("not_configured", None)

    async def _resolve_gsc_property_for_source(
        self,
        *,
        source_code: str,
        explicit_property_code: str | None,
        caller: PrincipalContext,
    ) -> tuple[str, GscPropertyConfig | None]:
        if explicit_property_code is not None:
            if not caller.allows_gsc_property(explicit_property_code):
                raise AnalyticalAuthorizationError(
                    f"Caller is not authorized to access GSC property '{explicit_property_code}'."
                )
            prop = await self._gsc_repo.get_property(explicit_property_code)
            if prop is None:
                raise StewardshipNotFoundError(
                    f"GSC property '{explicit_property_code}' not found."
                )
            if source_code not in prop.eligible_source_codes:
                raise StewardshipValidationError(
                    f"GSC property '{explicit_property_code}' is not bound to source "
                    f"'{source_code}'."
                )
            return "configured", prop

        props = await self._gsc_repo.list_properties()
        eligible = [p for p in props if source_code in p.eligible_source_codes]
        if not eligible:
            return "not_configured", None
        authorized = [p for p in eligible if caller.allows_gsc_property(p.property_code)]
        if not authorized:
            return "unauthorized", None
        authorized.sort(key=lambda p: p.property_code)
        chosen = await self._gsc_repo.get_property(authorized[0].property_code)
        return ("configured", chosen) if chosen is not None else ("not_configured", None)

    async def _compute_ga4_diagnostics(
        self,
        *,
        prop: AnalyticsPropertyConfig,
        date_from: date,
        date_to: date,
        limit: int,
    ) -> tuple[Ga4AttributionDiagnostics, dict[str, _Ga4ItemBucket]]:
        aggregates = await self._analytics_repo.list_item_aggregates_for_window(
            property_code=prop.property_code,
            date_from=date_from,
            date_to=date_to,
            report_definition=ACTIVE_GA4_REPORT_DEFINITION,
        )
        configured_rules = len(self._classification_config.rules_for_property(prop.property_code))
        if not aggregates:
            return (
                Ga4AttributionDiagnostics(
                    availability="configured",
                    property_code=prop.property_code,
                    display_name=prop.display_name,
                    currency_code=prop.currency_code,
                    configured_classification_rules=configured_rules,
                ),
                {},
            )

        candidates = await self._analytics_repo.list_eligible_catalog_candidates(
            prop.eligible_source_codes
        )
        by_sku, by_ext = build_ga4_candidate_index(candidates)

        amb_buckets: dict[str, _Ga4ItemBucket] = {}
        supp_buckets: dict[str, _Ga4ItemBucket] = {}
        unm_buckets: dict[str, _Ga4ItemBucket] = {}
        inv_buckets: dict[str, _Ga4ItemBucket] = {}
        amb_by_norm_sku: dict[str, _Ga4ItemBucket] = {}

        def _accumulate(
            target: dict[str, _Ga4ItemBucket],
            *,
            item_id: str,
            status: str,
            rows: int,
            views: int,
            atc: int,
            purchased: int,
            revenue: Decimal,
            explanation: str,
            cls_res: Ga4ItemClassificationResult,
        ) -> _Ga4ItemBucket:
            b = target.get(item_id)
            if b is None:
                b = _Ga4ItemBucket(
                    item_id=item_id,
                    status=status,
                    classification=cls_res.classification,
                    rule_name=cls_res.rule_name,
                    label=cls_res.label,
                    provenance=cls_res.provenance,
                    explanation=explanation,
                )
                target[item_id] = b
            b.rows += rows
            b.views += views
            b.atc += atc
            b.purchased += purchased
            b.revenue += revenue
            parent_ev = cls_res.parent_sku_evidence
            if parent_ev is not None:
                b.parent_skus.add(parent_ev.observed_parent_sku)
                b.parent_statuses.add(parent_ev.resolution_status)
                if parent_ev.canonical_product_id is not None:
                    cid = parent_ev.canonical_product_id
                    b.resolved_parent_canonical_ids.add(cid)
                    if parent_ev.canonical_title:
                        b.resolved_parent_titles[cid] = parent_ev.canonical_title
            return b

        for agg in aggregates:
            subset = lookup_ga4_candidates(agg.item_id, by_sku=by_sku, by_ext=by_ext)
            res = resolve_ga4_item_identity(
                item_id=agg.item_id,
                item_variant=agg.item_variant,
                strategy=prop.item_id_strategy,
                eligible_candidates=subset,
            )
            cls_res = classify_ga4_item_observation(
                property_code=prop.property_code,
                item_id=agg.item_id,
                item_variant=agg.item_variant,
                config=self._classification_config,
                by_sku=by_sku,
            )

            if cls_res.classification == "supplementary_addon":
                _accumulate(
                    supp_buckets,
                    item_id=agg.item_id,
                    status=res.status,
                    rows=agg.observation_rows,
                    views=agg.items_viewed,
                    atc=agg.items_added_to_cart,
                    purchased=agg.items_purchased,
                    revenue=agg.item_revenue,
                    explanation=res.explanation,
                    cls_res=cls_res,
                )

            if res.status == "ambiguous":
                b = _accumulate(
                    amb_buckets,
                    item_id=agg.item_id,
                    status="ambiguous",
                    rows=agg.observation_rows,
                    views=agg.items_viewed,
                    atc=agg.items_added_to_cart,
                    purchased=agg.items_purchased,
                    revenue=agg.item_revenue,
                    explanation=res.explanation,
                    cls_res=cls_res,
                )
                norm_key = normalize_intra_store_identifier(agg.item_id)
                if norm_key:
                    amb_by_norm_sku[norm_key] = b
            elif res.status == "unmatched" and cls_res.classification == "unclassified":
                _accumulate(
                    unm_buckets,
                    item_id=agg.item_id,
                    status="unmatched",
                    rows=agg.observation_rows,
                    views=agg.items_viewed,
                    atc=agg.items_added_to_cart,
                    purchased=agg.items_purchased,
                    revenue=agg.item_revenue,
                    explanation=res.explanation,
                    cls_res=cls_res,
                )
            elif res.status == "invalid":
                _accumulate(
                    inv_buckets,
                    item_id=agg.item_id,
                    status="invalid",
                    rows=agg.observation_rows,
                    views=agg.items_viewed,
                    atc=agg.items_added_to_cart,
                    purchased=agg.items_purchased,
                    revenue=agg.item_revenue,
                    explanation=res.explanation,
                    cls_res=cls_res,
                )

        def _finalize_bucket(b: _Ga4ItemBucket) -> Ga4DiagnosticItem:
            parent_status: Ga4ParentResolutionStatus = "not_applicable"
            resolved_cid: int | None = None
            resolved_title: str | None = None
            if b.parent_skus:
                if "ambiguous" in b.parent_statuses:
                    parent_status = "ambiguous"
                elif (
                    len(b.resolved_parent_canonical_ids) == 1
                    and "unmatched" not in b.parent_statuses
                ):
                    parent_status = "resolved"
                    resolved_cid = next(iter(b.resolved_parent_canonical_ids))
                    resolved_title = b.resolved_parent_titles.get(resolved_cid)
                elif len(b.resolved_parent_canonical_ids) > 1:
                    parent_status = "ambiguous"
                elif "unmatched" in b.parent_statuses:
                    parent_status = "unmatched"
            return Ga4DiagnosticItem(
                item_id=b.item_id,
                attribution_status=b.status,  # type: ignore[arg-type]
                item_classification=b.classification,
                classification_rule_name=b.rule_name,
                classification_label=b.label,
                classification_provenance=b.provenance,
                observation_rows=b.rows,
                items_viewed=b.views,
                items_added_to_cart=b.atc,
                items_purchased=b.purchased,
                item_revenue=b.revenue.quantize(Decimal("0.01")),
                observed_parent_skus=tuple(sorted(b.parent_skus)),
                parent_resolution_status=parent_status,
                resolved_parent_canonical_id=resolved_cid,
                resolved_parent_title=resolved_title,
                explanation=b.explanation,
            )

        def _sum_totals(
            buckets: dict[str, _Ga4ItemBucket],
        ) -> tuple[int, Ga4DiagnosticMetricTotals]:
            rows_sum = sum(b.rows for b in buckets.values())
            totals = Ga4DiagnosticMetricTotals(
                items_viewed=sum(b.views for b in buckets.values()),
                items_added_to_cart=sum(b.atc for b in buckets.values()),
                items_purchased=sum(b.purchased for b in buckets.values()),
                item_revenue=sum((b.revenue for b in buckets.values()), Decimal("0.00")).quantize(
                    Decimal("0.01")
                ),
            )
            return rows_sum, totals

        amb_rows, amb_totals = _sum_totals(amb_buckets)
        supp_rows, supp_totals = _sum_totals(supp_buckets)
        unm_rows, unm_totals = _sum_totals(unm_buckets)
        inv_rows, inv_totals = _sum_totals(inv_buckets)

        def _sorted_items(buckets: dict[str, _Ga4ItemBucket]) -> tuple[Ga4DiagnosticItem, ...]:
            items = [_finalize_bucket(b) for b in buckets.values()]
            items.sort(
                key=lambda i: (
                    -i.item_revenue,
                    -i.items_purchased,
                    -i.items_added_to_cart,
                    -i.items_viewed,
                    i.item_id,
                )
            )
            return tuple(items[:limit])

        diag = Ga4AttributionDiagnostics(
            availability="configured",
            property_code=prop.property_code,
            display_name=prop.display_name,
            currency_code=prop.currency_code,
            configured_classification_rules=configured_rules,
            ambiguous_distinct_item_ids=len(amb_buckets),
            ambiguous_fact_rows=amb_rows,
            ambiguous_totals=amb_totals,
            supplementary_distinct_item_ids=len(supp_buckets),
            supplementary_fact_rows=supp_rows,
            supplementary_totals=supp_totals,
            unmatched_unclassified_distinct_item_ids=len(unm_buckets),
            unmatched_unclassified_fact_rows=unm_rows,
            unmatched_unclassified_totals=unm_totals,
            invalid_distinct_item_ids=len(inv_buckets),
            invalid_fact_rows=inv_rows,
            invalid_totals=inv_totals,
            ambiguous_items=_sorted_items(amb_buckets),
            supplementary_items=_sorted_items(supp_buckets),
            unmatched_items=_sorted_items(unm_buckets),
        )
        return diag, amb_by_norm_sku

    async def _compute_ads_diagnostics(
        self,
        *,
        acct: AdsAccountConfig,
        date_from: date,
        date_to: date,
        limit: int,
    ) -> tuple[AdsAttributionDiagnostics, dict[str, _AdsItemBucket]]:
        feed_aggs = await self._ads_repo.list_product_feed_aggregates(
            account_code=acct.account_code,
            report_definition=ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
            date_from=date_from,
            date_to=date_to,
        )
        if not feed_aggs:
            return (
                AdsAttributionDiagnostics(
                    availability="configured",
                    account_code=acct.account_code,
                    display_name=acct.display_name,
                    currency_code=acct.currency_code,
                ),
                {},
            )

        candidates = await self._ads_repo.list_eligible_catalog_candidates(
            acct.eligible_source_codes
        )
        sku_index = build_ads_sku_index(candidates, acct.eligible_source_codes)

        amb_buckets: dict[str, _AdsItemBucket] = {}
        unm_buckets: dict[str, _AdsItemBucket] = {}
        blank_rows = 0
        blank_impr = 0
        blank_clicks = 0
        blank_cost_micros = 0
        blank_conv = Decimal("0.000000")
        blank_conv_val = Decimal("0.000000")

        for agg in feed_aggs:
            res = resolve_ads_product_sku(agg.product_item_id, sku_index)
            if res.match_status == "matched":
                continue
            if res.match_status == "blank":
                blank_rows += agg.observation_rows
                blank_impr += agg.impressions
                blank_clicks += agg.clicks
                blank_cost_micros += agg.cost_micros
                blank_conv += agg.conversions
                blank_conv_val += agg.conversions_value
                continue

            ident = res.normalized_sku or agg.product_item_id.strip().upper()
            target = amb_buckets if res.match_status == "ambiguous" else unm_buckets
            b = target.get(ident)
            if b is None:
                b = _AdsItemBucket(
                    identifier=ident,
                    status=res.match_status,
                    explanation=res.explanation,
                )
                target[ident] = b
            b.offers.add(
                (
                    agg.merchant_id,
                    agg.product_item_id,
                    agg.product_language,
                    agg.product_feed_label,
                )
            )
            if agg.product_feed_label:
                b.feed_labels.add(agg.product_feed_label)
            b.rows += agg.observation_rows
            b.impressions += agg.impressions
            b.clicks += agg.clicks
            b.cost_micros += agg.cost_micros
            b.conversions += agg.conversions
            b.conversions_value += agg.conversions_value

        def _summarize(
            buckets: dict[str, _AdsItemBucket],
        ) -> tuple[int, int, AdsDiagnosticMetricTotals, tuple[AdsDiagnosticItem, ...]]:
            distinct_offers = sum(len(b.offers) for b in buckets.values())
            fact_rows = sum(b.rows for b in buckets.values())
            totals = AdsDiagnosticMetricTotals(
                impressions=sum(b.impressions for b in buckets.values()),
                clicks=sum(b.clicks for b in buckets.values()),
                cost=micros_to_currency_decimal(sum(b.cost_micros for b in buckets.values())),
                conversions=sum(
                    (b.conversions for b in buckets.values()), Decimal("0.000000")
                ).quantize(Decimal("0.000001")),
                conversions_value=sum(
                    (b.conversions_value for b in buckets.values()), Decimal("0.000000")
                ).quantize(Decimal("0.000001")),
            )
            items = [
                AdsDiagnosticItem(
                    identifier=b.identifier,
                    attribution_status=b.status,  # type: ignore[arg-type]
                    distinct_offers=len(b.offers),
                    feed_labels=tuple(sorted(b.feed_labels)),
                    observation_rows=b.rows,
                    impressions=b.impressions,
                    clicks=b.clicks,
                    cost=micros_to_currency_decimal(b.cost_micros),
                    conversions=b.conversions.quantize(Decimal("0.000001")),
                    conversions_value=b.conversions_value.quantize(Decimal("0.000001")),
                    explanation=b.explanation,
                )
                for b in buckets.values()
            ]
            items.sort(key=lambda i: (-i.cost, -i.clicks, -i.impressions, i.identifier))
            return distinct_offers, fact_rows, totals, tuple(items[:limit])

        amb_offers, amb_rows, amb_totals, amb_items = _summarize(amb_buckets)
        unm_offers, unm_rows, unm_totals, unm_items = _summarize(unm_buckets)

        blank_summary = (
            AdsBlankIdentifierSummary(
                observation_rows=blank_rows,
                impressions=blank_impr,
                clicks=blank_clicks,
                cost=micros_to_currency_decimal(blank_cost_micros),
                conversions=blank_conv.quantize(Decimal("0.000001")),
                conversions_value=blank_conv_val.quantize(Decimal("0.000001")),
            )
            if blank_rows > 0
            else None
        )

        diag = AdsAttributionDiagnostics(
            availability="configured",
            account_code=acct.account_code,
            display_name=acct.display_name,
            currency_code=acct.currency_code,
            ambiguous_distinct_identifiers=len(amb_buckets),
            ambiguous_distinct_offers=amb_offers,
            ambiguous_fact_rows=amb_rows,
            ambiguous_totals=amb_totals,
            unmatched_distinct_identifiers=len(unm_buckets),
            unmatched_distinct_offers=unm_offers,
            unmatched_fact_rows=unm_rows,
            unmatched_totals=unm_totals,
            blank_item_id_summary=blank_summary,
            ambiguous_items=amb_items,
            unmatched_items=unm_items,
        )
        return diag, amb_buckets

    async def _compute_gsc_diagnostics(
        self,
        *,
        prop: GscPropertyConfig,
        date_from: date,
        date_to: date,
        limit: int,
    ) -> GscAttributionDiagnostics:
        url_aggs = await self._gsc_repo.list_url_aggregates_for_window(
            property_code=prop.property_code,
            report_definition=ACTIVE_GSC_REPORT_DEFINITION,
            search_type=prop.search_type,
            date_from=date_from,
            date_to=date_to,
        )
        if not url_aggs:
            return GscAttributionDiagnostics(
                availability="configured",
                property_code=prop.property_code,
                display_name=prop.display_name,
                fallback_matching_enabled=False,
            )

        canonical_hosts = frozenset(h.strip().lower() for h in prop.canonical_hosts if h.strip())
        allowed_catalog_hosts = canonical_hosts | frozenset(
            h.strip().lower() for h in prop.snapshot_hosts if h.strip()
        )
        direct_by_path, alias_by_path = await self._gsc_repo.get_lookup_index(
            eligible_source_codes=prop.eligible_source_codes,
            allowed_catalog_hosts=allowed_catalog_hosts,
        )

        matched_urls = 0
        non_product_urls = 0
        unresolved_items: list[GscUnresolvedUrlDiagnostic] = []
        unresolved_rows = 0
        unresolved_clicks = 0
        unresolved_impr = 0

        for agg in url_aggs:
            res = resolve_gsc_page_url(
                raw_page_url=agg.raw_page_url,
                canonical_hosts=canonical_hosts,
                direct_by_path=direct_by_path,
                alias_by_path=alias_by_path,
            )
            if res.classification == "matched_product":
                matched_urls += 1
            elif res.classification == "recognized_non_product":
                non_product_urls += 1
            elif res.classification in ("unmatched_potential_product", "ambiguous"):
                unresolved_rows += agg.observation_rows
                unresolved_clicks += agg.clicks
                unresolved_impr += agg.impressions
                unresolved_items.append(
                    GscUnresolvedUrlDiagnostic(
                        raw_page_url=agg.raw_page_url,
                        normalized_path=agg.normalized_path,
                        observation_rows=agg.observation_rows,
                        clicks=agg.clicks,
                        impressions=agg.impressions,
                        explanation=res.explanation,
                    )
                )

        unresolved_items.sort(
            key=lambda u: (-u.clicks, -u.impressions, u.normalized_path, u.raw_page_url)
        )
        return GscAttributionDiagnostics(
            availability="configured",
            property_code=prop.property_code,
            display_name=prop.display_name,
            fallback_matching_enabled=False,
            matched_url_count=matched_urls,
            non_product_url_count=non_product_urls,
            unresolved_product_url_count=len(unresolved_items),
            unresolved_fact_rows=unresolved_rows,
            unresolved_clicks=unresolved_clicks,
            unresolved_impressions=unresolved_impr,
            unresolved_urls=tuple(unresolved_items[:limit]),
        )

    async def get_intra_store_diagnostics(
        self,
        *,
        source_code: str,
        identifier_kind: IntraStoreIdentifierFilter = "all",
        date_from: date | None = None,
        date_to: date | None = None,
        ga4_property_code: str | None = None,
        ads_account_code: str | None = None,
        limit: int = 50,
        offset: int = 0,
        principal: PrincipalContext | None = None,
    ) -> IntraStoreIdentityDiagnostics:
        """Return source-scoped intra-store duplicate SKU and dcatalogo_id diagnostics."""
        caller = self._require_principal(principal)
        caller.require_source(source_code)

        if (date_from is None) != (date_to is None):
            raise StewardshipValidationError(
                "date_from and date_to must both be provided or both omitted."
            )
        if date_from is not None and date_to is not None:
            validate_inclusive_date_window(
                date_from=date_from,
                date_to=date_to,
                max_days=self._window_policy.max_overview_days,
                scope_label="Stewardship intra-store diagnostics",
                error_cls=StewardshipValidationError,
            )

        meta = await self._stewardship_repo.get_source_metadata(source_code)
        if meta is None:
            raise StewardshipNotFoundError(f"Source system '{source_code}' not found.")

        (
            sku_raw_groups,
            dcat_raw_groups,
        ) = await self._stewardship_repo.list_intra_store_duplicate_groups(source_code=source_code)

        # Optional windowed attribution impact for duplicate SKUs
        ga4_prop: AnalyticsPropertyConfig | None = None
        ads_acct: AdsAccountConfig | None = None
        ga4_amb_by_sku: dict[str, _Ga4ItemBucket] = {}
        ads_amb_by_sku: dict[str, _AdsItemBucket] = {}

        if date_from is not None and date_to is not None:
            ga4_avail, ga4_prop = await self._resolve_ga4_property_for_source(
                source_code=source_code,
                explicit_property_code=ga4_property_code,
                caller=caller,
            )
            if ga4_avail == "configured" and ga4_prop is not None:
                _, ga4_amb_by_sku = await self._compute_ga4_diagnostics(
                    prop=ga4_prop,
                    date_from=date_from,
                    date_to=date_to,
                    limit=200,
                )

            ads_avail, ads_acct = await self._resolve_ads_account_for_source(
                source_code=source_code,
                explicit_account_code=ads_account_code,
                caller=caller,
            )
            if ads_avail == "configured" and ads_acct is not None:
                _, ads_amb_by_sku = await self._compute_ads_diagnostics(
                    acct=ads_acct,
                    date_from=date_from,
                    date_to=date_to,
                    limit=200,
                )

        # Build co-occurring collision map by member-id signature
        sku_member_sets = {
            frozenset(m.source_product_id for m in members) for _, members in sku_raw_groups
        }
        dcat_member_sets = {
            frozenset(m.source_product_id for m in members) for _, members in dcat_raw_groups
        }

        def _build_group(
            kind: IntraStoreIdentifierKind,
            norm_val: str,
            members: Sequence[IntraStoreDuplicateMember],
        ) -> IntraStoreDuplicateGroup:
            pattern, explanation = classify_duplicate_structural_pattern(members)
            member_sig = frozenset(m.source_product_id for m in members)
            co_occurring: list[IntraStoreIdentifierKind] = []
            if kind == "sku" and member_sig in dcat_member_sets:
                co_occurring.append("dcatalogo_id")
            elif kind == "dcatalogo_id" and member_sig in sku_member_sets:
                co_occurring.append("sku")

            observed_vals: list[str] = []
            for m in members:
                raw_v = m.sku if kind == "sku" else m.dcatalogo_id
                if raw_v and raw_v not in observed_vals:
                    observed_vals.append(raw_v)

            # Attribution impact links via normalized SKU for duplicate SKU groups
            impact = GroupAttributionImpact()
            if kind == "sku":
                ga4_b = ga4_amb_by_sku.get(norm_val)
                ads_b = ads_amb_by_sku.get(norm_val)
                impact = GroupAttributionImpact(
                    ga4_ambiguous_fact_rows=ga4_b.rows if ga4_b else 0,
                    ga4_items_viewed=ga4_b.views if ga4_b else 0,
                    ga4_items_added_to_cart=ga4_b.atc if ga4_b else 0,
                    ga4_items_purchased=ga4_b.purchased if ga4_b else 0,
                    ga4_withheld_revenue=(
                        ga4_b.revenue.quantize(Decimal("0.01")) if ga4_b else Decimal("0.00")
                    ),
                    ads_ambiguous_fact_rows=ads_b.rows if ads_b else 0,
                    ads_distinct_offers=len(ads_b.offers) if ads_b else 0,
                    ads_impressions=ads_b.impressions if ads_b else 0,
                    ads_clicks=ads_b.clicks if ads_b else 0,
                    ads_withheld_cost=(
                        micros_to_currency_decimal(ads_b.cost_micros) if ads_b else Decimal("0.00")
                    ),
                    ads_conversions=(
                        ads_b.conversions.quantize(Decimal("0.000001"))
                        if ads_b
                        else Decimal("0.000000")
                    ),
                    ads_conversions_value=(
                        ads_b.conversions_value.quantize(Decimal("0.000001"))
                        if ads_b
                        else Decimal("0.000000")
                    ),
                )

            return IntraStoreDuplicateGroup(
                source_code=source_code,
                identifier_kind=kind,
                normalized_value=norm_val,
                observed_values=tuple(observed_vals),
                member_count=len(members),
                in_stock_member_count=sum(1 for m in members if m.stock_status == "instock"),
                structural_pattern=pattern,
                pattern_explanation=explanation,
                co_occurring_identifier_kinds=tuple(co_occurring),
                members=tuple(members),
                attribution_impact=impact,
            )

        sku_groups = [_build_group("sku", k, ms) for k, ms in sku_raw_groups]
        dcat_groups = [_build_group("dcatalogo_id", k, ms) for k, ms in dcat_raw_groups]

        if identifier_kind == "sku":
            selected = sku_groups
        elif identifier_kind == "dcatalogo_id":
            selected = dcat_groups
        else:
            selected = sku_groups + dcat_groups

        selected.sort(
            key=lambda g: (
                -g.attribution_impact.ga4_withheld_revenue,
                -g.attribution_impact.ads_withheld_cost,
                -g.member_count,
                0 if g.identifier_kind == "sku" else 1,
                g.normalized_value,
            )
        )

        sku_product_ids = {m.source_product_id for g in sku_groups for m in g.members}
        dcat_product_ids = {m.source_product_id for g in dcat_groups for m in g.members}
        total_ga4_withheld = sum(
            (g.attribution_impact.ga4_withheld_revenue for g in sku_groups), Decimal("0.00")
        ).quantize(Decimal("0.01"))
        total_ads_withheld = sum(
            (g.attribution_impact.ads_withheld_cost for g in sku_groups), Decimal("0.00")
        ).quantize(Decimal("0.01"))

        return IntraStoreIdentityDiagnostics(
            source_code=meta.source_code,
            source_name=meta.source_name,
            total_source_products=meta.total_source_products,
            external_id_unique_enforced=True,
            duplicate_external_id_groups=0,
            duplicate_sku_group_count=len(sku_groups),
            duplicate_sku_product_count=len(sku_product_ids),
            duplicate_dcatalogo_id_group_count=len(dcat_groups),
            duplicate_dcatalogo_id_product_count=len(dcat_product_ids),
            suspected_localization_anomaly_groups=sum(
                1 for g in sku_groups if g.structural_pattern == "suspected_localization_anomaly"
            ),
            duplicate_same_language_groups=sum(
                1 for g in sku_groups if g.structural_pattern == "duplicate_same_language_listing"
            ),
            date_from=date_from,
            date_to=date_to,
            ga4_property_code=ga4_prop.property_code if ga4_prop else None,
            ads_account_code=ads_acct.account_code if ads_acct else None,
            ga4_currency_code=ga4_prop.currency_code if ga4_prop else None,
            ads_currency_code=ads_acct.currency_code if ads_acct else None,
            total_ga4_withheld_revenue=total_ga4_withheld,
            total_ads_withheld_cost=total_ads_withheld,
            total_groups=len(selected),
            limit=limit,
            offset=offset,
            groups=tuple(selected[offset : offset + limit]),
        )

    async def get_attribution_quality_diagnostics(
        self,
        *,
        source_code: str,
        date_from: date,
        date_to: date,
        gsc_property_code: str | None = None,
        ga4_property_code: str | None = None,
        ads_account_code: str | None = None,
        limit: int = 50,
        principal: PrincipalContext | None = None,
    ) -> AttributionQualityDiagnostics:
        """Return unified source-scoped GSC, GA4, and Ads attribution quality diagnostics."""
        caller = self._require_principal(principal)
        caller.require_source(source_code)
        validate_inclusive_date_window(
            date_from=date_from,
            date_to=date_to,
            max_days=self._window_policy.max_overview_days,
            scope_label="Stewardship attribution quality",
            error_cls=StewardshipValidationError,
        )

        meta = await self._stewardship_repo.get_source_metadata(source_code)
        if meta is None:
            raise StewardshipNotFoundError(f"Source system '{source_code}' not found.")

        gsc_avail, gsc_prop = await self._resolve_gsc_property_for_source(
            source_code=source_code,
            explicit_property_code=gsc_property_code,
            caller=caller,
        )
        if gsc_avail == "configured" and gsc_prop is not None:
            gsc_diag = await self._compute_gsc_diagnostics(
                prop=gsc_prop,
                date_from=date_from,
                date_to=date_to,
                limit=limit,
            )
        else:
            gsc_diag = GscAttributionDiagnostics(
                availability=gsc_avail,  # type: ignore[arg-type]
                fallback_matching_enabled=False,
            )

        ga4_avail, ga4_prop = await self._resolve_ga4_property_for_source(
            source_code=source_code,
            explicit_property_code=ga4_property_code,
            caller=caller,
        )
        if ga4_avail == "configured" and ga4_prop is not None:
            ga4_diag, _ = await self._compute_ga4_diagnostics(
                prop=ga4_prop,
                date_from=date_from,
                date_to=date_to,
                limit=limit,
            )
        else:
            ga4_diag = Ga4AttributionDiagnostics(
                availability=ga4_avail,  # type: ignore[arg-type]
            )

        ads_avail, ads_acct = await self._resolve_ads_account_for_source(
            source_code=source_code,
            explicit_account_code=ads_account_code,
            caller=caller,
        )
        if ads_avail == "configured" and ads_acct is not None:
            ads_diag, _ = await self._compute_ads_diagnostics(
                acct=ads_acct,
                date_from=date_from,
                date_to=date_to,
                limit=limit,
            )
        else:
            ads_diag = AdsAttributionDiagnostics(
                availability=ads_avail,  # type: ignore[arg-type]
            )

        # Build exact normalized identifier corroborations across catalogue duplicate SKUs, GA4, Ads
        sku_raw_groups, _ = await self._stewardship_repo.list_intra_store_duplicate_groups(
            source_code=source_code
        )
        dup_sku_set = {k for k, _ in sku_raw_groups}

        ga4_by_norm: dict[str, Ga4DiagnosticItem] = {}
        for item in (*ga4_diag.ambiguous_items, *ga4_diag.unmatched_items):
            norm = normalize_intra_store_identifier(item.item_id)
            if norm:
                ga4_by_norm[norm] = item

        ads_by_norm: dict[str, AdsDiagnosticItem] = {}
        for item in (*ads_diag.ambiguous_items, *ads_diag.unmatched_items):
            norm = normalize_intra_store_identifier(item.identifier)
            if norm:
                ads_by_norm[norm] = item

        all_candidate_keys = sorted(set(ga4_by_norm.keys()) | set(ads_by_norm.keys()))
        corroborations: list[CrossChannelIdentifierCorroboration] = []
        for norm_id in all_candidate_keys:
            in_cat_dup = norm_id in dup_sku_set
            g_item = ga4_by_norm.get(norm_id)
            a_item = ads_by_norm.get(norm_id)
            channel_tags: list[str] = []
            if in_cat_dup:
                channel_tags.append("catalogue_duplicate_sku")
            if g_item is not None:
                channel_tags.append(f"ga4_{g_item.attribution_status}")
            if a_item is not None:
                channel_tags.append(f"ads_{a_item.attribution_status}")
            if len(channel_tags) < 2:
                continue
            note = (
                "Exact normalized SKU matches an intra-store duplicate catalogue group "
                "causing ambiguous attribution across channels."
                if in_cat_dup
                else "Exact normalized identifier appears unmatched in both GA4 and Google Ads "
                "within the selected window; no equivalence with catalogue URLs is inferred."
            )
            corroborations.append(
                CrossChannelIdentifierCorroboration(
                    normalized_identifier=norm_id,
                    channels=tuple(channel_tags),
                    catalogue_duplicate_sku=in_cat_dup,
                    ga4_status=g_item.attribution_status if g_item else None,
                    ads_status=a_item.attribution_status if a_item else None,
                    ga4_revenue=g_item.item_revenue if g_item else None,
                    ads_cost=a_item.cost if a_item else None,
                    note=note,
                )
            )
        corroborations.sort(
            key=lambda c: (
                -(c.ga4_revenue or Decimal("0.00")),
                -(c.ads_cost or Decimal("0.00")),
                c.normalized_identifier,
            )
        )

        return AttributionQualityDiagnostics(
            source_code=meta.source_code,
            source_name=meta.source_name,
            date_from=date_from,
            date_to=date_to,
            gsc=gsc_diag,
            ga4=ga4_diag,
            ads=ads_diag,
            cross_channel_corroborations=tuple(corroborations[:limit]),
        )
