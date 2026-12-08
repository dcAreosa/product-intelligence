from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel

from product_intelligence.api.dependencies import StewardshipQueryServiceDep
from product_intelligence.domain.analytics import (
    Ga4ItemClassificationKind,
    Ga4ParentResolutionStatus,
)
from product_intelligence.domain.stewardship import (
    ChannelDiagnosticAvailability,
    DuplicateStructuralPattern,
    IntraStoreIdentifierFilter,
    IntraStoreIdentifierKind,
    StewardshipNotFoundError,
    StewardshipValidationError,
)

router = APIRouter(prefix="/stewardship", tags=["stewardship"])


class LocalizedAliasEvidenceResponse(BaseModel):
    """Active localized URL alias attached to a source product."""

    language_code: str
    normalized_path: str
    alias_type: str


class IntraStoreDuplicateMemberResponse(BaseModel):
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
    localized_aliases: list[LocalizedAliasEvidenceResponse]
    translation_map_languages: list[str]
    translation_map_size: int
    reconciliation_decision_count: int


class GroupAttributionImpactResponse(BaseModel):
    """Windowed GA4 and Ads ambiguous-attribution impact linked to a duplicate SKU group."""

    ga4_ambiguous_fact_rows: int
    ga4_items_viewed: int
    ga4_items_added_to_cart: int
    ga4_items_purchased: int
    ga4_withheld_revenue: Decimal
    ads_ambiguous_fact_rows: int
    ads_distinct_offers: int
    ads_impressions: int
    ads_clicks: int
    ads_withheld_cost: Decimal
    ads_conversions: Decimal
    ads_conversions_value: Decimal


class IntraStoreDuplicateGroupResponse(BaseModel):
    """Source-scoped duplicate SKU or external catalogue identifier group with evidence."""

    source_code: str
    identifier_kind: IntraStoreIdentifierKind
    normalized_value: str
    observed_values: list[str]
    member_count: int
    in_stock_member_count: int
    structural_pattern: DuplicateStructuralPattern
    pattern_explanation: str
    co_occurring_identifier_kinds: list[IntraStoreIdentifierKind]
    members: list[IntraStoreDuplicateMemberResponse]
    attribution_impact: GroupAttributionImpactResponse


class IntraStoreIdentityDiagnosticsResponse(BaseModel):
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
    has_more: bool
    groups: list[IntraStoreDuplicateGroupResponse]


class GscUnresolvedUrlDiagnosticResponse(BaseModel):
    """Unresolved product-like GSC URL with aggregated window materiality."""

    raw_page_url: str
    normalized_path: str
    observation_rows: int
    clicks: int
    impressions: int
    explanation: str


class GscAttributionDiagnosticsResponse(BaseModel):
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
    unresolved_urls: list[GscUnresolvedUrlDiagnosticResponse] = []


class Ga4DiagnosticMetricTotalsResponse(BaseModel):
    """Aggregated GA4 diagnostic materiality metrics."""

    items_viewed: int = 0
    items_added_to_cart: int = 0
    items_purchased: int = 0
    item_revenue: Decimal = Decimal("0.00")


class Ga4DiagnosticItemResponse(BaseModel):
    """Aggregated GA4 diagnostic item with classification and observed parent SKU evidence."""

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
    observed_parent_skus: list[str]
    parent_resolution_status: Ga4ParentResolutionStatus
    resolved_parent_canonical_id: int | None
    resolved_parent_title: str | None
    explanation: str


class Ga4AttributionDiagnosticsResponse(BaseModel):
    """GA4 attribution quality summary separating ambiguous, supplementary, and unmatched items."""

    availability: ChannelDiagnosticAvailability
    property_code: str | None = None
    display_name: str | None = None
    currency_code: str | None = None
    configured_classification_rules: int = 0
    ambiguous_distinct_item_ids: int = 0
    ambiguous_fact_rows: int = 0
    ambiguous_totals: Ga4DiagnosticMetricTotalsResponse = Ga4DiagnosticMetricTotalsResponse()
    supplementary_distinct_item_ids: int = 0
    supplementary_fact_rows: int = 0
    supplementary_totals: Ga4DiagnosticMetricTotalsResponse = Ga4DiagnosticMetricTotalsResponse()
    unmatched_unclassified_distinct_item_ids: int = 0
    unmatched_unclassified_fact_rows: int = 0
    unmatched_unclassified_totals: Ga4DiagnosticMetricTotalsResponse = (
        Ga4DiagnosticMetricTotalsResponse()
    )
    invalid_distinct_item_ids: int = 0
    invalid_fact_rows: int = 0
    invalid_totals: Ga4DiagnosticMetricTotalsResponse = Ga4DiagnosticMetricTotalsResponse()
    ambiguous_items: list[Ga4DiagnosticItemResponse] = []
    supplementary_items: list[Ga4DiagnosticItemResponse] = []
    unmatched_items: list[Ga4DiagnosticItemResponse] = []


class AdsDiagnosticMetricTotalsResponse(BaseModel):
    """Aggregated Google Ads Shopping diagnostic materiality metrics."""

    impressions: int = 0
    clicks: int = 0
    cost: Decimal = Decimal("0.00")
    conversions: Decimal = Decimal("0.000000")
    conversions_value: Decimal = Decimal("0.000000")


class AdsDiagnosticItemResponse(BaseModel):
    """Aggregated Ads Shopping ambiguous or unmatched identifier with distinct offer count."""

    identifier: str
    attribution_status: Literal["ambiguous", "unmatched"]
    distinct_offers: int
    feed_labels: list[str]
    observation_rows: int
    impressions: int
    clicks: int
    cost: Decimal
    conversions: Decimal
    conversions_value: Decimal
    explanation: str


class AdsBlankIdentifierSummaryResponse(BaseModel):
    """Aggregated Ads Shopping observations with blank product_item_id."""

    observation_rows: int
    impressions: int
    clicks: int
    cost: Decimal
    conversions: Decimal
    conversions_value: Decimal


class AdsAttributionDiagnosticsResponse(BaseModel):
    """Google Ads Shopping attribution quality summary and unresolved identifier lists."""

    availability: ChannelDiagnosticAvailability
    account_code: str | None = None
    display_name: str | None = None
    currency_code: str | None = None
    ambiguous_distinct_identifiers: int = 0
    ambiguous_distinct_offers: int = 0
    ambiguous_fact_rows: int = 0
    ambiguous_totals: AdsDiagnosticMetricTotalsResponse = AdsDiagnosticMetricTotalsResponse()
    unmatched_distinct_identifiers: int = 0
    unmatched_distinct_offers: int = 0
    unmatched_fact_rows: int = 0
    unmatched_totals: AdsDiagnosticMetricTotalsResponse = AdsDiagnosticMetricTotalsResponse()
    blank_item_id_summary: AdsBlankIdentifierSummaryResponse | None = None
    ambiguous_items: list[AdsDiagnosticItemResponse] = []
    unmatched_items: list[AdsDiagnosticItemResponse] = []


class CrossChannelIdentifierCorroborationResponse(BaseModel):
    """Exact normalized identifier corroboration across catalogue, GA4, and Ads diagnostics."""

    normalized_identifier: str
    channels: list[str]
    catalogue_duplicate_sku: bool
    ga4_status: str | None
    ads_status: str | None
    ga4_revenue: Decimal | None
    ads_cost: Decimal | None
    note: str


class AttributionQualityDiagnosticsResponse(BaseModel):
    """Unified source-scoped cross-channel attribution quality diagnostics."""

    source_code: str
    source_name: str
    date_from: date
    date_to: date
    gsc: GscAttributionDiagnosticsResponse
    ga4: Ga4AttributionDiagnosticsResponse
    ads: AdsAttributionDiagnosticsResponse
    cross_channel_corroborations: list[CrossChannelIdentifierCorroborationResponse]


def _handle_stewardship_error(exc: Exception) -> HTTPException:
    if isinstance(exc, StewardshipNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, StewardshipValidationError):
        return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc))
    raise exc


@router.get(
    "/intra-store-issues",
    response_model=IntraStoreIdentityDiagnosticsResponse,
    summary="Inspect source-scoped intra-store catalogue identity anomalies (read-only)",
)
async def get_intra_store_identity_issues(
    service: StewardshipQueryServiceDep,
    source_code: Annotated[str, Query(min_length=1, max_length=64)],
    identifier_kind: IntraStoreIdentifierFilter = "all",
    date_from: date | None = None,
    date_to: date | None = None,
    ga4_property: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    ads_account: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> IntraStoreIdentityDiagnosticsResponse:
    """Return read-only intra-store duplicate SKU and external catalogue ID diagnostics."""
    try:
        result = await service.get_intra_store_diagnostics(
            source_code=source_code.strip(),
            identifier_kind=identifier_kind,
            date_from=date_from,
            date_to=date_to,
            ga4_property_code=ga4_property.strip() if ga4_property else None,
            ads_account_code=ads_account.strip() if ads_account else None,
            limit=limit,
            offset=offset,
        )
    except (StewardshipNotFoundError, StewardshipValidationError) as exc:
        raise _handle_stewardship_error(exc) from exc

    return IntraStoreIdentityDiagnosticsResponse(
        source_code=result.source_code,
        source_name=result.source_name,
        total_source_products=result.total_source_products,
        external_id_unique_enforced=result.external_id_unique_enforced,
        duplicate_external_id_groups=result.duplicate_external_id_groups,
        duplicate_sku_group_count=result.duplicate_sku_group_count,
        duplicate_sku_product_count=result.duplicate_sku_product_count,
        duplicate_dcatalogo_id_group_count=result.duplicate_dcatalogo_id_group_count,
        duplicate_dcatalogo_id_product_count=result.duplicate_dcatalogo_id_product_count,
        suspected_localization_anomaly_groups=result.suspected_localization_anomaly_groups,
        duplicate_same_language_groups=result.duplicate_same_language_groups,
        date_from=result.date_from,
        date_to=result.date_to,
        ga4_property_code=result.ga4_property_code,
        ads_account_code=result.ads_account_code,
        ga4_currency_code=result.ga4_currency_code,
        ads_currency_code=result.ads_currency_code,
        total_ga4_withheld_revenue=result.total_ga4_withheld_revenue,
        total_ads_withheld_cost=result.total_ads_withheld_cost,
        total_groups=result.total_groups,
        limit=result.limit,
        offset=result.offset,
        has_more=(result.offset + len(result.groups)) < result.total_groups,
        groups=[
            IntraStoreDuplicateGroupResponse(
                source_code=g.source_code,
                identifier_kind=g.identifier_kind,
                normalized_value=g.normalized_value,
                observed_values=list(g.observed_values),
                member_count=g.member_count,
                in_stock_member_count=g.in_stock_member_count,
                structural_pattern=g.structural_pattern,
                pattern_explanation=g.pattern_explanation,
                co_occurring_identifier_kinds=list(g.co_occurring_identifier_kinds),
                members=[
                    IntraStoreDuplicateMemberResponse(
                        source_product_id=m.source_product_id,
                        canonical_product_id=m.canonical_product_id,
                        external_id=m.external_id,
                        sku=m.sku,
                        dcatalogo_id=m.dcatalogo_id,
                        title=m.title,
                        primary_thumbnail_url=m.primary_thumbnail_url,
                        status=m.status,
                        stock_status=m.stock_status,
                        stock_quantity=m.stock_quantity,
                        is_active=m.is_active,
                        language_code=m.language_code,
                        permalink=m.permalink,
                        active_alias_count=m.active_alias_count,
                        localized_aliases=[
                            LocalizedAliasEvidenceResponse(
                                language_code=a.language_code,
                                normalized_path=a.normalized_path,
                                alias_type=a.alias_type,
                            )
                            for a in m.localized_aliases
                        ],
                        translation_map_languages=list(m.translation_map_languages),
                        translation_map_size=m.translation_map_size,
                        reconciliation_decision_count=m.reconciliation_decision_count,
                    )
                    for m in g.members
                ],
                attribution_impact=GroupAttributionImpactResponse(
                    ga4_ambiguous_fact_rows=g.attribution_impact.ga4_ambiguous_fact_rows,
                    ga4_items_viewed=g.attribution_impact.ga4_items_viewed,
                    ga4_items_added_to_cart=g.attribution_impact.ga4_items_added_to_cart,
                    ga4_items_purchased=g.attribution_impact.ga4_items_purchased,
                    ga4_withheld_revenue=g.attribution_impact.ga4_withheld_revenue,
                    ads_ambiguous_fact_rows=g.attribution_impact.ads_ambiguous_fact_rows,
                    ads_distinct_offers=g.attribution_impact.ads_distinct_offers,
                    ads_impressions=g.attribution_impact.ads_impressions,
                    ads_clicks=g.attribution_impact.ads_clicks,
                    ads_withheld_cost=g.attribution_impact.ads_withheld_cost,
                    ads_conversions=g.attribution_impact.ads_conversions,
                    ads_conversions_value=g.attribution_impact.ads_conversions_value,
                ),
            )
            for g in result.groups
        ],
    )


@router.get(
    "/attribution-quality",
    response_model=AttributionQualityDiagnosticsResponse,
    summary="Inspect unified cross-channel attribution quality diagnostics (read-only)",
)
async def get_attribution_quality(
    service: StewardshipQueryServiceDep,
    source_code: Annotated[str, Query(min_length=1, max_length=64)],
    date_from: Annotated[date, Query()],
    date_to: Annotated[date, Query()],
    gsc_property: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    ga4_property: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    ads_account: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> AttributionQualityDiagnosticsResponse:
    """Return read-only GSC, GA4, and Ads attribution quality diagnostics for a store and window."""
    try:
        result = await service.get_attribution_quality_diagnostics(
            source_code=source_code.strip(),
            date_from=date_from,
            date_to=date_to,
            gsc_property_code=gsc_property.strip() if gsc_property else None,
            ga4_property_code=ga4_property.strip() if ga4_property else None,
            ads_account_code=ads_account.strip() if ads_account else None,
            limit=limit,
        )
    except (StewardshipNotFoundError, StewardshipValidationError) as exc:
        raise _handle_stewardship_error(exc) from exc

    def _to_ga4_totals(t: object) -> Ga4DiagnosticMetricTotalsResponse:
        return Ga4DiagnosticMetricTotalsResponse(
            items_viewed=t.items_viewed,  # type: ignore[attr-defined]
            items_added_to_cart=t.items_added_to_cart,  # type: ignore[attr-defined]
            items_purchased=t.items_purchased,  # type: ignore[attr-defined]
            item_revenue=t.item_revenue,  # type: ignore[attr-defined]
        )

    def _to_ga4_item(i: object) -> Ga4DiagnosticItemResponse:
        return Ga4DiagnosticItemResponse(
            item_id=i.item_id,  # type: ignore[attr-defined]
            attribution_status=i.attribution_status,  # type: ignore[attr-defined]
            item_classification=i.item_classification,  # type: ignore[attr-defined]
            classification_rule_name=i.classification_rule_name,  # type: ignore[attr-defined]
            classification_label=i.classification_label,  # type: ignore[attr-defined]
            classification_provenance=i.classification_provenance,  # type: ignore[attr-defined]
            observation_rows=i.observation_rows,  # type: ignore[attr-defined]
            items_viewed=i.items_viewed,  # type: ignore[attr-defined]
            items_added_to_cart=i.items_added_to_cart,  # type: ignore[attr-defined]
            items_purchased=i.items_purchased,  # type: ignore[attr-defined]
            item_revenue=i.item_revenue,  # type: ignore[attr-defined]
            observed_parent_skus=list(i.observed_parent_skus),  # type: ignore[attr-defined]
            parent_resolution_status=i.parent_resolution_status,  # type: ignore[attr-defined]
            resolved_parent_canonical_id=i.resolved_parent_canonical_id,  # type: ignore[attr-defined]
            resolved_parent_title=i.resolved_parent_title,  # type: ignore[attr-defined]
            explanation=i.explanation,  # type: ignore[attr-defined]
        )

    def _to_ads_totals(t: object) -> AdsDiagnosticMetricTotalsResponse:
        return AdsDiagnosticMetricTotalsResponse(
            impressions=t.impressions,  # type: ignore[attr-defined]
            clicks=t.clicks,  # type: ignore[attr-defined]
            cost=t.cost,  # type: ignore[attr-defined]
            conversions=t.conversions,  # type: ignore[attr-defined]
            conversions_value=t.conversions_value,  # type: ignore[attr-defined]
        )

    def _to_ads_item(i: object) -> AdsDiagnosticItemResponse:
        return AdsDiagnosticItemResponse(
            identifier=i.identifier,  # type: ignore[attr-defined]
            attribution_status=i.attribution_status,  # type: ignore[attr-defined]
            distinct_offers=i.distinct_offers,  # type: ignore[attr-defined]
            feed_labels=list(i.feed_labels),  # type: ignore[attr-defined]
            observation_rows=i.observation_rows,  # type: ignore[attr-defined]
            impressions=i.impressions,  # type: ignore[attr-defined]
            clicks=i.clicks,  # type: ignore[attr-defined]
            cost=i.cost,  # type: ignore[attr-defined]
            conversions=i.conversions,  # type: ignore[attr-defined]
            conversions_value=i.conversions_value,  # type: ignore[attr-defined]
            explanation=i.explanation,  # type: ignore[attr-defined]
        )

    return AttributionQualityDiagnosticsResponse(
        source_code=result.source_code,
        source_name=result.source_name,
        date_from=result.date_from,
        date_to=result.date_to,
        gsc=GscAttributionDiagnosticsResponse(
            availability=result.gsc.availability,
            property_code=result.gsc.property_code,
            display_name=result.gsc.display_name,
            fallback_matching_enabled=result.gsc.fallback_matching_enabled,
            matched_url_count=result.gsc.matched_url_count,
            non_product_url_count=result.gsc.non_product_url_count,
            unresolved_product_url_count=result.gsc.unresolved_product_url_count,
            unresolved_fact_rows=result.gsc.unresolved_fact_rows,
            unresolved_clicks=result.gsc.unresolved_clicks,
            unresolved_impressions=result.gsc.unresolved_impressions,
            unresolved_urls=[
                GscUnresolvedUrlDiagnosticResponse(
                    raw_page_url=u.raw_page_url,
                    normalized_path=u.normalized_path,
                    observation_rows=u.observation_rows,
                    clicks=u.clicks,
                    impressions=u.impressions,
                    explanation=u.explanation,
                )
                for u in result.gsc.unresolved_urls
            ],
        ),
        ga4=Ga4AttributionDiagnosticsResponse(
            availability=result.ga4.availability,
            property_code=result.ga4.property_code,
            display_name=result.ga4.display_name,
            currency_code=result.ga4.currency_code,
            configured_classification_rules=result.ga4.configured_classification_rules,
            ambiguous_distinct_item_ids=result.ga4.ambiguous_distinct_item_ids,
            ambiguous_fact_rows=result.ga4.ambiguous_fact_rows,
            ambiguous_totals=_to_ga4_totals(result.ga4.ambiguous_totals),
            supplementary_distinct_item_ids=result.ga4.supplementary_distinct_item_ids,
            supplementary_fact_rows=result.ga4.supplementary_fact_rows,
            supplementary_totals=_to_ga4_totals(result.ga4.supplementary_totals),
            unmatched_unclassified_distinct_item_ids=(
                result.ga4.unmatched_unclassified_distinct_item_ids
            ),
            unmatched_unclassified_fact_rows=result.ga4.unmatched_unclassified_fact_rows,
            unmatched_unclassified_totals=_to_ga4_totals(result.ga4.unmatched_unclassified_totals),
            invalid_distinct_item_ids=result.ga4.invalid_distinct_item_ids,
            invalid_fact_rows=result.ga4.invalid_fact_rows,
            invalid_totals=_to_ga4_totals(result.ga4.invalid_totals),
            ambiguous_items=[_to_ga4_item(i) for i in result.ga4.ambiguous_items],
            supplementary_items=[_to_ga4_item(i) for i in result.ga4.supplementary_items],
            unmatched_items=[_to_ga4_item(i) for i in result.ga4.unmatched_items],
        ),
        ads=AdsAttributionDiagnosticsResponse(
            availability=result.ads.availability,
            account_code=result.ads.account_code,
            display_name=result.ads.display_name,
            currency_code=result.ads.currency_code,
            ambiguous_distinct_identifiers=result.ads.ambiguous_distinct_identifiers,
            ambiguous_distinct_offers=result.ads.ambiguous_distinct_offers,
            ambiguous_fact_rows=result.ads.ambiguous_fact_rows,
            ambiguous_totals=_to_ads_totals(result.ads.ambiguous_totals),
            unmatched_distinct_identifiers=result.ads.unmatched_distinct_identifiers,
            unmatched_distinct_offers=result.ads.unmatched_distinct_offers,
            unmatched_fact_rows=result.ads.unmatched_fact_rows,
            unmatched_totals=_to_ads_totals(result.ads.unmatched_totals),
            blank_item_id_summary=(
                AdsBlankIdentifierSummaryResponse(
                    observation_rows=result.ads.blank_item_id_summary.observation_rows,
                    impressions=result.ads.blank_item_id_summary.impressions,
                    clicks=result.ads.blank_item_id_summary.clicks,
                    cost=result.ads.blank_item_id_summary.cost,
                    conversions=result.ads.blank_item_id_summary.conversions,
                    conversions_value=result.ads.blank_item_id_summary.conversions_value,
                )
                if result.ads.blank_item_id_summary is not None
                else None
            ),
            ambiguous_items=[_to_ads_item(i) for i in result.ads.ambiguous_items],
            unmatched_items=[_to_ads_item(i) for i in result.ads.unmatched_items],
        ),
        cross_channel_corroborations=[
            CrossChannelIdentifierCorroborationResponse(
                normalized_identifier=c.normalized_identifier,
                channels=list(c.channels),
                catalogue_duplicate_sku=c.catalogue_duplicate_sku,
                ga4_status=c.ga4_status,
                ads_status=c.ads_status,
                ga4_revenue=c.ga4_revenue,
                ads_cost=c.ads_cost,
                note=c.note,
            )
            for c in result.cross_channel_corroborations
        ],
    )
