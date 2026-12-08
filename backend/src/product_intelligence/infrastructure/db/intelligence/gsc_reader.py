"""SQLAlchemy read adapter for Google Search Console intelligence queries."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any, cast

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from product_intelligence.domain.gsc import (
    ACTIVE_GSC_REPORT_DEFINITION,
    GSC_SEARCH_TYPE_WEB,
    GscAliasType,
    GscCatalogCandidate,
    GscNotFoundError,
    GscUrlAliasRecord,
    GscValidationError,
    compute_ctr,
    compute_weighted_position,
    is_potential_product_path,
    normalize_url_for_store,
    resolve_gsc_page_url,
)
from product_intelligence.domain.intelligence import (
    IntelligencePropertyOption,
    ProductGscDailyPoint,
    ProductGscLanguageRow,
    ProductGscPerformance,
    ProductGscUrlRow,
    SourceAvailabilityStatus,
)
from product_intelligence.domain.intelligence_calculations import GscSpAgg, TargetGscSliceInput
from product_intelligence.domain.intelligence_ports import (
    AnalyticalReadContext,
    GscDetailReadResult,
    GscIntelligenceReader,
    GscSliceReadResult,
    GscSourceAggregation,
)
from product_intelligence.domain.quality import GscQualityStats
from product_intelligence.domain.sync import DateInterval
from product_intelligence.domain.sync_planning import (
    GSC_REPORTING_TIMEZONE,
    merge_coverage_intervals,
)
from product_intelligence.infrastructure.db.gsc_lookup_cache import (
    get_shared_gsc_lookup_cache,
)
from product_intelligence.infrastructure.db.intelligence.read_session import (
    require_sqlalchemy_context,
)
from product_intelligence.infrastructure.db.models import (
    GscImportRunModel,
    GscPageDailyFactModel,
    GscPropertyModel,
    SourceProductModel,
    SourceProductUrlAliasModel,
    SourceSystemModel,
)


class SqlAlchemyGscIntelligenceReader(GscIntelligenceReader):
    """Read-only SQLAlchemy adapter for GSC properties, attribution, and slices."""

    async def list_property_options(
        self,
        ctx: AnalyticalReadContext,
        *,
        source_code: str | None,
    ) -> tuple[IntelligencePropertyOption, ...]:
        session = require_sqlalchemy_context(ctx).session
        gsc_models = (
            await session.scalars(
                select(GscPropertyModel).order_by(GscPropertyModel.property_code.asc())
            )
        ).all()
        matching = [
            m for m in gsc_models if source_code is None or source_code in m.eligible_source_codes
        ]
        if not matching:
            return ()

        prop_ids = [m.id for m in matching]
        run_rows = (
            await session.execute(
                select(
                    GscImportRunModel.gsc_property_id,
                    GscImportRunModel.date_start,
                    GscImportRunModel.date_end,
                    GscImportRunModel.finished_at,
                    GscImportRunModel.started_at,
                ).where(
                    GscImportRunModel.gsc_property_id.in_(prop_ids),
                    GscImportRunModel.status == "succeeded",
                )
            )
        ).all()
        intervals_by_prop: dict[int, list[DateInterval]] = defaultdict(list)
        last_ok_by_prop: dict[int, datetime] = {}
        for row in run_rows:
            pid = int(row.gsc_property_id)
            intervals_by_prop[pid].append(DateInterval(start=row.date_start, end=row.date_end))
            ts = row.finished_at or row.started_at
            if ts is not None and (pid not in last_ok_by_prop or ts > last_ok_by_prop[pid]):
                last_ok_by_prop[pid] = ts

        fact_max_rows = (
            await session.execute(
                select(
                    GscPageDailyFactModel.gsc_property_id,
                    func.max(GscPageDailyFactModel.report_date),
                )
                .where(
                    GscPageDailyFactModel.gsc_property_id.in_(prop_ids),
                    GscPageDailyFactModel.report_definition == ACTIVE_GSC_REPORT_DEFINITION,
                    GscPageDailyFactModel.search_type == GSC_SEARCH_TYPE_WEB,
                )
                .group_by(GscPageDailyFactModel.gsc_property_id)
            )
        ).all()
        max_fact_by_prop: dict[int, date | None] = {int(r[0]): r[1] for r in fact_max_rows}

        options: list[IntelligencePropertyOption] = []
        for m in matching:
            merged = merge_coverage_intervals(intervals_by_prop.get(m.id, ()))
            options.append(
                IntelligencePropertyOption(
                    property_code=m.property_code,
                    display_name=m.display_name,
                    source_kind=m.source_kind,
                    eligible_source_codes=tuple(str(c) for c in m.eligible_source_codes),
                    site_url=m.site_url,
                    reporting_timezone=GSC_REPORTING_TIMEZONE,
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
        gsc_property_code: str | None,
        date_from: date,
        date_to: date,
    ) -> GscSourceAggregation:
        session = require_sqlalchemy_context(ctx).session
        prop, status = await self._load_property_and_status(
            session=session,
            source_code=source_code,
            gsc_property_code=gsc_property_code,
            date_from=date_from,
            date_to=date_to,
        )
        if prop is None or status.state != "matched_available":
            return GscSourceAggregation(
                availability=status,
                by_sp={},
                quality_stats=GscQualityStats(),
            )

        pagination_complete, data_state = await self._load_latest_run_quality(
            session=session,
            property_code=prop.property_code,
        )

        eligible_codes = [str(c) for c in prop.eligible_source_codes]
        canonical_hosts = frozenset(str(h).lower() for h in prop.canonical_hosts)
        allowed_catalog = canonical_hosts | frozenset(str(h).lower() for h in prop.snapshot_hosts)

        # Lightweight path -> set[source_product_id] lookup (avoids CanonicalProduct join)
        direct_sp_by_path: dict[str, set[int]] = defaultdict(set)
        cand_rows = (
            await session.execute(
                select(SourceProductModel.id, SourceProductModel.permalink)
                .join(
                    SourceSystemModel,
                    SourceProductModel.source_system_id == SourceSystemModel.id,
                )
                .where(
                    SourceSystemModel.code.in_(eligible_codes),
                    SourceProductModel.permalink.is_not(None),
                )
            )
        ).all()
        for sp_id, permalink in cand_rows:
            if not permalink:
                continue
            norm = normalize_url_for_store(permalink, allowed_hosts=allowed_catalog)
            if norm.host_allowed:
                direct_sp_by_path[norm.normalized_path].add(sp_id)

        alias_sp_by_path: dict[str, set[int]] = defaultdict(set)
        alias_rows = (
            await session.execute(
                select(
                    SourceProductUrlAliasModel.source_product_id,
                    SourceProductUrlAliasModel.normalized_path,
                )
                .join(
                    SourceSystemModel,
                    SourceProductUrlAliasModel.source_system_id == SourceSystemModel.id,
                )
                .where(
                    SourceSystemModel.code.in_(eligible_codes),
                    SourceProductUrlAliasModel.is_active.is_(True),
                )
            )
        ).all()
        for sp_id, norm_path in alias_rows:
            alias_sp_by_path[norm_path].add(sp_id)

        url_rows = (
            await session.execute(
                select(
                    GscPageDailyFactModel.raw_page_url,
                    func.sum(GscPageDailyFactModel.clicks).label("clicks"),
                    func.sum(GscPageDailyFactModel.impressions).label("impressions"),
                    func.sum(GscPageDailyFactModel.position_impressions_sum).label("pos_sum"),
                )
                .where(
                    GscPageDailyFactModel.gsc_property_id == prop.id,
                    GscPageDailyFactModel.report_definition == ACTIVE_GSC_REPORT_DEFINITION,
                    GscPageDailyFactModel.search_type == GSC_SEARCH_TYPE_WEB,
                    GscPageDailyFactModel.report_date >= date_from,
                    GscPageDailyFactModel.report_date <= date_to,
                )
                .group_by(GscPageDailyFactModel.raw_page_url)
            )
        ).all()

        by_sp, _, qstats = self._aggregate_url_rows(
            url_rows=url_rows,
            canonical_hosts=canonical_hosts,
            direct_sp_by_path=direct_sp_by_path,
            alias_sp_by_path=alias_sp_by_path,
            pagination_complete=pagination_complete,
            data_state=data_state,
            collect_source_maps=True,
        )
        assert by_sp is not None

        if not by_sp:
            return GscSourceAggregation(
                availability=SourceAvailabilityStatus(
                    state="observations_unmatched",
                    source_kind=status.source_kind,
                    property_code=status.property_code,
                    last_import_at=status.last_import_at,
                    last_import_status=status.last_import_status,
                    latest_data_date=status.latest_data_date,
                    note="GSC observations exist in this window, but none matched this source.",
                    external_property_id=status.external_property_id,
                ),
                by_sp={},
                quality_stats=qstats,
            )

        return GscSourceAggregation(
            availability=status,
            by_sp=by_sp,
            quality_stats=qstats,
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
        session = require_sqlalchemy_context(ctx).session
        prop, status = await self._load_property_and_status(
            session=session,
            source_code=source_code,
            gsc_property_code=gsc_property_code,
            date_from=date_from,
            date_to=date_to,
        )
        pagination_complete, data_state = await self._load_latest_run_quality(
            session=session,
            property_code=status.property_code,
        )
        qstats = GscQualityStats(
            pagination_complete=pagination_complete,
            data_state=data_state,
        )
        if prop is None or status.state != "matched_available":
            return GscDetailReadResult(
                performance=ProductGscPerformance(
                    availability=status,
                    clicks=None,
                    impressions=None,
                    ctr=None,
                    avg_position=None,
                    daily_trend=(),
                    language_breakdown=(),
                    observed_urls=(),
                ),
                quality_stats=qstats,
            )

        canonical_hosts, direct_idx, alias_idx = await self._load_lookup_for_property(session, prop)
        target_paths = self._collect_target_paths(
            direct_idx=direct_idx,
            alias_idx=alias_idx,
            target_sp_ids=target_sp_ids,
        )

        if not target_paths:
            return GscDetailReadResult(
                performance=ProductGscPerformance(
                    availability=SourceAvailabilityStatus(
                        state="no_observations_in_window",
                        source_kind=status.source_kind,
                        property_code=status.property_code,
                        last_import_at=status.last_import_at,
                        last_import_status=status.last_import_status,
                        latest_data_date=status.latest_data_date,
                        note="This product has no indexed URL paths mapped to this GSC property.",
                    ),
                    clicks=None,
                    impressions=None,
                    ctr=None,
                    avg_position=None,
                    daily_trend=(),
                    language_breakdown=(),
                    observed_urls=(),
                ),
                quality_stats=qstats,
            )

        fact_rows = (
            await session.execute(
                select(
                    GscPageDailyFactModel.report_date,
                    GscPageDailyFactModel.raw_page_url,
                    GscPageDailyFactModel.normalized_path,
                    GscPageDailyFactModel.clicks,
                    GscPageDailyFactModel.impressions,
                    GscPageDailyFactModel.position_impressions_sum,
                )
                .where(
                    GscPageDailyFactModel.gsc_property_id == prop.id,
                    GscPageDailyFactModel.report_definition == ACTIVE_GSC_REPORT_DEFINITION,
                    GscPageDailyFactModel.search_type == GSC_SEARCH_TYPE_WEB,
                    GscPageDailyFactModel.report_date >= date_from,
                    GscPageDailyFactModel.report_date <= date_to,
                    GscPageDailyFactModel.normalized_path.in_(list(target_paths)),
                )
                .order_by(GscPageDailyFactModel.report_date.asc())
            )
        ).all()

        total_clicks = 0
        total_impr = 0
        total_pos_sum = Decimal("0")
        daily_acc: dict[date, list[object]] = defaultdict(lambda: [0, 0, Decimal("0")])
        lang_acc: dict[str, dict[str, object]] = {}
        url_acc: dict[str, dict[str, object]] = {}

        for fact in fact_rows:
            res = resolve_gsc_page_url(
                raw_page_url=fact.raw_page_url,
                canonical_hosts=canonical_hosts,
                direct_by_path=direct_idx,
                alias_by_path=alias_idx,
            )
            if (
                res.classification != "matched_product"
                or res.source_product_id not in target_sp_ids
                or res.match_kind is None
            ):
                continue

            total_clicks += fact.clicks
            total_impr += fact.impressions
            total_pos_sum += fact.position_impressions_sum

            d_entry = daily_acc[fact.report_date]
            d_entry[0] = int(d_entry[0]) + fact.clicks  # type: ignore[arg-type]
            d_entry[1] = int(d_entry[1]) + fact.impressions  # type: ignore[arg-type]
            d_entry[2] = Decimal(str(d_entry[2])) + fact.position_impressions_sum

            lang = res.language_code or "unknown"
            if lang not in lang_acc:
                lang_acc[lang] = {
                    "genuine": False,
                    "fallback": False,
                    "clicks": 0,
                    "impr": 0,
                    "pos_sum": Decimal("0"),
                    "urls": set(),
                }
            l_entry = lang_acc[lang]
            if res.match_kind == "wpml_display_fallback":
                l_entry["fallback"] = True
            else:
                l_entry["genuine"] = True
            l_entry["clicks"] = int(l_entry["clicks"]) + fact.clicks  # type: ignore[arg-type]
            l_entry["impr"] = int(l_entry["impr"]) + fact.impressions  # type: ignore[arg-type]
            l_entry["pos_sum"] = Decimal(str(l_entry["pos_sum"])) + fact.position_impressions_sum
            cast(set[str], l_entry["urls"]).add(fact.raw_page_url)

            if fact.raw_page_url not in url_acc:
                url_acc[fact.raw_page_url] = {
                    "norm": fact.normalized_path,
                    "lang": res.language_code,
                    "kind": res.match_kind,
                    "rule": res.rule,
                    "prov": res.provenance,
                    "clicks": 0,
                    "impr": 0,
                    "pos_sum": Decimal("0"),
                }
            u_entry = url_acc[fact.raw_page_url]
            u_entry["clicks"] = int(u_entry["clicks"]) + fact.clicks  # type: ignore[arg-type]
            u_entry["impr"] = int(u_entry["impr"]) + fact.impressions  # type: ignore[arg-type]
            u_entry["pos_sum"] = Decimal(str(u_entry["pos_sum"])) + fact.position_impressions_sum

        if not url_acc:
            return GscDetailReadResult(
                performance=ProductGscPerformance(
                    availability=SourceAvailabilityStatus(
                        state="no_observations_in_window",
                        source_kind=status.source_kind,
                        property_code=status.property_code,
                        last_import_at=status.last_import_at,
                        last_import_status=status.last_import_status,
                        latest_data_date=status.latest_data_date,
                        note=(
                            f"No GSC observations recorded for this product in "
                            f"{date_from}..{date_to}. "
                            "Missing rows do not prove zero search activity."
                        ),
                    ),
                    clicks=None,
                    impressions=None,
                    ctr=None,
                    avg_position=None,
                    daily_trend=(),
                    language_breakdown=(),
                    observed_urls=(),
                ),
                quality_stats=qstats,
            )

        trend = tuple(
            ProductGscDailyPoint(
                report_date=d_key,
                clicks=int(d_val[0]),  # type: ignore[arg-type]
                impressions=int(d_val[1]),  # type: ignore[arg-type]
                ctr=compute_ctr(int(d_val[0]), int(d_val[1])),  # type: ignore[arg-type]
                avg_position=compute_weighted_position(
                    Decimal(str(d_val[2])),
                    int(d_val[1]),  # type: ignore[arg-type]
                ),
            )
            for d_key, d_val in sorted(daily_acc.items())
        )
        langs = tuple(
            ProductGscLanguageRow(
                language_code=lang_code,
                is_fallback_only=bool(v["fallback"]) and not bool(v["genuine"]),
                has_genuine_translation=bool(v["genuine"]),
                has_display_fallback=bool(v["fallback"]),
                clicks=int(v["clicks"]),  # type: ignore[arg-type]
                impressions=int(v["impr"]),  # type: ignore[arg-type]
                ctr=compute_ctr(int(v["clicks"]), int(v["impr"])),  # type: ignore[arg-type]
                avg_position=compute_weighted_position(
                    Decimal(str(v["pos_sum"])),
                    int(v["impr"]),  # type: ignore[arg-type]
                ),
                url_count=len(cast(set[str], v["urls"])),
            )
            for lang_code, v in sorted(
                lang_acc.items(),
                key=lambda kv: (-int(kv[1]["clicks"]), -int(kv[1]["impr"]), kv[0]),  # type: ignore[arg-type]
            )
        )
        urls = tuple(
            ProductGscUrlRow(
                raw_page_url=raw_u,
                normalized_path=str(v["norm"]),
                language_code=cast(str | None, v["lang"]),
                match_kind=cast(GscAliasType, v["kind"]),
                rule=str(v["rule"]),
                provenance=cast(str | None, v["prov"]),
                clicks=int(v["clicks"]),  # type: ignore[arg-type]
                impressions=int(v["impr"]),  # type: ignore[arg-type]
                ctr=compute_ctr(int(v["clicks"]), int(v["impr"])),  # type: ignore[arg-type]
                avg_position=compute_weighted_position(
                    Decimal(str(v["pos_sum"])),
                    int(v["impr"]),  # type: ignore[arg-type]
                ),
            )
            for raw_u, v in sorted(
                url_acc.items(),
                key=lambda kv: (-int(kv[1]["clicks"]), -int(kv[1]["impr"]), kv[0]),  # type: ignore[arg-type]
            )
        )

        return GscDetailReadResult(
            performance=ProductGscPerformance(
                availability=status,
                clicks=total_clicks,
                impressions=total_impr,
                ctr=compute_ctr(total_clicks, total_impr),
                avg_position=compute_weighted_position(total_pos_sum, total_impr),
                daily_trend=trend,
                language_breakdown=langs,
                observed_urls=urls,
            ),
            quality_stats=qstats,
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
        sql_ctx = require_sqlalchemy_context(ctx)
        session = sql_ctx.session
        cache = sql_ctx.cache

        gsc_prop, gsc_prop_status = await self._load_property_and_status(
            session=session,
            source_code=source_code,
            gsc_property_code=gsc_property_code,
            date_from=date_from,
            date_to=date_to,
        )
        gsc_min_date: date | None = None
        gsc_max_date: date | None = None
        pagination_complete: bool | None = None
        data_state: str | None = None
        gsc_qstats = GscQualityStats()
        gsc_acc: dict[int, TargetGscSliceInput] = {
            t_idx: TargetGscSliceInput() for t_idx in target_indices
        }
        source_gsc_by_sp: dict[int, GscSpAgg] | None = {} if collect_source_maps else None
        source_gsc_ambig_sp: set[int] | None = set() if collect_source_maps else None

        if gsc_prop is not None:
            gsc_bounds = (
                await session.execute(
                    select(
                        func.min(GscPageDailyFactModel.report_date),
                        func.max(GscPageDailyFactModel.report_date),
                    ).where(
                        GscPageDailyFactModel.gsc_property_id == gsc_prop.id,
                        GscPageDailyFactModel.report_definition == ACTIVE_GSC_REPORT_DEFINITION,
                        GscPageDailyFactModel.search_type == GSC_SEARCH_TYPE_WEB,
                    )
                )
            ).one()
            gsc_min_date, gsc_max_date = gsc_bounds[0], gsc_bounds[1]
            pagination_complete, data_state = await self._load_latest_run_quality(
                session=session, property_code=gsc_prop.property_code
            )
            gsc_qstats = GscQualityStats(
                pagination_complete=pagination_complete,
                data_state=data_state,
            )

        if gsc_prop is not None and gsc_prop_status.state == "matched_available":
            if cache.gsc_lookup is None:
                cache.gsc_lookup = await self._load_lookup_for_property(session, gsc_prop)
            canonical_hosts, direct_idx, alias_idx = cache.gsc_lookup
            target_paths = self._collect_target_paths(
                direct_idx=direct_idx,
                alias_idx=alias_idx,
                target_sp_ids=all_target_sp_ids,
            )

            if target_paths:
                fact_rows = (
                    await session.execute(
                        select(
                            GscPageDailyFactModel.report_date,
                            GscPageDailyFactModel.raw_page_url,
                            GscPageDailyFactModel.normalized_path,
                            GscPageDailyFactModel.clicks,
                            GscPageDailyFactModel.impressions,
                            GscPageDailyFactModel.position_impressions_sum,
                        )
                        .where(
                            GscPageDailyFactModel.gsc_property_id == gsc_prop.id,
                            GscPageDailyFactModel.report_definition == ACTIVE_GSC_REPORT_DEFINITION,
                            GscPageDailyFactModel.search_type == GSC_SEARCH_TYPE_WEB,
                            GscPageDailyFactModel.report_date >= date_from,
                            GscPageDailyFactModel.report_date <= date_to,
                            GscPageDailyFactModel.normalized_path.in_(list(target_paths)),
                        )
                        .order_by(GscPageDailyFactModel.report_date.asc())
                    )
                ).all()

                for fact in fact_rows:
                    res = resolve_gsc_page_url(
                        raw_page_url=fact.raw_page_url,
                        canonical_hosts=canonical_hosts,
                        direct_by_path=direct_idx,
                        alias_by_path=alias_idx,
                    )
                    if res.classification == "ambiguous":
                        hit_sp_ids = {
                            c.source_product_id for c in direct_idx.get(fact.normalized_path, [])
                        } | {a.source_product_id for a in alias_idx.get(fact.normalized_path, [])}
                        for sp_id in hit_sp_ids:
                            for t_idx in sp_to_target_indices.get(sp_id, []):
                                gsc_acc[t_idx].ambiguous_urls += 1
                        continue
                    if (
                        res.classification != "matched_product"
                        or res.source_product_id is None
                        or res.match_kind is None
                    ):
                        continue
                    for t_idx in sp_to_target_indices.get(res.source_product_id, []):
                        acc = gsc_acc[t_idx]
                        acc.clicks += fact.clicks
                        acc.impressions += fact.impressions
                        acc.pos_sum += fact.position_impressions_sum
                        acc.observed_urls += 1
                        daily_map = acc.ensure_daily()
                        day_bucket = daily_map.get(fact.report_date)
                        if day_bucket is None:
                            daily_map[fact.report_date] = [
                                fact.clicks,
                                fact.impressions,
                                fact.position_impressions_sum,
                            ]
                        else:
                            day_bucket[0] = int(day_bucket[0]) + fact.clicks
                            day_bucket[1] = int(day_bucket[1]) + fact.impressions
                            day_bucket[2] = Decimal(str(day_bucket[2])) + (
                                fact.position_impressions_sum
                            )

            url_sum_cols: list[Any] = [
                GscPageDailyFactModel.raw_page_url,
                func.sum(GscPageDailyFactModel.clicks).label("clicks"),
                func.sum(GscPageDailyFactModel.impressions).label("impressions"),
            ]
            if collect_source_maps:
                url_sum_cols.append(
                    func.sum(GscPageDailyFactModel.position_impressions_sum).label("pos_sum")
                )
            url_sum_rows = (
                await session.execute(
                    select(*url_sum_cols)
                    .where(
                        GscPageDailyFactModel.gsc_property_id == gsc_prop.id,
                        GscPageDailyFactModel.report_definition == ACTIVE_GSC_REPORT_DEFINITION,
                        GscPageDailyFactModel.search_type == GSC_SEARCH_TYPE_WEB,
                        GscPageDailyFactModel.report_date >= date_from,
                        GscPageDailyFactModel.report_date <= date_to,
                    )
                    .group_by(GscPageDailyFactModel.raw_page_url)
                )
            ).all()
            direct_sp_by_path: dict[str, set[int]] = {
                p: {c.source_product_id for c in cs} for p, cs in direct_idx.items()
            }
            alias_sp_by_path: dict[str, set[int]] = {
                p: {a.source_product_id for a in als} for p, als in alias_idx.items()
            }
            source_gsc_by_sp, source_gsc_ambig_sp, gsc_qstats = self._aggregate_url_rows(
                url_rows=url_sum_rows,
                canonical_hosts=canonical_hosts,
                direct_sp_by_path=direct_sp_by_path,
                alias_sp_by_path=alias_sp_by_path,
                pagination_complete=pagination_complete,
                data_state=data_state,
                collect_source_maps=collect_source_maps,
            )

        return GscSliceReadResult(
            property_code=gsc_prop.property_code if gsc_prop else None,
            availability=gsc_prop_status,
            imported_min_date=gsc_min_date,
            imported_max_date=gsc_max_date,
            quality_stats=gsc_qstats,
            per_target=gsc_acc,
            source_by_sp=source_gsc_by_sp,
            source_ambiguous_sp_ids=source_gsc_ambig_sp,
        )

    @staticmethod
    def _collect_target_paths(
        *,
        direct_idx: dict[str, list[GscCatalogCandidate]],
        alias_idx: dict[str, list[GscUrlAliasRecord]],
        target_sp_ids: set[int],
    ) -> set[str]:
        paths: set[str] = set()
        for path, cands in direct_idx.items():
            if any(c.source_product_id in target_sp_ids for c in cands):
                paths.add(path)
        for path, aliases in alias_idx.items():
            if any(a.source_product_id in target_sp_ids for a in aliases):
                paths.add(path)
        return paths

    @staticmethod
    def _aggregate_url_rows(
        *,
        url_rows: Sequence[Any],
        canonical_hosts: frozenset[str],
        direct_sp_by_path: Mapping[str, set[int]],
        alias_sp_by_path: Mapping[str, set[int]],
        pagination_complete: bool | None,
        data_state: str | None,
        collect_source_maps: bool,
    ) -> tuple[dict[int, GscSpAgg] | None, set[int] | None, GscQualityStats]:
        source_by_sp: dict[int, GscSpAgg] | None = {} if collect_source_maps else None
        source_ambig_sp: set[int] | None = set() if collect_source_maps else None
        tot_c = 0
        tot_i = 0
        mat_c = 0
        mat_i = 0
        amb_u = 0
        unm_prod = 0
        empty_sp: set[int] = set()
        for r in url_rows:
            cv = int(r.clicks)
            iv = int(r.impressions)
            tot_c += cv
            tot_i += iv
            norm = normalize_url_for_store(r.raw_page_url, allowed_hosts=canonical_hosts)
            if not norm.host_allowed:
                continue
            sp_hits = direct_sp_by_path.get(norm.normalized_path, empty_sp) | alias_sp_by_path.get(
                norm.normalized_path, empty_sp
            )
            if len(sp_hits) > 1:
                amb_u += 1
                if source_ambig_sp is not None:
                    source_ambig_sp.update(sp_hits)
            elif len(sp_hits) == 0:
                if is_potential_product_path(norm.normalized_path):
                    unm_prod += 1
            else:
                mat_c += cv
                mat_i += iv
                if source_by_sp is not None:
                    hit_sp = next(iter(sp_hits))
                    g_sp = source_by_sp.get(hit_sp)
                    if g_sp is None:
                        g_sp = GscSpAgg()
                        source_by_sp[hit_sp] = g_sp
                    g_sp.clicks += cv
                    g_sp.impressions += iv
                    g_sp.pos_sum += Decimal(str(r.pos_sum))

        qstats = GscQualityStats(
            matched_click_share=round(mat_c / tot_c, 4) if tot_c > 0 else None,
            matched_impression_share=round(mat_i / tot_i, 4) if tot_i > 0 else None,
            ambiguous_url_count=amb_u,
            unmatched_product_url_count=unm_prod,
            pagination_complete=pagination_complete,
            data_state=data_state,
        )
        return source_by_sp, source_ambig_sp, qstats

    async def _load_property_and_status(
        self,
        *,
        session: AsyncSession,
        source_code: str,
        gsc_property_code: str | None,
        date_from: date,
        date_to: date,
    ) -> tuple[GscPropertyModel | None, SourceAvailabilityStatus]:
        if gsc_property_code is not None:
            prop = await session.scalar(
                select(GscPropertyModel).where(GscPropertyModel.property_code == gsc_property_code)
            )
            if prop is None:
                raise GscNotFoundError(f"GSC property '{gsc_property_code}' was not found.")
            if source_code not in prop.eligible_source_codes:
                raise GscValidationError(
                    f"GSC property '{gsc_property_code}' is not eligible "
                    f"for source '{source_code}'."
                )
        else:
            all_props = (
                await session.scalars(
                    select(GscPropertyModel).order_by(GscPropertyModel.property_code.asc())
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
                    note=f"No Search Console property is configured for '{source_code}'.",
                )
            prop = matching[0]

        latest_run = await session.scalar(
            select(GscImportRunModel)
            .where(GscImportRunModel.gsc_property_id == prop.id)
            .order_by(GscImportRunModel.started_at.desc(), GscImportRunModel.id.desc())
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
                note=f"GSC property '{prop.property_code}' is configured but has no imports yet.",
            )

        latest_date = await session.scalar(
            select(func.max(GscPageDailyFactModel.report_date)).where(
                GscPageDailyFactModel.gsc_property_id == prop.id,
                GscPageDailyFactModel.report_definition == ACTIVE_GSC_REPORT_DEFINITION,
                GscPageDailyFactModel.search_type == GSC_SEARCH_TYPE_WEB,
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
                note=latest_run.error_summary or "Latest GSC import did not succeed.",
            )

        row_count = (
            await session.scalar(
                select(func.count(GscPageDailyFactModel.id)).where(
                    GscPageDailyFactModel.gsc_property_id == prop.id,
                    GscPageDailyFactModel.report_definition == ACTIVE_GSC_REPORT_DEFINITION,
                    GscPageDailyFactModel.search_type == GSC_SEARCH_TYPE_WEB,
                    GscPageDailyFactModel.report_date >= date_from,
                    GscPageDailyFactModel.report_date <= date_to,
                )
            )
        ) or 0
        if row_count == 0:
            return prop, SourceAvailabilityStatus(
                state="no_observations_in_window",
                source_kind=prop.source_kind,
                property_code=prop.property_code,
                last_import_at=latest_run.finished_at or latest_run.started_at,
                last_import_status=latest_run.status,
                latest_data_date=latest_date,
                note=(
                    f"No GSC observations imported for {date_from}..{date_to}. "
                    "Missing rows do not imply zero underlying search activity."
                ),
            )

        return prop, SourceAvailabilityStatus(
            state="matched_available",
            source_kind=prop.source_kind,
            property_code=prop.property_code,
            last_import_at=latest_run.finished_at or latest_run.started_at,
            last_import_status=latest_run.status,
            latest_data_date=latest_date,
            note="Real GSC page-level observations (type=web, dataState=final).",
            external_property_id=prop.site_url,
        )

    async def _load_lookup_for_property(
        self,
        session: AsyncSession,
        prop: GscPropertyModel,
    ) -> tuple[
        frozenset[str],
        dict[str, list[GscCatalogCandidate]],
        dict[str, list[GscUrlAliasRecord]],
    ]:
        eligible_codes = [str(c) for c in prop.eligible_source_codes]
        canonical_hosts = frozenset(str(h).lower() for h in prop.canonical_hosts)
        allowed_catalog = canonical_hosts | frozenset(str(h).lower() for h in prop.snapshot_hosts)
        direct_idx, alias_idx = await get_shared_gsc_lookup_cache().get_or_build(
            session,
            eligible_source_codes=eligible_codes,
            allowed_catalog_hosts=allowed_catalog,
        )
        return canonical_hosts, direct_idx, alias_idx

    async def _load_latest_run_quality(
        self,
        *,
        session: AsyncSession,
        property_code: str | None,
    ) -> tuple[bool | None, str | None]:
        if property_code is None:
            return None, None
        run = await session.scalar(
            select(GscImportRunModel)
            .join(GscPropertyModel, GscImportRunModel.gsc_property_id == GscPropertyModel.id)
            .where(
                GscPropertyModel.property_code == property_code,
                GscImportRunModel.status == "succeeded",
            )
            .order_by(GscImportRunModel.started_at.desc(), GscImportRunModel.id.desc())
            .limit(1)
        )
        if run is None:
            return None, None
        return (
            bool(run.quality_metadata.get("pagination_complete", True)),
            str(run.quality_metadata.get("data_state", "final")),
        )
