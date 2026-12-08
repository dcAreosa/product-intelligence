"""SQLAlchemy read adapter for Google Ads accounts, SKU attribution, and Shopping slices."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from product_intelligence.domain.ads import (
    ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
    ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
    AdsCatalogCandidate,
    build_ads_sku_index,
    compute_cpc_decimal,
    compute_roas,
    micros_to_currency_decimal,
    resolve_ads_product_sku,
)
from product_intelligence.domain.ads import (
    compute_ctr as compute_ads_ctr,
)
from product_intelligence.domain.gsc import GscNotFoundError, GscValidationError
from product_intelligence.domain.intelligence import (
    IntelligencePropertyOption,
    ProductAdsDailyPoint,
    ProductAdsFeedRow,
    ProductAdsPerformance,
    SourceAvailabilityStatus,
)
from product_intelligence.domain.intelligence_calculations import AdsSpAgg, TargetAdsSliceInput
from product_intelligence.domain.intelligence_ports import (
    AdsDetailReadResult,
    AdsIntelligenceReader,
    AdsSliceReadResult,
    AdsSourceAggregation,
    AnalyticalReadContext,
)
from product_intelligence.domain.quality import AdsQualityStats
from product_intelligence.domain.sync import DateInterval
from product_intelligence.domain.sync_planning import (
    intersect_coverage_intervals,
    merge_coverage_intervals,
)
from product_intelligence.infrastructure.db.catalog_lookups import load_ads_catalog_candidates
from product_intelligence.infrastructure.db.intelligence.read_session import (
    require_sqlalchemy_context,
)
from product_intelligence.infrastructure.db.models import (
    AdsAccountModel,
    AdsCampaignDailyFactModel,
    AdsImportRunModel,
    AdsProductDailyFactModel,
)


def _empty_ads_performance(
    *,
    availability: SourceAvailabilityStatus,
    acc: AdsAccountModel | None,
    ambiguous_skus: tuple[str, ...] = (),
) -> ProductAdsPerformance:
    return ProductAdsPerformance(
        availability=availability,
        currency_code=acc.currency_code if acc else None,
        time_zone=acc.time_zone if acc else None,
        impressions=None,
        clicks=None,
        cost=None,
        conversions=None,
        conversion_value=None,
        ctr=None,
        cpc=None,
        roas=None,
        daily_trend=(),
        feed_breakdown=(),
        matched_skus=(),
        ambiguous_skus=ambiguous_skus,
    )


class SqlAlchemyAdsIntelligenceReader(AdsIntelligenceReader):
    """Read-only SQLAlchemy adapter for Google Ads accounts and Shopping fact queries."""

    async def list_account_options(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_code: str | None,
    ) -> tuple[IntelligencePropertyOption, ...]:
        session = require_sqlalchemy_context(ctx).session
        ads_models = (
            await session.scalars(
                select(AdsAccountModel).order_by(
                    AdsAccountModel.is_preferred.desc(),
                    case(
                        (AdsAccountModel.lifecycle_status == "active", 0),
                        else_=1,
                    ),
                    AdsAccountModel.account_code.asc(),
                )
            )
        ).all()
        matching = [
            m for m in ads_models if source_code is None or source_code in m.eligible_source_codes
        ]
        if not matching:
            return ()

        acct_ids = [m.id for m in matching]
        currency_by_acct = {m.id: m.currency_code for m in matching}
        run_rows = (
            await session.execute(
                select(
                    AdsImportRunModel.account_id,
                    AdsImportRunModel.report_type,
                    AdsImportRunModel.date_start,
                    AdsImportRunModel.date_end,
                    AdsImportRunModel.finished_at,
                    AdsImportRunModel.started_at,
                ).where(
                    AdsImportRunModel.account_id.in_(acct_ids),
                    AdsImportRunModel.status == "succeeded",
                )
            )
        ).all()
        camp_by_acct: dict[int, list[DateInterval]] = defaultdict(list)
        prod_by_acct: dict[int, list[DateInterval]] = defaultdict(list)
        last_ok_by_acct: dict[int, datetime] = {}
        for row in run_rows:
            aid = int(row.account_id)
            iv = DateInterval(start=row.date_start, end=row.date_end)
            if row.report_type in ("campaign", "all"):
                camp_by_acct[aid].append(iv)
            if row.report_type in ("product", "all"):
                prod_by_acct[aid].append(iv)
            ts = row.finished_at or row.started_at
            if ts is not None and (aid not in last_ok_by_acct or ts > last_ok_by_acct[aid]):
                last_ok_by_acct[aid] = ts

        camp_max_rows = (
            await session.execute(
                select(
                    AdsCampaignDailyFactModel.account_id,
                    AdsCampaignDailyFactModel.currency_code,
                    func.max(AdsCampaignDailyFactModel.report_date),
                )
                .where(
                    AdsCampaignDailyFactModel.account_id.in_(acct_ids),
                    AdsCampaignDailyFactModel.report_definition
                    == ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
                )
                .group_by(
                    AdsCampaignDailyFactModel.account_id,
                    AdsCampaignDailyFactModel.currency_code,
                )
            )
        ).all()
        prod_max_rows = (
            await session.execute(
                select(
                    AdsProductDailyFactModel.account_id,
                    AdsProductDailyFactModel.currency_code,
                    func.max(AdsProductDailyFactModel.report_date),
                )
                .where(
                    AdsProductDailyFactModel.account_id.in_(acct_ids),
                    AdsProductDailyFactModel.report_definition
                    == ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
                )
                .group_by(
                    AdsProductDailyFactModel.account_id,
                    AdsProductDailyFactModel.currency_code,
                )
            )
        ).all()
        max_fact_by_acct: dict[int, date] = {}
        for r in (*camp_max_rows, *prod_max_rows):
            aid = int(r[0])
            d_val: date | None = r[2]
            if (
                d_val is not None
                and r[1] == currency_by_acct.get(aid)
                and (aid not in max_fact_by_acct or d_val > max_fact_by_acct[aid])
            ):
                max_fact_by_acct[aid] = d_val

        options: list[IntelligencePropertyOption] = []
        for m in matching:
            camp_ivs = merge_coverage_intervals(camp_by_acct.get(m.id, ()))
            prod_ivs = merge_coverage_intervals(prod_by_acct.get(m.id, ()))
            combined = intersect_coverage_intervals(camp_ivs, prod_ivs)
            options.append(
                IntelligencePropertyOption(
                    property_code=m.account_code,
                    display_name=m.display_name,
                    source_kind=m.source_kind,
                    eligible_source_codes=tuple(str(c) for c in m.eligible_source_codes),
                    currency_code=m.currency_code,
                    ga4_property_id=m.customer_id,
                    lifecycle_status=m.lifecycle_status,
                    is_preferred=bool(m.is_preferred),
                    reporting_timezone=m.time_zone,
                    coverage_start_date=combined[0].start if combined else None,
                    coverage_end_date=combined[-1].end if combined else None,
                    coverage_intervals=combined,
                    max_observed_fact_date=max_fact_by_acct.get(m.id),
                    last_succeeded_import_at=last_ok_by_acct.get(m.id),
                )
            )
        return tuple(options)

    async def aggregate_for_source(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_code: str,
        ads_account_code: str | None,
        date_from: date,
        date_to: date,
    ) -> AdsSourceAggregation:
        session = require_sqlalchemy_context(ctx).session
        acc, status, import_status, camp_note = await self._load_account_and_status(
            session=session,
            source_code=source_code,
            ads_account_code=ads_account_code,
            date_from=date_from,
            date_to=date_to,
        )
        empty_q = AdsQualityStats(
            account_code=acc.account_code if acc else None,
            customer_id=acc.customer_id if acc else None,
            currency_code=acc.currency_code if acc else None,
            time_zone=acc.time_zone if acc else None,
            import_status=import_status,
            campaign_vs_product_cost_note=camp_note,
        )
        if acc is None or status.state != "matched_available":
            return AdsSourceAggregation(
                availability=status,
                by_sp={},
                ambiguous_sp_ids=set(),
                quality_stats=empty_q,
            )

        sku_index = await self._load_sku_index(session, list(acc.eligible_source_codes))
        by_sp, ambig_sp_to_skus, qstats, _ = await self._resolve_grouped_window(
            session=session,
            acc=acc,
            sku_index=sku_index,
            date_from=date_from,
            date_to=date_to,
            import_status=import_status,
            camp_vs_prod_note=camp_note,
        )
        ambig_sp_ids = set(ambig_sp_to_skus.keys())
        if not by_sp:
            return AdsSourceAggregation(
                availability=SourceAvailabilityStatus(
                    state="observations_unmatched",
                    source_kind=status.source_kind,
                    property_code=status.property_code,
                    last_import_at=status.last_import_at,
                    last_import_status=status.last_import_status,
                    latest_data_date=status.latest_data_date,
                    note=(
                        "Google Ads product observations exist in this window, "
                        "but none matched this source."
                    ),
                    external_property_id=status.external_property_id,
                    lifecycle_status=status.lifecycle_status,
                    is_preferred=status.is_preferred,
                ),
                by_sp={},
                ambiguous_sp_ids=ambig_sp_ids,
                quality_stats=qstats,
            )
        return AdsSourceAggregation(
            availability=status,
            by_sp=by_sp,
            ambiguous_sp_ids=ambig_sp_ids,
            quality_stats=qstats,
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
        catalog_currency: str = "EUR",
    ) -> AdsDetailReadResult:
        session = require_sqlalchemy_context(ctx).session
        acc, status, import_status, camp_note = await self._load_account_and_status(
            session=session,
            source_code=source_code,
            ads_account_code=ads_account_code,
            date_from=date_from,
            date_to=date_to,
        )
        empty_q = AdsQualityStats(
            account_code=acc.account_code if acc else None,
            customer_id=acc.customer_id if acc else None,
            currency_code=acc.currency_code if acc else None,
            time_zone=acc.time_zone if acc else None,
            import_status=import_status,
            campaign_vs_product_cost_note=camp_note,
        )
        if acc is None or status.state != "matched_available":
            return AdsDetailReadResult(
                performance=_empty_ads_performance(availability=status, acc=acc),
                quality_stats=empty_q,
            )

        ads_currency_ok = acc.currency_code.upper() == catalog_currency.upper()

        sku_index = await self._load_sku_index(session, list(acc.eligible_source_codes))
        by_sp, ambig_sp_to_skus, qstats, matched_raw_map = await self._resolve_grouped_window(
            session=session,
            acc=acc,
            sku_index=sku_index,
            date_from=date_from,
            date_to=date_to,
            import_status=import_status,
            camp_vs_prod_note=camp_note,
        )

        target_ambig_skus = tuple(
            sorted({sku for sp_id in target_sp_ids for sku in ambig_sp_to_skus.get(sp_id, ())})
        )
        qstats = replace(qstats, product_ambiguous_skus=target_ambig_skus)
        matched_raw_ids = sorted(
            raw_id for raw_id, (sp_id, _) in matched_raw_map.items() if sp_id in target_sp_ids
        )
        matched_skus = tuple(
            sorted(
                {
                    norm_sku
                    for sp_id, norm_sku in matched_raw_map.values()
                    if sp_id in target_sp_ids and norm_sku
                }
            )
        )

        if not matched_raw_ids:
            if target_ambig_skus:
                sku_list = ", ".join(target_ambig_skus)
                return AdsDetailReadResult(
                    performance=_empty_ads_performance(
                        availability=SourceAvailabilityStatus(
                            state="observations_unmatched",
                            source_kind=status.source_kind,
                            property_code=status.property_code,
                            last_import_at=status.last_import_at,
                            last_import_status=status.last_import_status,
                            latest_data_date=status.latest_data_date,
                            note=(
                                f"Google Ads observations exist for SKU ({sku_list}), but "
                                "attribution is withheld because multiple catalog products share "
                                "that SKU."
                            ),
                            external_property_id=status.external_property_id,
                            lifecycle_status=status.lifecycle_status,
                            is_preferred=status.is_preferred,
                        ),
                        acc=acc,
                        ambiguous_skus=target_ambig_skus,
                    ),
                    quality_stats=qstats,
                )
            return AdsDetailReadResult(
                performance=_empty_ads_performance(
                    availability=SourceAvailabilityStatus(
                        state="no_observations_in_window",
                        source_kind=status.source_kind,
                        property_code=status.property_code,
                        last_import_at=status.last_import_at,
                        last_import_status=status.last_import_status,
                        latest_data_date=status.latest_data_date,
                        note=(
                            "No Google Ads Shopping observations recorded for this product "
                            "in the selected window."
                        ),
                        external_property_id=status.external_property_id,
                        lifecycle_status=status.lifecycle_status,
                        is_preferred=status.is_preferred,
                    ),
                    acc=acc,
                ),
                quality_stats=qstats,
            )

        tot_impr = sum(by_sp[sp].impressions for sp in target_sp_ids if sp in by_sp)
        tot_clicks = sum(by_sp[sp].clicks for sp in target_sp_ids if sp in by_sp)
        tot_cost_micros = sum(by_sp[sp].cost_micros for sp in target_sp_ids if sp in by_sp)
        tot_conv = sum(
            (by_sp[sp].conversions for sp in target_sp_ids if sp in by_sp),
            Decimal("0.000000"),
        )
        tot_conv_val = sum(
            (by_sp[sp].conversion_value for sp in target_sp_ids if sp in by_sp),
            Decimal("0.000000"),
        )

        daily_rows = (
            await session.execute(
                select(
                    AdsProductDailyFactModel.report_date,
                    func.sum(AdsProductDailyFactModel.impressions).label("impressions"),
                    func.sum(AdsProductDailyFactModel.clicks).label("clicks"),
                    func.sum(AdsProductDailyFactModel.cost_micros).label("cost_micros"),
                    func.sum(AdsProductDailyFactModel.conversions).label("conversions"),
                    func.sum(AdsProductDailyFactModel.conversions_value).label("conversions_value"),
                )
                .where(
                    AdsProductDailyFactModel.account_id == acc.id,
                    AdsProductDailyFactModel.report_definition
                    == ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
                    AdsProductDailyFactModel.currency_code == acc.currency_code,
                    AdsProductDailyFactModel.report_date >= date_from,
                    AdsProductDailyFactModel.report_date <= date_to,
                    AdsProductDailyFactModel.product_item_id.in_(matched_raw_ids),
                )
                .group_by(AdsProductDailyFactModel.report_date)
                .order_by(AdsProductDailyFactModel.report_date.asc())
            )
        ).all()

        feed_rows = (
            await session.execute(
                select(
                    AdsProductDailyFactModel.merchant_id,
                    AdsProductDailyFactModel.product_language,
                    AdsProductDailyFactModel.product_feed_label,
                    func.sum(AdsProductDailyFactModel.impressions).label("impressions"),
                    func.sum(AdsProductDailyFactModel.clicks).label("clicks"),
                    func.sum(AdsProductDailyFactModel.cost_micros).label("cost_micros"),
                    func.sum(AdsProductDailyFactModel.conversions).label("conversions"),
                    func.sum(AdsProductDailyFactModel.conversions_value).label("conversions_value"),
                )
                .where(
                    AdsProductDailyFactModel.account_id == acc.id,
                    AdsProductDailyFactModel.report_definition
                    == ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
                    AdsProductDailyFactModel.currency_code == acc.currency_code,
                    AdsProductDailyFactModel.report_date >= date_from,
                    AdsProductDailyFactModel.report_date <= date_to,
                    AdsProductDailyFactModel.product_item_id.in_(matched_raw_ids),
                )
                .group_by(
                    AdsProductDailyFactModel.merchant_id,
                    AdsProductDailyFactModel.product_language,
                    AdsProductDailyFactModel.product_feed_label,
                )
                .order_by(
                    func.sum(AdsProductDailyFactModel.cost_micros).desc(),
                    AdsProductDailyFactModel.product_feed_label.asc(),
                    AdsProductDailyFactModel.product_language.asc(),
                )
            )
        ).all()

        daily_trend = tuple(
            ProductAdsDailyPoint(
                report_date=r.report_date,
                impressions=int(r.impressions or 0),
                clicks=int(r.clicks or 0),
                cost=(
                    micros_to_currency_decimal(int(r.cost_micros or 0)) if ads_currency_ok else None
                ),
                conversions=Decimal(str(r.conversions)),
                conversion_value=(Decimal(str(r.conversions_value)) if ads_currency_ok else None),
            )
            for r in daily_rows
        )
        feed_breakdown = tuple(
            ProductAdsFeedRow(
                merchant_id=str(r.merchant_id),
                product_language=str(r.product_language),
                product_feed_label=str(r.product_feed_label),
                impressions=int(r.impressions or 0),
                clicks=int(r.clicks or 0),
                cost=(
                    micros_to_currency_decimal(int(r.cost_micros or 0)) if ads_currency_ok else None
                ),
                conversions=Decimal(str(r.conversions)),
                conversion_value=(Decimal(str(r.conversions_value)) if ads_currency_ok else None),
                ctr=compute_ads_ctr(int(r.clicks or 0), int(r.impressions or 0)),
                cpc=(
                    compute_cpc_decimal(int(r.cost_micros or 0), int(r.clicks or 0))
                    if ads_currency_ok
                    else None
                ),
                roas=(
                    compute_roas(Decimal(str(r.conversions_value)), int(r.cost_micros or 0))
                    if ads_currency_ok
                    else None
                ),
            )
            for r in feed_rows
        )

        return AdsDetailReadResult(
            performance=ProductAdsPerformance(
                availability=status,
                currency_code=acc.currency_code,
                time_zone=acc.time_zone,
                impressions=tot_impr,
                clicks=tot_clicks,
                cost=(micros_to_currency_decimal(tot_cost_micros) if ads_currency_ok else None),
                conversions=tot_conv,
                conversion_value=tot_conv_val if ads_currency_ok else None,
                ctr=compute_ads_ctr(tot_clicks, tot_impr),
                cpc=(compute_cpc_decimal(tot_cost_micros, tot_clicks) if ads_currency_ok else None),
                roas=(compute_roas(tot_conv_val, tot_cost_micros) if ads_currency_ok else None),
                daily_trend=daily_trend,
                feed_breakdown=feed_breakdown,
                matched_skus=matched_skus,
                ambiguous_skus=target_ambig_skus,
            ),
            quality_stats=qstats,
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
        sql_ctx = require_sqlalchemy_context(ctx)
        session = sql_ctx.session
        cache = sql_ctx.cache

        (
            ads_acc,
            ads_prop_status,
            ads_import_status,
            ads_camp_note,
        ) = await self._load_account_and_status(
            session=session,
            source_code=source_code,
            ads_account_code=ads_account_code,
            date_from=date_from,
            date_to=date_to,
        )
        ads_min_date: date | None = None
        ads_max_date: date | None = None
        ads_qstats = AdsQualityStats(
            account_code=ads_acc.account_code if ads_acc else None,
            customer_id=ads_acc.customer_id if ads_acc else None,
            currency_code=ads_acc.currency_code if ads_acc else None,
            time_zone=ads_acc.time_zone if ads_acc else None,
            import_status=ads_import_status,
            campaign_vs_product_cost_note=ads_camp_note,
        )
        ads_acc_map: dict[int, TargetAdsSliceInput] = {
            t_idx: TargetAdsSliceInput(ambiguous_skus=set()) for t_idx in target_indices
        }
        source_ads_by_sp: dict[int, AdsSpAgg] | None = {} if collect_source_maps else None
        source_ads_ambig_sp: set[int] | None = set() if collect_source_maps else None
        all_ads_ambig_skus: set[str] = set()

        if ads_acc is not None:
            ads_bounds = (
                await session.execute(
                    select(
                        func.min(AdsProductDailyFactModel.report_date),
                        func.max(AdsProductDailyFactModel.report_date),
                    ).where(
                        AdsProductDailyFactModel.account_id == ads_acc.id,
                        AdsProductDailyFactModel.report_definition
                        == ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
                        AdsProductDailyFactModel.currency_code == ads_acc.currency_code,
                    )
                )
            ).one()
            ads_min_date, ads_max_date = ads_bounds[0], ads_bounds[1]

        if ads_acc is not None and ads_prop_status.state == "matched_available":
            if cache.ads_sku_index is None:
                cache.ads_sku_index = await self._load_sku_index(
                    session, list(ads_acc.eligible_source_codes)
                )
            (
                by_sp_ads,
                ambig_sp_to_skus,
                ads_qstats,
                matched_raw_map,
            ) = await self._resolve_grouped_window(
                session=session,
                acc=ads_acc,
                sku_index=cache.ads_sku_index,
                date_from=date_from,
                date_to=date_to,
                import_status=ads_import_status,
                camp_vs_prod_note=ads_camp_note,
            )
            if source_ads_by_sp is not None:
                source_ads_by_sp.update(by_sp_ads)
            if source_ads_ambig_sp is not None:
                source_ads_ambig_sp.update(ambig_sp_to_skus.keys())

            for sp_id, skus in ambig_sp_to_skus.items():
                for t_idx in sp_to_target_indices.get(sp_id, []):
                    amb_set = ads_acc_map[t_idx].ambiguous_skus
                    assert amb_set is not None
                    amb_set.update(skus)
                    all_ads_ambig_skus.update(skus)
            ads_qstats = replace(
                ads_qstats, product_ambiguous_skus=tuple(sorted(all_ads_ambig_skus))
            )

            matched_raw_to_indices: dict[str, list[int]] = {}
            for raw_id, (sp_id, _) in matched_raw_map.items():
                t_indices = sp_to_target_indices.get(sp_id, [])
                if t_indices:
                    matched_raw_to_indices[raw_id] = t_indices

            for sp_id, sp_agg in by_sp_ads.items():
                for t_idx in sp_to_target_indices.get(sp_id, []):
                    ad_t = ads_acc_map[t_idx]
                    ad_t.impressions += sp_agg.impressions
                    ad_t.clicks += sp_agg.clicks
                    ad_t.cost_micros += sp_agg.cost_micros
                    ad_t.conversions += sp_agg.conversions
                    ad_t.conversion_value += sp_agg.conversion_value
                    ad_t.matched_rows += 1

            if matched_raw_to_indices:
                ad_trend_rows = (
                    await session.execute(
                        select(
                            AdsProductDailyFactModel.product_item_id,
                            AdsProductDailyFactModel.report_date,
                            func.sum(AdsProductDailyFactModel.impressions).label("impressions"),
                            func.sum(AdsProductDailyFactModel.clicks).label("clicks"),
                            func.sum(AdsProductDailyFactModel.cost_micros).label("cost_micros"),
                            func.sum(AdsProductDailyFactModel.conversions).label("conversions"),
                            func.sum(AdsProductDailyFactModel.conversions_value).label(
                                "conversions_value"
                            ),
                        )
                        .where(
                            AdsProductDailyFactModel.account_id == ads_acc.id,
                            AdsProductDailyFactModel.report_definition
                            == ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
                            AdsProductDailyFactModel.currency_code == ads_acc.currency_code,
                            AdsProductDailyFactModel.report_date >= date_from,
                            AdsProductDailyFactModel.report_date <= date_to,
                            AdsProductDailyFactModel.product_item_id.in_(
                                list(matched_raw_to_indices.keys())
                            ),
                        )
                        .group_by(
                            AdsProductDailyFactModel.product_item_id,
                            AdsProductDailyFactModel.report_date,
                        )
                        .order_by(AdsProductDailyFactModel.report_date.asc())
                    )
                ).all()
                for fact in ad_trend_rows:
                    for t_idx in matched_raw_to_indices.get(str(fact.product_item_id), []):
                        d_map = ads_acc_map[t_idx].ensure_daily()
                        bucket = d_map.get(fact.report_date)
                        impr_v = int(fact.impressions or 0)
                        clicks_v = int(fact.clicks or 0)
                        cost_v = int(fact.cost_micros or 0)
                        conv_v = Decimal(str(fact.conversions))
                        cval_v = Decimal(str(fact.conversions_value))
                        if bucket is None:
                            d_map[fact.report_date] = [impr_v, clicks_v, cost_v, conv_v, cval_v]
                        else:
                            bucket[0] = int(bucket[0]) + impr_v
                            bucket[1] = int(bucket[1]) + clicks_v
                            bucket[2] = int(bucket[2]) + cost_v
                            bucket[3] = Decimal(str(bucket[3])) + conv_v
                            bucket[4] = Decimal(str(bucket[4])) + cval_v

        return AdsSliceReadResult(
            account_code=ads_acc.account_code if ads_acc else None,
            time_zone=ads_acc.time_zone if ads_acc else None,
            currency_code=ads_acc.currency_code if ads_acc else None,
            availability=ads_prop_status,
            imported_min_date=ads_min_date,
            imported_max_date=ads_max_date,
            quality_stats=ads_qstats,
            per_target=ads_acc_map,
            source_by_sp=source_ads_by_sp,
            source_ambiguous_sp_ids=source_ads_ambig_sp,
        )

    async def _load_account_and_status(
        self,
        *,
        session: AsyncSession,
        source_code: str,
        ads_account_code: str | None,
        date_from: date,
        date_to: date,
    ) -> tuple[AdsAccountModel | None, SourceAvailabilityStatus, str | None, str | None]:
        if ads_account_code is not None:
            acc = await session.scalar(
                select(AdsAccountModel).where(AdsAccountModel.account_code == ads_account_code)
            )
            if acc is None:
                raise GscNotFoundError(f"Google Ads account '{ads_account_code}' was not found.")
            if source_code not in acc.eligible_source_codes:
                raise GscValidationError(
                    f"Google Ads account '{ads_account_code}' is not compatible "
                    f"with source '{source_code}'."
                )
        else:
            all_accs = (
                await session.scalars(
                    select(AdsAccountModel).order_by(
                        AdsAccountModel.is_preferred.desc(),
                        case(
                            (AdsAccountModel.lifecycle_status == "active", 0),
                            else_=1,
                        ),
                        AdsAccountModel.account_code.asc(),
                    )
                )
            ).all()
            matching = [a for a in all_accs if source_code in a.eligible_source_codes]
            if not matching:
                return (
                    None,
                    SourceAvailabilityStatus(
                        state="not_configured",
                        source_kind=None,
                        property_code=None,
                        last_import_at=None,
                        last_import_status=None,
                        latest_data_date=None,
                        note=f"No compatible Google Ads account is configured for '{source_code}'.",
                    ),
                    None,
                    None,
                )
            acc = matching[0]

        latest_run = await session.scalar(
            select(AdsImportRunModel)
            .where(
                AdsImportRunModel.account_id == acc.id,
                AdsImportRunModel.report_type.in_(("product", "all")),
            )
            .order_by(
                AdsImportRunModel.started_at.desc(),
                AdsImportRunModel.id.desc(),
            )
            .limit(1)
        )
        if latest_run is None:
            latest_run = await session.scalar(
                select(AdsImportRunModel)
                .where(AdsImportRunModel.account_id == acc.id)
                .order_by(
                    AdsImportRunModel.started_at.desc(),
                    AdsImportRunModel.id.desc(),
                )
                .limit(1)
            )

        if latest_run is None:
            return (
                acc,
                SourceAvailabilityStatus(
                    state="never_imported",
                    source_kind=acc.source_kind,
                    property_code=acc.account_code,
                    last_import_at=None,
                    last_import_status=None,
                    latest_data_date=None,
                    note=(
                        f"Google Ads account '{acc.account_code}' is configured "
                        "but has no imports yet."
                    ),
                    external_property_id=acc.customer_id,
                    lifecycle_status=acc.lifecycle_status,
                    is_preferred=bool(acc.is_preferred),
                ),
                None,
                None,
            )

        latest_date = await session.scalar(
            select(func.max(AdsProductDailyFactModel.report_date)).where(
                AdsProductDailyFactModel.account_id == acc.id,
                AdsProductDailyFactModel.report_definition == ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
                AdsProductDailyFactModel.currency_code == acc.currency_code,
            )
        )
        if latest_run.status != "succeeded":
            return (
                acc,
                SourceAvailabilityStatus(
                    state="import_failed_or_incomplete",
                    source_kind=acc.source_kind,
                    property_code=acc.account_code,
                    last_import_at=latest_run.finished_at or latest_run.started_at,
                    last_import_status=latest_run.status,
                    latest_data_date=latest_date,
                    note=(
                        latest_run.error_summary
                        or "Latest Google Ads product import did not succeed."
                    ),
                    external_property_id=acc.customer_id,
                    lifecycle_status=acc.lifecycle_status,
                    is_preferred=bool(acc.is_preferred),
                ),
                latest_run.status,
                None,
            )

        prod_agg = (
            await session.execute(
                select(
                    func.count(AdsProductDailyFactModel.id).label("row_count"),
                    func.coalesce(func.sum(AdsProductDailyFactModel.cost_micros), 0).label(
                        "cost_micros"
                    ),
                ).where(
                    AdsProductDailyFactModel.account_id == acc.id,
                    AdsProductDailyFactModel.report_definition
                    == ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
                    AdsProductDailyFactModel.currency_code == acc.currency_code,
                    AdsProductDailyFactModel.report_date >= date_from,
                    AdsProductDailyFactModel.report_date <= date_to,
                )
            )
        ).one()
        row_count = int(prod_agg.row_count or 0)
        prod_cost_micros = int(prod_agg.cost_micros or 0)

        camp_cost_micros = int(
            (
                await session.scalar(
                    select(func.coalesce(func.sum(AdsCampaignDailyFactModel.cost_micros), 0)).where(
                        AdsCampaignDailyFactModel.account_id == acc.id,
                        AdsCampaignDailyFactModel.report_definition
                        == ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
                        AdsCampaignDailyFactModel.currency_code == acc.currency_code,
                        AdsCampaignDailyFactModel.report_date >= date_from,
                        AdsCampaignDailyFactModel.report_date <= date_to,
                    )
                )
            )
            or 0
        )

        camp_vs_prod_note: str | None = None
        if camp_cost_micros > 0 or prod_cost_micros > 0:
            camp_eur = micros_to_currency_decimal(camp_cost_micros)
            prod_eur = micros_to_currency_decimal(prod_cost_micros)
            residual_eur = micros_to_currency_decimal(max(0, camp_cost_micros - prod_cost_micros))
            camp_vs_prod_note = (
                f"Campaign spend {camp_eur} {acc.currency_code} vs Shopping product spend "
                f"{prod_eur} {acc.currency_code} ({residual_eur} {acc.currency_code} residual "
                "campaign spend in Search and non-product assets, unattributed to SKUs)."
            )

        if row_count == 0:
            return (
                acc,
                SourceAvailabilityStatus(
                    state="no_observations_in_window",
                    source_kind=acc.source_kind,
                    property_code=acc.account_code,
                    last_import_at=latest_run.finished_at or latest_run.started_at,
                    last_import_status=latest_run.status,
                    latest_data_date=latest_date,
                    note=(
                        f"No Google Ads product observations imported for {date_from}..{date_to} "
                        f"(latest available: {latest_date or 'none'})."
                    ),
                    external_property_id=acc.customer_id,
                    lifecycle_status=acc.lifecycle_status,
                    is_preferred=bool(acc.is_preferred),
                ),
                latest_run.status,
                camp_vs_prod_note,
            )

        if acc.source_kind == "synthetic":
            note = "Synthetic Google Ads dataset — not real advertising performance."
        else:
            note = (
                f"Live Google Ads API v26 Shopping observations (customer {acc.customer_id}, "
                f"{acc.currency_code}). Covers Shopping/product feed spend and DDA conversions "
                "only; non-product campaign spend stays at campaign grain."
            )

        return (
            acc,
            SourceAvailabilityStatus(
                state="matched_available",
                source_kind=acc.source_kind,
                property_code=acc.account_code,
                last_import_at=latest_run.finished_at or latest_run.started_at,
                last_import_status=latest_run.status,
                latest_data_date=latest_date,
                note=note,
                external_property_id=acc.customer_id,
                lifecycle_status=acc.lifecycle_status,
                is_preferred=bool(acc.is_preferred),
            ),
            latest_run.status,
            camp_vs_prod_note,
        )

    async def _load_sku_index(
        self,
        session: AsyncSession,
        eligible_source_codes: list[str],
    ) -> dict[str, list[AdsCatalogCandidate]]:
        candidates = await load_ads_catalog_candidates(session, eligible_source_codes)
        return build_ads_sku_index(list(candidates), eligible_source_codes)

    async def _resolve_grouped_window(
        self,
        *,
        session: AsyncSession,
        acc: AdsAccountModel,
        sku_index: dict[str, list[AdsCatalogCandidate]],
        date_from: date,
        date_to: date,
        import_status: str | None,
        camp_vs_prod_note: str | None,
    ) -> tuple[
        dict[int, AdsSpAgg],
        dict[int, set[str]],
        AdsQualityStats,
        dict[str, tuple[int, str | None]],
    ]:
        grouped_rows = (
            await session.execute(
                select(
                    AdsProductDailyFactModel.product_item_id,
                    AdsProductDailyFactModel.normalized_sku,
                    func.count(AdsProductDailyFactModel.id).label("obs_rows"),
                    func.sum(AdsProductDailyFactModel.impressions).label("impressions"),
                    func.sum(AdsProductDailyFactModel.clicks).label("clicks"),
                    func.sum(AdsProductDailyFactModel.cost_micros).label("cost_micros"),
                    func.sum(AdsProductDailyFactModel.conversions).label("conversions"),
                    func.sum(AdsProductDailyFactModel.conversions_value).label("conversions_value"),
                )
                .where(
                    AdsProductDailyFactModel.account_id == acc.id,
                    AdsProductDailyFactModel.report_definition
                    == ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
                    AdsProductDailyFactModel.currency_code == acc.currency_code,
                    AdsProductDailyFactModel.report_date >= date_from,
                    AdsProductDailyFactModel.report_date <= date_to,
                )
                .group_by(
                    AdsProductDailyFactModel.product_item_id,
                    AdsProductDailyFactModel.normalized_sku,
                )
            )
        ).all()

        by_sp: dict[int, AdsSpAgg] = {}
        ambig_sp_to_skus: dict[int, set[str]] = defaultdict(set)
        matched_raw_item_map: dict[str, tuple[int, str | None]] = {}

        tot_clicks = 0
        tot_cost_micros = 0
        tot_conv_val = Decimal("0.000000")
        mat_clicks = 0
        mat_cost_micros = 0
        mat_conv_val = Decimal("0.000000")

        distinct_items: set[str] = set()
        matched_items: set[str] = set()
        ambig_items: set[str] = set()
        unm_items: set[str] = set()
        blank_row_count = 0

        for row in grouped_rows:
            raw_item = str(row.product_item_id)
            obs_rows = int(row.obs_rows or 0)
            impr = int(row.impressions or 0)
            clicks = int(row.clicks or 0)
            cost_micros = int(row.cost_micros or 0)
            conv = Decimal(str(row.conversions))
            conv_val = Decimal(str(row.conversions_value))

            tot_clicks += clicks
            tot_cost_micros += cost_micros
            tot_conv_val += conv_val

            res = resolve_ads_product_sku(raw_item, sku_index)
            if res.match_status == "blank":
                blank_row_count += obs_rows
                continue

            distinct_items.add(res.normalized_sku or raw_item)
            if res.match_status == "ambiguous":
                key_sku = res.normalized_sku or raw_item
                ambig_items.add(key_sku)
                for cand in sku_index.get(key_sku, []):
                    ambig_sp_to_skus[cand.source_product_id].add(key_sku)
                continue
            if res.match_status != "matched" or res.source_product_id is None:
                unm_items.add(res.normalized_sku or raw_item)
                continue

            matched_items.add(res.normalized_sku or raw_item)
            mat_clicks += clicks
            mat_cost_micros += cost_micros
            mat_conv_val += conv_val

            sp_id = res.source_product_id
            matched_raw_item_map[raw_item] = (sp_id, res.normalized_sku)
            entry = by_sp.get(sp_id)
            if entry is None:
                entry = AdsSpAgg()
                by_sp[sp_id] = entry
            entry.impressions += impr
            entry.clicks += clicks
            entry.cost_micros += cost_micros
            entry.conversions += conv
            entry.conversion_value += conv_val

        qstats = AdsQualityStats(
            matched_click_share=(round(mat_clicks / tot_clicks, 4) if tot_clicks > 0 else None),
            matched_cost_share=(
                round(mat_cost_micros / tot_cost_micros, 4) if tot_cost_micros > 0 else None
            ),
            matched_conv_value_share=(
                round(float(mat_conv_val / tot_conv_val), 4)
                if tot_conv_val > Decimal("0")
                else None
            ),
            distinct_item_count=len(distinct_items),
            matched_item_count=len(matched_items),
            ambiguous_item_count=len(ambig_items),
            unmatched_item_count=len(unm_items),
            blank_row_count=blank_row_count,
            account_code=acc.account_code,
            customer_id=acc.customer_id,
            currency_code=acc.currency_code,
            time_zone=acc.time_zone,
            import_status=import_status,
            campaign_vs_product_cost_note=camp_vs_prod_note,
        )
        return by_sp, dict(ambig_sp_to_skus), qstats, matched_raw_item_map
