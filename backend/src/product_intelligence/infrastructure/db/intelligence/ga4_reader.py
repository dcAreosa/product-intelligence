"""SQLAlchemy read adapter for GA4 property, item-attribution, and trend queries."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import cast

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from product_intelligence.domain.analytics import (
    ACTIVE_GA4_REPORT_DEFINITION,
    CatalogAttributionCandidate,
    ItemIdStrategy,
    resolve_ga4_item_identity,
)
from product_intelligence.domain.gsc import GscNotFoundError, GscValidationError
from product_intelligence.domain.intelligence import (
    IntelligencePropertyOption,
    ProductGa4DailyPoint,
    ProductGa4Performance,
    SourceAvailabilityStatus,
)
from product_intelligence.domain.intelligence_calculations import (
    Ga4SpAgg,
    TargetGa4SliceInput,
    classify_ga4_purchase_instrumentation,
)
from product_intelligence.domain.intelligence_ports import (
    AnalyticalReadContext,
    Ga4DetailReadResult,
    Ga4IntelligenceReader,
    Ga4SliceReadResult,
    Ga4SourceAggregation,
)
from product_intelligence.domain.quality import Ga4QualityStats
from product_intelligence.domain.sync import DateInterval
from product_intelligence.domain.sync_planning import merge_coverage_intervals
from product_intelligence.infrastructure.db.catalog_lookups import load_ga4_catalog_candidates
from product_intelligence.infrastructure.db.intelligence.read_session import (
    require_sqlalchemy_context,
)
from product_intelligence.infrastructure.db.models import (
    AnalyticsImportRunModel,
    AnalyticsPropertyModel,
    Ga4ItemDailyFactModel,
)


def _index_candidates(
    candidates: list[CatalogAttributionCandidate],
) -> tuple[
    dict[str, list[CatalogAttributionCandidate]],
    dict[str, list[CatalogAttributionCandidate]],
]:
    by_sku: dict[str, list[CatalogAttributionCandidate]] = defaultdict(list)
    by_ext: dict[str, list[CatalogAttributionCandidate]] = defaultdict(list)
    for cand in candidates:
        if cand.sku:
            by_sku[cand.sku].append(cand)
        by_ext[cand.external_id].append(cand)
    return by_sku, by_ext


def _empty_ga4_performance(
    *,
    availability: SourceAvailabilityStatus,
    prop: AnalyticsPropertyModel | None,
) -> ProductGa4Performance:
    return ProductGa4Performance(
        availability=availability,
        is_synthetic=(prop.source_kind == "synthetic") if prop is not None else False,
        currency_code=prop.currency_code if prop is not None else None,
        items_viewed=None,
        items_added_to_cart=None,
        items_purchased=None,
        item_revenue=None,
        daily_trend=(),
    )


class SqlAlchemyGa4IntelligenceReader(Ga4IntelligenceReader):
    """Read-only SQLAlchemy adapter for GA4 properties, item attribution, and slices."""

    async def list_property_options(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_code: str | None,
    ) -> tuple[IntelligencePropertyOption, ...]:
        session = require_sqlalchemy_context(ctx).session
        ga4_models = (
            await session.scalars(
                select(AnalyticsPropertyModel).order_by(
                    AnalyticsPropertyModel.is_preferred.desc(),
                    case(
                        (AnalyticsPropertyModel.lifecycle_status == "active", 0),
                        else_=1,
                    ),
                    AnalyticsPropertyModel.property_code.asc(),
                )
            )
        ).all()
        matching = [
            m for m in ga4_models if source_code is None or source_code in m.eligible_source_codes
        ]
        if not matching:
            return ()

        prop_ids = [m.id for m in matching]
        currency_by_prop = {m.id: m.currency_code for m in matching}
        run_rows = (
            await session.execute(
                select(
                    AnalyticsImportRunModel.property_id,
                    AnalyticsImportRunModel.currency_code,
                    AnalyticsImportRunModel.date_start,
                    AnalyticsImportRunModel.date_end,
                    AnalyticsImportRunModel.finished_at,
                    AnalyticsImportRunModel.started_at,
                ).where(
                    AnalyticsImportRunModel.property_id.in_(prop_ids),
                    AnalyticsImportRunModel.status == "succeeded",
                )
            )
        ).all()
        intervals_by_prop: dict[int, list[DateInterval]] = defaultdict(list)
        last_ok_by_prop: dict[int, datetime] = {}
        for row in run_rows:
            pid = int(row.property_id)
            if row.currency_code != currency_by_prop.get(pid):
                continue
            intervals_by_prop[pid].append(DateInterval(start=row.date_start, end=row.date_end))
            ts = row.finished_at or row.started_at
            if ts is not None and (pid not in last_ok_by_prop or ts > last_ok_by_prop[pid]):
                last_ok_by_prop[pid] = ts

        fact_max_rows = (
            await session.execute(
                select(
                    Ga4ItemDailyFactModel.property_id,
                    Ga4ItemDailyFactModel.currency_code,
                    func.max(Ga4ItemDailyFactModel.report_date),
                )
                .where(
                    Ga4ItemDailyFactModel.property_id.in_(prop_ids),
                    Ga4ItemDailyFactModel.report_definition == ACTIVE_GA4_REPORT_DEFINITION,
                )
                .group_by(
                    Ga4ItemDailyFactModel.property_id,
                    Ga4ItemDailyFactModel.currency_code,
                )
            )
        ).all()
        max_fact_by_prop: dict[int, date | None] = {}
        for r in fact_max_rows:
            pid = int(r[0])
            if r[1] == currency_by_prop.get(pid):
                max_fact_by_prop[pid] = r[2]

        options: list[IntelligencePropertyOption] = []
        for m in matching:
            merged = merge_coverage_intervals(intervals_by_prop.get(m.id, ()))
            options.append(
                IntelligencePropertyOption(
                    property_code=m.property_code,
                    display_name=m.display_name,
                    source_kind=m.source_kind,
                    eligible_source_codes=tuple(str(c) for c in m.eligible_source_codes),
                    currency_code=m.currency_code,
                    ga4_property_id=m.ga4_property_id,
                    lifecycle_status=m.lifecycle_status,
                    is_preferred=bool(m.is_preferred),
                    reporting_timezone=m.time_zone,
                    coverage_start_date=merged[0].start if merged else None,
                    coverage_end_date=merged[-1].end if merged else None,
                    coverage_intervals=merged,
                    max_observed_fact_date=max_fact_by_prop.get(m.id),
                    last_succeeded_import_at=last_ok_by_prop.get(m.id),
                )
            )
        return tuple(options)

    async def aggregate_for_source(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_code: str,
        ga4_property_code: str | None,
        date_from: date,
        date_to: date,
    ) -> Ga4SourceAggregation:
        session = require_sqlalchemy_context(ctx).session
        prop, status = await self._load_property_and_status(
            session=session,
            source_code=source_code,
            ga4_property_code=ga4_property_code,
            date_from=date_from,
            date_to=date_to,
        )
        if prop is None or status.state != "matched_available":
            return Ga4SourceAggregation(
                availability=status,
                by_sp={},
                ambiguous_sp_ids=set(),
                quality_stats=Ga4QualityStats(currency_code=prop.currency_code if prop else None),
            )

        (
            _,
            _,
            has_purchase_inst,
            purchase_tracking_observed,
        ) = await self._load_lifetime_instrumentation(session, prop)
        run_q = await self._load_run_quality_flags(
            session=session, property_id=prop.id, date_from=date_from, date_to=date_to
        )
        candidates = await load_ga4_catalog_candidates(session, list(prop.eligible_source_codes))
        cand_by_sku, cand_by_ext = _index_candidates(candidates)
        strategy = cast(ItemIdStrategy, prop.item_id_strategy)

        item_rows = (
            await session.execute(
                select(
                    Ga4ItemDailyFactModel.item_id,
                    Ga4ItemDailyFactModel.normalized_item_variant,
                    func.sum(Ga4ItemDailyFactModel.items_viewed).label("viewed"),
                    func.sum(Ga4ItemDailyFactModel.items_added_to_cart).label("atc"),
                    func.sum(Ga4ItemDailyFactModel.items_purchased).label("purchased"),
                    func.sum(Ga4ItemDailyFactModel.item_revenue).label("revenue"),
                )
                .where(
                    Ga4ItemDailyFactModel.property_id == prop.id,
                    Ga4ItemDailyFactModel.report_definition == ACTIVE_GA4_REPORT_DEFINITION,
                    Ga4ItemDailyFactModel.currency_code == prop.currency_code,
                    Ga4ItemDailyFactModel.report_date >= date_from,
                    Ga4ItemDailyFactModel.report_date <= date_to,
                )
                .group_by(
                    Ga4ItemDailyFactModel.item_id,
                    Ga4ItemDailyFactModel.normalized_item_variant,
                )
            )
        ).all()

        by_sp: dict[int, Ga4SpAgg] = {}
        ambig_sp_ids: set[int] = set()
        total_v = 0
        total_a = 0
        total_p = 0
        total_r = Decimal("0.00")
        matched_v = 0
        matched_a = 0
        matched_p = 0
        matched_r = Decimal("0.00")
        ambiguous_ids: set[str] = set()
        unmatched_ids: set[str] = set()

        for row in item_rows:
            v = int(row.viewed)
            a = int(row.atc)
            p = int(row.purchased)
            rev = Decimal(str(row.revenue))
            total_v += v
            total_a += a
            total_p += p
            total_r += rev

            cleaned_id = row.item_id.strip()
            subset = list(
                {
                    c.source_product_id: c
                    for c in (cand_by_sku.get(cleaned_id, []) + cand_by_ext.get(cleaned_id, []))
                }.values()
            )
            res = resolve_ga4_item_identity(
                item_id=row.item_id,
                item_variant=row.normalized_item_variant or None,
                strategy=strategy,
                eligible_candidates=subset,
            )
            if res.status == "ambiguous":
                ambiguous_ids.add(row.item_id)
                for coll in subset:
                    ambig_sp_ids.add(coll.source_product_id)
                continue
            if res.status != "matched" or res.source_product_id is None:
                unmatched_ids.add(row.item_id)
                continue
            matched_v += v
            matched_a += a
            matched_p += p
            matched_r += rev

            sp_id = res.source_product_id
            entry = by_sp.get(sp_id)
            if entry is None:
                entry = Ga4SpAgg()
                by_sp[sp_id] = entry
            entry.viewed += v
            entry.atc += a
            entry.purchased += p
            entry.revenue += rev

        qstats = Ga4QualityStats(
            view_coverage=round(matched_v / total_v, 4) if total_v > 0 else None,
            cart_coverage=round(matched_a / total_a, 4) if total_a > 0 else None,
            purchase_coverage=round(matched_p / total_p, 4) if total_p > 0 else None,
            revenue_coverage=(
                round(float(matched_r / total_r), 4) if total_r > Decimal("0.00") else None
            ),
            ambiguous_item_count=len(ambiguous_ids),
            unmatched_item_count=len(unmatched_ids),
            purchase_tracking_observed=purchase_tracking_observed,
            has_purchase_inst=has_purchase_inst,
            currency_code=prop.currency_code,
            data_loss_from_other_row=run_q[0],
            subject_to_thresholding=run_q[1],
            has_sampling=run_q[2],
            truncation_reasons=run_q[3],
        )

        if not by_sp:
            return Ga4SourceAggregation(
                availability=SourceAvailabilityStatus(
                    state="observations_unmatched",
                    source_kind=status.source_kind,
                    property_code=status.property_code,
                    last_import_at=status.last_import_at,
                    last_import_status=status.last_import_status,
                    latest_data_date=status.latest_data_date,
                    note="GA4 observations exist in this window, but none matched this source.",
                    external_property_id=status.external_property_id,
                    lifecycle_status=status.lifecycle_status,
                    is_preferred=status.is_preferred,
                ),
                by_sp={},
                ambiguous_sp_ids=ambig_sp_ids,
                quality_stats=qstats,
            )

        return Ga4SourceAggregation(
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
        ga4_property_code: str | None,
        date_from: date,
        date_to: date,
        catalog_currency: str | None = None,
    ) -> Ga4DetailReadResult:
        session = require_sqlalchemy_context(ctx).session
        prop, status = await self._load_property_and_status(
            session=session,
            source_code=source_code,
            ga4_property_code=ga4_property_code,
            date_from=date_from,
            date_to=date_to,
        )
        if prop is None or status.state != "matched_available":
            return Ga4DetailReadResult(
                performance=_empty_ga4_performance(availability=status, prop=prop),
                quality_stats=Ga4QualityStats(currency_code=prop.currency_code if prop else None),
            )

        (
            _,
            _,
            has_purchase_inst,
            purchase_tracking_observed,
        ) = await self._load_lifetime_instrumentation(session, prop)
        run_q = await self._load_run_quality_flags(
            session=session, property_id=prop.id, date_from=date_from, date_to=date_to
        )
        candidates = await load_ga4_catalog_candidates(session, list(prop.eligible_source_codes))
        cand_by_sku, cand_by_ext = _index_candidates(candidates)
        strategy = cast(ItemIdStrategy, prop.item_id_strategy)

        target_identifiers: set[str] = set()
        for c in candidates:
            if c.source_product_id in target_sp_ids:
                if c.sku:
                    target_identifiers.add(c.sku)
                target_identifiers.add(c.external_id)

        item_rows = (
            await session.execute(
                select(
                    Ga4ItemDailyFactModel.item_id,
                    Ga4ItemDailyFactModel.normalized_item_variant,
                    func.sum(Ga4ItemDailyFactModel.items_viewed).label("viewed"),
                    func.sum(Ga4ItemDailyFactModel.items_added_to_cart).label("atc"),
                    func.sum(Ga4ItemDailyFactModel.items_purchased).label("purchased"),
                    func.sum(Ga4ItemDailyFactModel.item_revenue).label("revenue"),
                )
                .where(
                    Ga4ItemDailyFactModel.property_id == prop.id,
                    Ga4ItemDailyFactModel.report_definition == ACTIVE_GA4_REPORT_DEFINITION,
                    Ga4ItemDailyFactModel.currency_code == prop.currency_code,
                    Ga4ItemDailyFactModel.report_date >= date_from,
                    Ga4ItemDailyFactModel.report_date <= date_to,
                )
                .group_by(
                    Ga4ItemDailyFactModel.item_id,
                    Ga4ItemDailyFactModel.normalized_item_variant,
                )
            )
        ).all()

        viewed = 0
        atc = 0
        purchased = 0
        revenue = Decimal("0.00")
        daily: dict[date, list[object]] = defaultdict(lambda: [0, 0, 0, Decimal("0.00")])

        total_v = 0
        total_a = 0
        total_p = 0
        total_r = Decimal("0.00")
        matched_v = 0
        matched_a = 0
        matched_p = 0
        matched_r = Decimal("0.00")
        ambiguous_ids: set[str] = set()
        unmatched_ids: set[str] = set()
        product_ambiguous_skus: set[str] = set()
        matched_target_keys: set[tuple[str, str]] = set()
        matched_target_item_ids: set[str] = set()

        for row in item_rows:
            v = int(row.viewed)
            a = int(row.atc)
            p = int(row.purchased)
            rev = Decimal(str(row.revenue))
            total_v += v
            total_a += a
            total_p += p
            total_r += rev

            cleaned_id = row.item_id.strip()
            subset = list(
                {
                    c.source_product_id: c
                    for c in (cand_by_sku.get(cleaned_id, []) + cand_by_ext.get(cleaned_id, []))
                }.values()
            )
            res = resolve_ga4_item_identity(
                item_id=row.item_id,
                item_variant=row.normalized_item_variant or None,
                strategy=strategy,
                eligible_candidates=subset,
            )
            if res.status == "ambiguous":
                ambiguous_ids.add(row.item_id)
                if row.item_id in target_identifiers:
                    product_ambiguous_skus.add(row.item_id)
                continue
            if res.status != "matched":
                unmatched_ids.add(row.item_id)
                continue

            matched_v += v
            matched_a += a
            matched_p += p
            matched_r += rev

            if res.source_product_id not in target_sp_ids:
                continue

            viewed += v
            atc += a
            purchased += p
            revenue += rev
            matched_target_keys.add((row.item_id, row.normalized_item_variant))
            matched_target_item_ids.add(row.item_id)

        if matched_target_item_ids:
            trend_rows = (
                await session.execute(
                    select(
                        Ga4ItemDailyFactModel.report_date,
                        Ga4ItemDailyFactModel.item_id,
                        Ga4ItemDailyFactModel.normalized_item_variant,
                        Ga4ItemDailyFactModel.items_viewed,
                        Ga4ItemDailyFactModel.items_added_to_cart,
                        Ga4ItemDailyFactModel.items_purchased,
                        Ga4ItemDailyFactModel.item_revenue,
                    )
                    .where(
                        Ga4ItemDailyFactModel.property_id == prop.id,
                        Ga4ItemDailyFactModel.report_definition == ACTIVE_GA4_REPORT_DEFINITION,
                        Ga4ItemDailyFactModel.currency_code == prop.currency_code,
                        Ga4ItemDailyFactModel.report_date >= date_from,
                        Ga4ItemDailyFactModel.report_date <= date_to,
                        Ga4ItemDailyFactModel.item_id.in_(list(matched_target_item_ids)),
                    )
                    .order_by(Ga4ItemDailyFactModel.report_date.asc())
                )
            ).all()
            for tr in trend_rows:
                if (tr.item_id, tr.normalized_item_variant) not in matched_target_keys:
                    continue
                d = daily[tr.report_date]
                d[0] = int(d[0]) + int(tr.items_viewed)  # type: ignore[arg-type]
                d[1] = int(d[1]) + int(tr.items_added_to_cart)  # type: ignore[arg-type]
                d[2] = int(d[2]) + int(tr.items_purchased)  # type: ignore[arg-type]
                d[3] = Decimal(str(d[3])) + tr.item_revenue

        qstats = Ga4QualityStats(
            view_coverage=round(matched_v / total_v, 4) if total_v > 0 else None,
            cart_coverage=round(matched_a / total_a, 4) if total_a > 0 else None,
            purchase_coverage=round(matched_p / total_p, 4) if total_p > 0 else None,
            revenue_coverage=(
                round(float(matched_r / total_r), 4) if total_r > Decimal("0.00") else None
            ),
            ambiguous_item_count=len(ambiguous_ids),
            unmatched_item_count=len(unmatched_ids),
            purchase_tracking_observed=purchase_tracking_observed,
            has_purchase_inst=has_purchase_inst,
            currency_code=prop.currency_code,
            data_loss_from_other_row=run_q[0],
            subject_to_thresholding=run_q[1],
            has_sampling=run_q[2],
            truncation_reasons=run_q[3],
            product_ambiguous_skus=tuple(sorted(product_ambiguous_skus)),
        )

        if not daily:
            if product_ambiguous_skus:
                sku_list = ", ".join(sorted(product_ambiguous_skus))
                return Ga4DetailReadResult(
                    performance=_empty_ga4_performance(
                        availability=SourceAvailabilityStatus(
                            state="observations_unmatched",
                            source_kind=status.source_kind,
                            property_code=status.property_code,
                            last_import_at=status.last_import_at,
                            last_import_status=status.last_import_status,
                            latest_data_date=status.latest_data_date,
                            note=(
                                f"GA4 observations exist for SKU ({sku_list}), but attribution is "
                                "withheld because multiple catalog products share that SKU."
                            ),
                            external_property_id=status.external_property_id,
                            lifecycle_status=status.lifecycle_status,
                            is_preferred=status.is_preferred,
                        ),
                        prop=prop,
                    ),
                    quality_stats=qstats,
                )
            return Ga4DetailReadResult(
                performance=_empty_ga4_performance(
                    availability=SourceAvailabilityStatus(
                        state="no_observations_in_window",
                        source_kind=status.source_kind,
                        property_code=status.property_code,
                        last_import_at=status.last_import_at,
                        last_import_status=status.last_import_status,
                        latest_data_date=status.latest_data_date,
                        note=(
                            "No GA4 observations recorded for this product in the selected window."
                        ),
                        external_property_id=status.external_property_id,
                        lifecycle_status=status.lifecycle_status,
                        is_preferred=status.is_preferred,
                    ),
                    prop=prop,
                ),
                quality_stats=qstats,
            )

        currency_ok = (
            catalog_currency is None or catalog_currency.upper() == prop.currency_code.upper()
        )
        return Ga4DetailReadResult(
            performance=ProductGa4Performance(
                availability=status,
                is_synthetic=prop.source_kind == "synthetic",
                currency_code=prop.currency_code,
                items_viewed=viewed,
                items_added_to_cart=atc,
                items_purchased=purchased if has_purchase_inst else None,
                item_revenue=revenue if (has_purchase_inst and currency_ok) else None,
                daily_trend=tuple(
                    ProductGa4DailyPoint(
                        report_date=d_key,
                        items_viewed=int(v[0]),  # type: ignore[arg-type]
                        items_added_to_cart=int(v[1]),  # type: ignore[arg-type]
                        items_purchased=(int(v[2]) if has_purchase_inst else None),  # type: ignore[arg-type]
                        item_revenue=(
                            Decimal(str(v[3])) if (has_purchase_inst and currency_ok) else None
                        ),
                    )
                    for d_key, v in sorted(daily.items())
                ),
            ),
            quality_stats=qstats,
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
        sql_ctx = require_sqlalchemy_context(ctx)
        session = sql_ctx.session
        cache = sql_ctx.cache

        ga4_prop, ga4_prop_status = await self._load_property_and_status(
            session=session,
            source_code=source_code,
            ga4_property_code=ga4_property_code,
            date_from=date_from,
            date_to=date_to,
        )
        ga4_min_date: date | None = None
        ga4_max_date: date | None = None
        property_has_purchase_inst = False
        property_purchase_tracking_observed: bool | None = None
        ga4_qstats = Ga4QualityStats(currency_code=ga4_prop.currency_code if ga4_prop else None)
        ga4_acc: dict[int, TargetGa4SliceInput] = {
            t_idx: TargetGa4SliceInput(ambiguous_skus=set()) for t_idx in target_indices
        }
        source_ga4_by_sp: dict[int, Ga4SpAgg] | None = {} if collect_source_maps else None
        source_ga4_ambig_sp: set[int] | None = set() if collect_source_maps else None

        if ga4_prop is not None:
            (
                ga4_min_date,
                ga4_max_date,
                property_has_purchase_inst,
                property_purchase_tracking_observed,
            ) = await self._load_lifetime_instrumentation(session, ga4_prop)
            ga4_qstats = Ga4QualityStats(
                currency_code=ga4_prop.currency_code,
                has_purchase_inst=property_has_purchase_inst,
                purchase_tracking_observed=property_purchase_tracking_observed,
            )

        all_ambig_product_skus: set[str] = set()

        if ga4_prop is not None and ga4_prop_status.state == "matched_available":
            run_q = await self._load_run_quality_flags(
                session=session, property_id=ga4_prop.id, date_from=date_from, date_to=date_to
            )
            if cache.ga4_candidates is None:
                cache.ga4_candidates = await load_ga4_catalog_candidates(
                    session, list(ga4_prop.eligible_source_codes)
                )
                c_sku, c_ext = _index_candidates(cache.ga4_candidates)
                cache.ga4_cand_by_sku = c_sku
                cache.ga4_cand_by_ext = c_ext
            candidates = cache.ga4_candidates
            strategy = cast(ItemIdStrategy, ga4_prop.item_id_strategy)

            target_id_to_indices: dict[str, set[int]] = defaultdict(set)
            for cand in candidates:
                if cand.source_product_id in all_target_sp_ids:
                    for t_idx in sp_to_target_indices.get(cand.source_product_id, []):
                        if cand.sku:
                            target_id_to_indices[cand.sku].add(t_idx)
                        target_id_to_indices[cand.external_id].add(t_idx)

            item_rows = (
                await session.execute(
                    select(
                        Ga4ItemDailyFactModel.item_id,
                        Ga4ItemDailyFactModel.normalized_item_variant,
                        func.sum(Ga4ItemDailyFactModel.items_viewed).label("viewed"),
                        func.sum(Ga4ItemDailyFactModel.items_added_to_cart).label("atc"),
                        func.sum(Ga4ItemDailyFactModel.items_purchased).label("purchased"),
                        func.sum(Ga4ItemDailyFactModel.item_revenue).label("revenue"),
                    )
                    .where(
                        Ga4ItemDailyFactModel.property_id == ga4_prop.id,
                        Ga4ItemDailyFactModel.report_definition == ACTIVE_GA4_REPORT_DEFINITION,
                        Ga4ItemDailyFactModel.currency_code == ga4_prop.currency_code,
                        Ga4ItemDailyFactModel.report_date >= date_from,
                        Ga4ItemDailyFactModel.report_date <= date_to,
                    )
                    .group_by(
                        Ga4ItemDailyFactModel.item_id,
                        Ga4ItemDailyFactModel.normalized_item_variant,
                    )
                )
            ).all()

            tot_v = 0
            tot_a = 0
            tot_p = 0
            tot_r = Decimal("0.00")
            mat_v = 0
            mat_a = 0
            mat_p = 0
            mat_r = Decimal("0.00")
            ambig_ids: set[str] = set()
            unm_ids: set[str] = set()
            matched_keys_to_indices: dict[tuple[str, str], list[int]] = {}
            matched_item_ids_for_trend: set[str] = set()
            cand_by_sku = cache.ga4_cand_by_sku or {}
            cand_by_ext = cache.ga4_cand_by_ext or {}

            for row in item_rows:
                v = int(row.viewed)
                a = int(row.atc)
                p = int(row.purchased)
                rev = Decimal(str(row.revenue))
                tot_v += v
                tot_a += a
                tot_p += p
                tot_r += rev

                cleaned_id = row.item_id.strip()
                subset = list(
                    {
                        c.source_product_id: c
                        for c in (cand_by_sku.get(cleaned_id, []) + cand_by_ext.get(cleaned_id, []))
                    }.values()
                )
                res = resolve_ga4_item_identity(
                    item_id=row.item_id,
                    item_variant=row.normalized_item_variant or None,
                    strategy=strategy,
                    eligible_candidates=subset,
                )
                if res.status == "ambiguous":
                    ambig_ids.add(row.item_id)
                    if source_ga4_ambig_sp is not None:
                        for c_amb in subset:
                            source_ga4_ambig_sp.add(c_amb.source_product_id)
                    for t_idx in target_id_to_indices.get(row.item_id, set()):
                        amb_set = ga4_acc[t_idx].ambiguous_skus
                        assert amb_set is not None
                        amb_set.add(row.item_id)
                        all_ambig_product_skus.add(row.item_id)
                    continue
                if res.status != "matched" or res.source_product_id is None:
                    unm_ids.add(row.item_id)
                    continue
                mat_v += v
                mat_a += a
                mat_p += p
                mat_r += rev

                if source_ga4_by_sp is not None:
                    sp_agg = source_ga4_by_sp.get(res.source_product_id)
                    if sp_agg is None:
                        sp_agg = Ga4SpAgg()
                        source_ga4_by_sp[res.source_product_id] = sp_agg
                    sp_agg.viewed += v
                    sp_agg.atc += a
                    sp_agg.purchased += p
                    sp_agg.revenue += rev

                t_indices = sp_to_target_indices.get(res.source_product_id, [])
                if t_indices:
                    matched_keys_to_indices[(row.item_id, row.normalized_item_variant)] = t_indices
                    matched_item_ids_for_trend.add(row.item_id)
                    for t_idx in t_indices:
                        g_acc = ga4_acc[t_idx]
                        g_acc.viewed += v
                        g_acc.atc += a
                        g_acc.purchased += p
                        g_acc.revenue += rev
                        g_acc.matched_rows += 1

            if matched_item_ids_for_trend:
                trend_rows = (
                    await session.execute(
                        select(
                            Ga4ItemDailyFactModel.report_date,
                            Ga4ItemDailyFactModel.item_id,
                            Ga4ItemDailyFactModel.normalized_item_variant,
                            Ga4ItemDailyFactModel.items_viewed,
                            Ga4ItemDailyFactModel.items_added_to_cart,
                            Ga4ItemDailyFactModel.items_purchased,
                            Ga4ItemDailyFactModel.item_revenue,
                        )
                        .where(
                            Ga4ItemDailyFactModel.property_id == ga4_prop.id,
                            Ga4ItemDailyFactModel.report_definition == ACTIVE_GA4_REPORT_DEFINITION,
                            Ga4ItemDailyFactModel.currency_code == ga4_prop.currency_code,
                            Ga4ItemDailyFactModel.report_date >= date_from,
                            Ga4ItemDailyFactModel.report_date <= date_to,
                            Ga4ItemDailyFactModel.item_id.in_(list(matched_item_ids_for_trend)),
                        )
                        .order_by(Ga4ItemDailyFactModel.report_date.asc())
                    )
                ).all()
                for fact in trend_rows:
                    t_indices = matched_keys_to_indices.get(
                        (fact.item_id, fact.normalized_item_variant), []
                    )
                    for t_idx in t_indices:
                        d_map = ga4_acc[t_idx].ensure_daily()
                        bucket = d_map.get(fact.report_date)
                        if bucket is None:
                            d_map[fact.report_date] = [
                                int(fact.items_viewed),
                                int(fact.items_added_to_cart),
                                int(fact.items_purchased),
                                fact.item_revenue,
                            ]
                        else:
                            bucket[0] = int(bucket[0]) + int(fact.items_viewed)
                            bucket[1] = int(bucket[1]) + int(fact.items_added_to_cart)
                            bucket[2] = int(bucket[2]) + int(fact.items_purchased)
                            bucket[3] = Decimal(str(bucket[3])) + fact.item_revenue

            ga4_qstats = Ga4QualityStats(
                view_coverage=round(mat_v / tot_v, 4) if tot_v > 0 else None,
                cart_coverage=round(mat_a / tot_a, 4) if tot_a > 0 else None,
                purchase_coverage=round(mat_p / tot_p, 4) if tot_p > 0 else None,
                revenue_coverage=(
                    round(float(mat_r / tot_r), 4) if tot_r > Decimal("0.00") else None
                ),
                ambiguous_item_count=len(ambig_ids),
                unmatched_item_count=len(unm_ids),
                purchase_tracking_observed=property_purchase_tracking_observed,
                has_purchase_inst=property_has_purchase_inst,
                currency_code=ga4_prop.currency_code,
                data_loss_from_other_row=run_q[0],
                subject_to_thresholding=run_q[1],
                has_sampling=run_q[2],
                truncation_reasons=run_q[3],
                product_ambiguous_skus=tuple(sorted(all_ambig_product_skus)),
            )

        return Ga4SliceReadResult(
            property_code=ga4_prop.property_code if ga4_prop else None,
            time_zone=ga4_prop.time_zone if ga4_prop else None,
            currency_code=ga4_prop.currency_code if ga4_prop else None,
            availability=ga4_prop_status,
            imported_min_date=ga4_min_date,
            imported_max_date=ga4_max_date,
            has_purchase_inst=property_has_purchase_inst,
            quality_stats=ga4_qstats,
            per_target=ga4_acc,
            source_by_sp=source_ga4_by_sp,
            source_ambiguous_sp_ids=source_ga4_ambig_sp,
        )

    async def _load_property_and_status(
        self,
        *,
        session: AsyncSession,
        source_code: str,
        ga4_property_code: str | None,
        date_from: date,
        date_to: date,
    ) -> tuple[AnalyticsPropertyModel | None, SourceAvailabilityStatus]:
        if ga4_property_code is not None:
            prop = await session.scalar(
                select(AnalyticsPropertyModel).where(
                    AnalyticsPropertyModel.property_code == ga4_property_code
                )
            )
            if prop is None:
                raise GscNotFoundError(f"GA4 property '{ga4_property_code}' was not found.")
            if source_code not in prop.eligible_source_codes:
                raise GscValidationError(
                    f"GA4 property '{ga4_property_code}' is not compatible "
                    f"with source '{source_code}'."
                )
        else:
            all_props = (
                await session.scalars(
                    select(AnalyticsPropertyModel).order_by(
                        AnalyticsPropertyModel.is_preferred.desc(),
                        case(
                            (AnalyticsPropertyModel.lifecycle_status == "active", 0),
                            else_=1,
                        ),
                        AnalyticsPropertyModel.property_code.asc(),
                    )
                )
            ).all()
            matching = [p for p in all_props if source_code in p.eligible_source_codes]
            if not matching:
                return None, SourceAvailabilityStatus(
                    state="not_configured",
                    source_kind=None,
                    property_code=None,
                    last_import_at=None,
                    last_import_status=None,
                    latest_data_date=None,
                    note=f"No compatible GA4 property is configured for '{source_code}'.",
                )
            prop = matching[0]

        latest_run = await session.scalar(
            select(AnalyticsImportRunModel)
            .where(AnalyticsImportRunModel.property_id == prop.id)
            .order_by(
                AnalyticsImportRunModel.started_at.desc(),
                AnalyticsImportRunModel.id.desc(),
            )
            .limit(1)
        )
        if latest_run is None:
            return prop, SourceAvailabilityStatus(
                state="never_imported",
                source_kind=prop.source_kind,
                property_code=prop.property_code,
                last_import_at=None,
                last_import_status=None,
                latest_data_date=None,
                note=f"GA4 property '{prop.property_code}' is configured but has no imports yet.",
                external_property_id=prop.ga4_property_id,
                lifecycle_status=prop.lifecycle_status,
                is_preferred=bool(prop.is_preferred),
            )

        latest_date = await session.scalar(
            select(func.max(Ga4ItemDailyFactModel.report_date)).where(
                Ga4ItemDailyFactModel.property_id == prop.id,
                Ga4ItemDailyFactModel.report_definition == ACTIVE_GA4_REPORT_DEFINITION,
                Ga4ItemDailyFactModel.currency_code == prop.currency_code,
            )
        )
        if latest_run.status != "succeeded":
            return prop, SourceAvailabilityStatus(
                state="import_failed_or_incomplete",
                source_kind=prop.source_kind,
                property_code=prop.property_code,
                last_import_at=latest_run.finished_at or latest_run.started_at,
                last_import_status=latest_run.status,
                latest_data_date=latest_date,
                note=latest_run.error_summary or "Latest GA4 import did not succeed.",
                external_property_id=prop.ga4_property_id,
                lifecycle_status=prop.lifecycle_status,
                is_preferred=bool(prop.is_preferred),
            )

        window_agg = (
            await session.execute(
                select(
                    func.count(Ga4ItemDailyFactModel.id).label("row_count"),
                    func.coalesce(func.sum(Ga4ItemDailyFactModel.items_viewed), 0).label(
                        "items_viewed"
                    ),
                    func.coalesce(func.sum(Ga4ItemDailyFactModel.items_purchased), 0).label(
                        "items_purchased"
                    ),
                ).where(
                    Ga4ItemDailyFactModel.property_id == prop.id,
                    Ga4ItemDailyFactModel.report_definition == ACTIVE_GA4_REPORT_DEFINITION,
                    Ga4ItemDailyFactModel.currency_code == prop.currency_code,
                    Ga4ItemDailyFactModel.report_date >= date_from,
                    Ga4ItemDailyFactModel.report_date <= date_to,
                )
            )
        ).one()
        row_count = int(window_agg.row_count or 0)
        total_views = int(window_agg.items_viewed or 0)
        total_purchased = int(window_agg.items_purchased or 0)
        if row_count == 0:
            return prop, SourceAvailabilityStatus(
                state="no_observations_in_window",
                source_kind=prop.source_kind,
                property_code=prop.property_code,
                last_import_at=latest_run.finished_at or latest_run.started_at,
                last_import_status=latest_run.status,
                latest_data_date=latest_date,
                note=(
                    f"No GA4 observations imported for {date_from}..{date_to} "
                    f"(latest available: {latest_date or 'none'})."
                ),
                external_property_id=prop.ga4_property_id,
                lifecycle_status=prop.lifecycle_status,
                is_preferred=bool(prop.is_preferred),
            )

        if prop.source_kind == "synthetic":
            note = "Synthetic GA4 dataset — not real customer behavior."
        else:
            id_part = (
                f"property {prop.ga4_property_id}" if prop.ga4_property_id else prop.property_code
            )
            lifecycle_part = ", legacy" if prop.lifecycle_status == "legacy" else ""
            if total_views > 0 and total_purchased == 0:
                note = (
                    f"Live GA4 Data API v1beta observations ({id_part}{lifecycle_part}). "
                    "0 item purchases/revenue recorded in this window (views and add-to-cart only)."
                )
            elif total_purchased > 0:
                note = (
                    f"Live GA4 Data API v1beta observations ({id_part}{lifecycle_part}). "
                    "Includes verified views, add-to-cart, item purchases, and item revenue "
                    "(analytical, not settled net revenue or profit)."
                )
            else:
                note = f"Live GA4 Data API v1beta observations ({id_part}{lifecycle_part})."

        return prop, SourceAvailabilityStatus(
            state="matched_available",
            source_kind=prop.source_kind,
            property_code=prop.property_code,
            last_import_at=latest_run.finished_at or latest_run.started_at,
            last_import_status=latest_run.status,
            latest_data_date=latest_date,
            note=note,
            external_property_id=prop.ga4_property_id,
            lifecycle_status=prop.lifecycle_status,
            is_preferred=bool(prop.is_preferred),
        )

    async def _load_lifetime_instrumentation(
        self,
        session: AsyncSession,
        prop: AnalyticsPropertyModel,
    ) -> tuple[date | None, date | None, bool, bool | None]:
        bounds = (
            await session.execute(
                select(
                    func.min(Ga4ItemDailyFactModel.report_date),
                    func.max(Ga4ItemDailyFactModel.report_date),
                    func.coalesce(func.sum(Ga4ItemDailyFactModel.items_viewed), 0),
                    func.coalesce(func.sum(Ga4ItemDailyFactModel.items_purchased), 0),
                ).where(
                    Ga4ItemDailyFactModel.property_id == prop.id,
                    Ga4ItemDailyFactModel.report_definition == ACTIVE_GA4_REPORT_DEFINITION,
                    Ga4ItemDailyFactModel.currency_code == prop.currency_code,
                )
            )
        ).one()
        min_date: date | None = bounds[0]
        max_date: date | None = bounds[1]
        lifetime_views = int(bounds[2] or 0)
        lifetime_purchases = int(bounds[3] or 0)

        has_inst, observed = classify_ga4_purchase_instrumentation(
            source_kind=prop.source_kind,
            lifetime_views=lifetime_views,
            lifetime_purchases=lifetime_purchases,
        )
        return min_date, max_date, has_inst, observed

    async def _load_run_quality_flags(
        self,
        *,
        session: AsyncSession,
        property_id: int,
        date_from: date,
        date_to: date,
    ) -> tuple[bool, bool, bool, tuple[str, ...]]:
        metas = (
            await session.scalars(
                select(AnalyticsImportRunModel.quality_metadata).where(
                    AnalyticsImportRunModel.property_id == property_id,
                    AnalyticsImportRunModel.status == "succeeded",
                    AnalyticsImportRunModel.report_definition == ACTIVE_GA4_REPORT_DEFINITION,
                    AnalyticsImportRunModel.date_end >= date_from,
                    AnalyticsImportRunModel.date_start <= date_to,
                )
            )
        ).all()
        data_loss = any(bool(m.get("dataLossFromOtherRow")) for m in metas)
        thresholding = any(bool(m.get("subjectToThresholding")) for m in metas)
        sampling = any(
            isinstance(m.get("samplingMetadatas"), list)
            and len(cast(list[object], m["samplingMetadatas"])) > 0
            for m in metas
        )
        reasons: list[str] = []
        for m in metas:
            raw_reasons = m.get("dataTruncationReasons")
            if isinstance(raw_reasons, list):
                for r in cast(list[object], raw_reasons):
                    rs = str(r)
                    if rs and rs not in reasons:
                        reasons.append(rs)
        return data_loss, thresholding, sampling, tuple(reasons)
