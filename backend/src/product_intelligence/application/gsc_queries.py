"""Read-only application query service for GSC organic search analytics."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from product_intelligence.domain.auth import AnalyticalAuthorizationError, PrincipalContext
from product_intelligence.domain.gsc import (
    ACTIVE_GSC_REPORT_DEFINITION,
    GSC_SEARCH_TYPE_WEB,
    GscFactRecord,
    GscImportRunView,
    GscNotFoundError,
    GscPropertyConfig,
    GscPropertyView,
    GscQueryRepository,
    GscUrlClassification,
    GscUrlResolution,
    GscValidationError,
    build_gsc_lookup_index,
    compute_ctr,
    compute_weighted_position,
    resolve_gsc_page_url,
)
from product_intelligence.domain.policies import (
    AnalyticalWindowPolicy,
    validate_inclusive_date_window,
)

GscProductSortField = Literal["clicks", "impressions", "ctr", "position", "title"]
GscPageSortField = Literal["clicks", "impressions", "ctr", "position", "url"]
SortDirection = Literal["asc", "desc"]


@dataclass(frozen=True, slots=True)
class GscBucketTotals:
    """Exact counts and weighted metrics for a URL classification bucket."""

    classification: GscUrlClassification
    distinct_urls: int
    observation_rows: int
    clicks: int
    impressions: int
    ctr: float | None
    avg_position: float | None
    click_share: float | None
    impression_share: float | None


@dataclass(frozen=True, slots=True)
class GscDailyMetricPoint:
    """Daily organic search metric totals for trend visualization."""

    report_date: date
    observation_rows: int
    distinct_urls: int
    clicks: int
    impressions: int
    ctr: float | None
    avg_position: float | None


@dataclass(frozen=True, slots=True)
class GscQualitySummary:
    """Import freshness and source completeness limitations for the queried window."""

    last_import_at: datetime | None
    latest_data_date: date | None
    data_state: str
    pagination_complete: bool
    completeness_note: str


@dataclass(frozen=True, slots=True)
class GscSummaryView:
    """Property-level reported GSC row summary, coverage breakdown, and daily trend."""

    property_code: str
    display_name: str
    site_url: str
    search_type: str
    date_from: date
    date_to: date
    total_observation_rows: int
    distinct_raw_urls: int
    distinct_normalized_paths: int
    total_clicks: int
    total_impressions: int
    ctr: float | None
    avg_position: float | None
    matched_url_count: int
    matched_clicks: int
    matched_impressions: int
    matched_click_share: float | None
    matched_impression_share: float | None
    classification_breakdown: tuple[GscBucketTotals, ...]
    daily_trend: tuple[GscDailyMetricPoint, ...]
    quality: GscQualitySummary


@dataclass(frozen=True, slots=True)
class GscProductPerformanceRow:
    """Canonical-product aggregated organic search performance."""

    canonical_product_id: int
    canonical_title: str
    matched_sources: tuple[str, ...]
    matched_skus: tuple[str, ...]
    matched_languages: tuple[str, ...]
    translated_languages: tuple[str, ...]
    fallback_languages: tuple[str, ...]
    matched_urls: tuple[str, ...]
    clicks: int
    impressions: int
    ctr: float | None
    avg_position: float | None
    observation_rows: int


@dataclass(frozen=True, slots=True)
class GscProductPerformancePage:
    """Paginated canonical-product organic search performance."""

    items: tuple[GscProductPerformanceRow, ...]
    total: int
    page: int
    page_size: int
    total_pages: int


@dataclass(frozen=True, slots=True)
class GscPageObservationRow:
    """Page-level aggregated organic search observation with URL attribution status."""

    raw_page_url: str
    normalized_path: str
    classification: GscUrlClassification
    match_kind: str | None
    source_product_id: int | None
    canonical_product_id: int | None
    canonical_title: str | None
    sku: str | None
    language_code: str | None
    provenance: str | None
    rule: str
    explanation: str
    clicks: int
    impressions: int
    ctr: float | None
    avg_position: float | None
    observation_rows: int


@dataclass(frozen=True, slots=True)
class GscPageObservationPage:
    """Paginated page-level GSC observations."""

    items: tuple[GscPageObservationRow, ...]
    total: int
    page: int
    page_size: int
    total_pages: int


class GscQueryService:
    """Read-only analytical query service for GSC Search Analytics."""

    def __init__(
        self,
        repository: GscQueryRepository,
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

    async def list_properties(
        self,
        *,
        principal: PrincipalContext | None = None,
    ) -> tuple[GscPropertyView, ...]:
        """List configured GSC properties authorized for caller."""
        caller = self._require_principal(principal)
        props = await self._repository.list_properties()
        if caller.allow_all_scopes:
            return props
        return tuple(p for p in props if caller.allows_gsc_property(p.property_code))

    async def list_import_runs(
        self,
        *,
        property_code: str | None = None,
        limit: int = 20,
        principal: PrincipalContext | None = None,
    ) -> tuple[GscImportRunView, ...]:
        """List recent GSC import runs within caller scope."""
        caller = self._require_principal(principal)
        if property_code is not None:
            caller.require_gsc_property(property_code)
            return await self._repository.list_import_runs(property_code=property_code, limit=limit)
        runs = await self._repository.list_import_runs(property_code=None, limit=limit)
        if caller.allow_all_scopes:
            return runs
        return tuple(r for r in runs if caller.allows_gsc_property(r.property_code))

    async def get_summary(
        self,
        *,
        property_code: str,
        date_from: date,
        date_to: date,
        principal: PrincipalContext | None = None,
    ) -> GscSummaryView:
        """Compute reported GSC row totals, 5-bucket coverage, and daily trend."""
        prop, facts, resolutions = await self._load_and_resolve(
            property_code=property_code,
            date_from=date_from,
            date_to=date_to,
            principal=principal,
        )
        runs = await self._repository.list_import_runs(property_code=property_code, limit=5)

        total_clicks = 0
        total_impressions = 0
        total_pos_impr = Decimal("0")
        raw_urls: set[str] = set()
        norm_paths: set[str] = set()

        bucket_data: dict[GscUrlClassification, dict[str, object]] = {
            "matched_product": {
                "urls": set(),
                "rows": 0,
                "clicks": 0,
                "impr": 0,
                "pos": Decimal("0"),
            },
            "unmatched_potential_product": {
                "urls": set(),
                "rows": 0,
                "clicks": 0,
                "impr": 0,
                "pos": Decimal("0"),
            },
            "ambiguous": {"urls": set(), "rows": 0, "clicks": 0, "impr": 0, "pos": Decimal("0")},
            "recognized_non_product": {
                "urls": set(),
                "rows": 0,
                "clicks": 0,
                "impr": 0,
                "pos": Decimal("0"),
            },
            "other_unresolved": {
                "urls": set(),
                "rows": 0,
                "clicks": 0,
                "impr": 0,
                "pos": Decimal("0"),
            },
        }

        daily_data: dict[date, dict[str, object]] = defaultdict(
            lambda: {"urls": set(), "rows": 0, "clicks": 0, "impr": 0, "pos": Decimal("0")}
        )
        latest_data_date: date | None = None

        for fact in facts:
            res = resolutions[fact.raw_page_url]
            total_clicks += fact.clicks
            total_impressions += fact.impressions
            total_pos_impr += fact.position_impressions_sum
            raw_urls.add(fact.raw_page_url)
            norm_paths.add(fact.normalized_path)
            if latest_data_date is None or fact.report_date > latest_data_date:
                latest_data_date = fact.report_date

            b = bucket_data[res.classification]
            cast_set(b["urls"]).add(fact.raw_page_url)
            b["rows"] = int(b["rows"]) + 1  # type: ignore[arg-type]
            b["clicks"] = int(b["clicks"]) + fact.clicks  # type: ignore[arg-type]
            b["impr"] = int(b["impr"]) + fact.impressions  # type: ignore[arg-type]
            b["pos"] = Decimal(str(b["pos"])) + fact.position_impressions_sum

            d = daily_data[fact.report_date]
            cast_set(d["urls"]).add(fact.raw_page_url)
            d["rows"] = int(d["rows"]) + 1  # type: ignore[arg-type]
            d["clicks"] = int(d["clicks"]) + fact.clicks  # type: ignore[arg-type]
            d["impr"] = int(d["impr"]) + fact.impressions  # type: ignore[arg-type]
            d["pos"] = Decimal(str(d["pos"])) + fact.position_impressions_sum

        breakdown: list[GscBucketTotals] = []
        for cls_name in (
            "matched_product",
            "unmatched_potential_product",
            "ambiguous",
            "recognized_non_product",
            "other_unresolved",
        ):
            b = bucket_data[cls_name]
            b_clicks = int(b["clicks"])  # type: ignore[arg-type]
            b_impr = int(b["impr"])  # type: ignore[arg-type]
            b_pos = Decimal(str(b["pos"]))
            breakdown.append(
                GscBucketTotals(
                    classification=cls_name,
                    distinct_urls=len(cast_set(b["urls"])),
                    observation_rows=int(b["rows"]),  # type: ignore[arg-type]
                    clicks=b_clicks,
                    impressions=b_impr,
                    ctr=compute_ctr(b_clicks, b_impr),
                    avg_position=compute_weighted_position(b_pos, b_impr),
                    click_share=(b_clicks / total_clicks) if total_clicks > 0 else None,
                    impression_share=(b_impr / total_impressions)
                    if total_impressions > 0
                    else None,
                )
            )

        matched_bucket = breakdown[0]
        trend = tuple(
            GscDailyMetricPoint(
                report_date=d_key,
                observation_rows=int(d_val["rows"]),  # type: ignore[arg-type]
                distinct_urls=len(cast_set(d_val["urls"])),
                clicks=int(d_val["clicks"]),  # type: ignore[arg-type]
                impressions=int(d_val["impr"]),  # type: ignore[arg-type]
                ctr=compute_ctr(int(d_val["clicks"]), int(d_val["impr"])),  # type: ignore[arg-type]
                avg_position=compute_weighted_position(
                    Decimal(str(d_val["pos"])),
                    int(d_val["impr"]),  # type: ignore[arg-type]
                ),
            )
            for d_key, d_val in sorted(daily_data.items())
        )

        succeeded_runs = [r for r in runs if r.status == "succeeded"]
        latest_run = succeeded_runs[0] if succeeded_runs else None
        pagination_complete = (
            bool(latest_run.quality_metadata.get("pagination_complete", True))
            if latest_run is not None
            else True
        )

        return GscSummaryView(
            property_code=prop.property_code,
            display_name=prop.display_name,
            site_url=prop.site_url,
            search_type=prop.search_type,
            date_from=date_from,
            date_to=date_to,
            total_observation_rows=len(facts),
            distinct_raw_urls=len(raw_urls),
            distinct_normalized_paths=len(norm_paths),
            total_clicks=total_clicks,
            total_impressions=total_impressions,
            ctr=compute_ctr(total_clicks, total_impressions),
            avg_position=compute_weighted_position(total_pos_impr, total_impressions),
            matched_url_count=matched_bucket.distinct_urls,
            matched_clicks=matched_bucket.clicks,
            matched_impressions=matched_bucket.impressions,
            matched_click_share=matched_bucket.click_share,
            matched_impression_share=matched_bucket.impression_share,
            classification_breakdown=tuple(breakdown),
            daily_trend=trend,
            quality=GscQualitySummary(
                last_import_at=(
                    latest_run.finished_at or latest_run.started_at
                    if latest_run is not None
                    else None
                ),
                latest_data_date=latest_data_date,
                data_state=latest_run.data_state if latest_run is not None else "final",
                pagination_complete=pagination_complete,
                completeness_note=(
                    "Totals reflect reported GSC page-level rows (type=web, dataState=final). "
                    "Anonymized queries are omitted by Google, and missing rows do not prove "
                    "zero search activity."
                ),
            ),
        )

    async def list_products(
        self,
        *,
        property_code: str,
        date_from: date,
        date_to: date,
        page: int = 1,
        page_size: int = 25,
        sort_by: GscProductSortField = "clicks",
        sort_dir: SortDirection = "desc",
        q: str | None = None,
        principal: PrincipalContext | None = None,
    ) -> GscProductPerformancePage:
        """Return canonical-product aggregated organic search performance."""
        _, facts, resolutions = await self._load_and_resolve(
            property_code=property_code,
            date_from=date_from,
            date_to=date_to,
            principal=principal,
        )

        grouped: dict[int, dict[str, object]] = {}
        for fact in facts:
            res = resolutions[fact.raw_page_url]
            if res.classification != "matched_product" or res.canonical_product_id is None:
                continue
            cid = res.canonical_product_id
            if cid not in grouped:
                grouped[cid] = {
                    "title": res.canonical_title or f"Canonical #{cid}",
                    "sources": set(),
                    "skus": set(),
                    "langs": set(),
                    "translated_langs": set(),
                    "fallback_langs": set(),
                    "urls": set(),
                    "clicks": 0,
                    "impr": 0,
                    "pos": Decimal("0"),
                    "rows": 0,
                }
            g = grouped[cid]
            if res.source_code:
                cast_set(g["sources"]).add(res.source_code)
            if res.sku:
                cast_set(g["skus"]).add(res.sku)
            if res.language_code:
                cast_set(g["langs"]).add(res.language_code)
                if res.match_kind == "wpml_display_fallback":
                    cast_set(g["fallback_langs"]).add(res.language_code)
                else:
                    cast_set(g["translated_langs"]).add(res.language_code)
            cast_set(g["urls"]).add(fact.raw_page_url)
            g["clicks"] = int(g["clicks"]) + fact.clicks  # type: ignore[arg-type]
            g["impr"] = int(g["impr"]) + fact.impressions  # type: ignore[arg-type]
            g["pos"] = Decimal(str(g["pos"])) + fact.position_impressions_sum
            g["rows"] = int(g["rows"]) + 1  # type: ignore[arg-type]

        rows: list[GscProductPerformanceRow] = []
        search_term = q.strip().lower() if q else ""
        for cid, g in grouped.items():
            title = str(g["title"])
            skus = tuple(sorted(cast_set(g["skus"])))
            if search_term and (
                search_term not in title.lower() and not any(search_term in s.lower() for s in skus)
            ):
                continue
            clicks = int(g["clicks"])  # type: ignore[arg-type]
            impr = int(g["impr"])  # type: ignore[arg-type]
            rows.append(
                GscProductPerformanceRow(
                    canonical_product_id=cid,
                    canonical_title=title,
                    matched_sources=tuple(sorted(cast_set(g["sources"]))),
                    matched_skus=skus,
                    matched_languages=tuple(sorted(cast_set(g["langs"]))),
                    translated_languages=tuple(sorted(cast_set(g["translated_langs"]))),
                    fallback_languages=tuple(sorted(cast_set(g["fallback_langs"]))),
                    matched_urls=tuple(sorted(cast_set(g["urls"]))),
                    clicks=clicks,
                    impressions=impr,
                    ctr=compute_ctr(clicks, impr),
                    avg_position=compute_weighted_position(Decimal(str(g["pos"])), impr),
                    observation_rows=int(g["rows"]),  # type: ignore[arg-type]
                )
            )

        reverse = sort_dir == "desc"
        if sort_by == "title":
            rows.sort(
                key=lambda r: (r.canonical_title.lower(), r.canonical_product_id), reverse=reverse
            )
        elif sort_by == "ctr":
            rows.sort(
                key=lambda r: (r.ctr or -1.0, r.clicks, r.canonical_product_id), reverse=reverse
            )
        elif sort_by == "position":
            rows.sort(
                key=lambda r: (
                    r.avg_position if r.avg_position is not None else 9999.0,
                    r.canonical_product_id,
                ),
                reverse=reverse,
            )
        elif sort_by == "impressions":
            rows.sort(
                key=lambda r: (r.impressions, r.clicks, r.canonical_product_id), reverse=reverse
            )
        else:
            rows.sort(
                key=lambda r: (r.clicks, r.impressions, r.canonical_product_id), reverse=reverse
            )

        total = len(rows)
        total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1
        offset = (page - 1) * page_size
        return GscProductPerformancePage(
            items=tuple(rows[offset : offset + page_size]),
            total=total,
            page=page,
            page_size=page_size,
            total_pages=total_pages,
        )

    async def list_pages(
        self,
        *,
        property_code: str,
        date_from: date,
        date_to: date,
        classification: GscUrlClassification | None = None,
        page: int = 1,
        page_size: int = 25,
        sort_by: GscPageSortField = "clicks",
        sort_dir: SortDirection = "desc",
        q: str | None = None,
        principal: PrincipalContext | None = None,
    ) -> GscPageObservationPage:
        """Return page-level aggregated GSC observations with attribution status."""
        _, facts, resolutions = await self._load_and_resolve(
            property_code=property_code,
            date_from=date_from,
            date_to=date_to,
            principal=principal,
        )

        grouped: dict[str, dict[str, object]] = {}
        for fact in facts:
            res = resolutions[fact.raw_page_url]
            if classification is not None and res.classification != classification:
                continue
            if fact.raw_page_url not in grouped:
                grouped[fact.raw_page_url] = {
                    "norm": fact.normalized_path,
                    "res": res,
                    "clicks": 0,
                    "impr": 0,
                    "pos": Decimal("0"),
                    "rows": 0,
                }
            g = grouped[fact.raw_page_url]
            g["clicks"] = int(g["clicks"]) + fact.clicks  # type: ignore[arg-type]
            g["impr"] = int(g["impr"]) + fact.impressions  # type: ignore[arg-type]
            g["pos"] = Decimal(str(g["pos"])) + fact.position_impressions_sum
            g["rows"] = int(g["rows"]) + 1  # type: ignore[arg-type]

        search_term = q.strip().lower() if q else ""
        items: list[GscPageObservationRow] = []
        for raw_url, g in grouped.items():
            res = g["res"]
            assert isinstance(res, GscUrlResolution)
            if search_term and (
                search_term not in raw_url.lower()
                and not (res.canonical_title and search_term in res.canonical_title.lower())
                and not (res.sku and search_term in res.sku.lower())
            ):
                continue
            clicks = int(g["clicks"])  # type: ignore[arg-type]
            impr = int(g["impr"])  # type: ignore[arg-type]
            items.append(
                GscPageObservationRow(
                    raw_page_url=raw_url,
                    normalized_path=str(g["norm"]),
                    classification=res.classification,
                    match_kind=res.match_kind,
                    source_product_id=res.source_product_id,
                    canonical_product_id=res.canonical_product_id,
                    canonical_title=res.canonical_title,
                    sku=res.sku,
                    language_code=res.language_code,
                    provenance=res.provenance,
                    rule=res.rule,
                    explanation=res.explanation,
                    clicks=clicks,
                    impressions=impr,
                    ctr=compute_ctr(clicks, impr),
                    avg_position=compute_weighted_position(Decimal(str(g["pos"])), impr),
                    observation_rows=int(g["rows"]),  # type: ignore[arg-type]
                )
            )

        reverse = sort_dir == "desc"
        if sort_by == "url":
            items.sort(key=lambda r: r.raw_page_url.lower(), reverse=reverse)
        elif sort_by == "ctr":
            items.sort(key=lambda r: (r.ctr or -1.0, r.clicks, r.raw_page_url), reverse=reverse)
        elif sort_by == "position":
            items.sort(
                key=lambda r: (
                    r.avg_position if r.avg_position is not None else 9999.0,
                    r.raw_page_url,
                ),
                reverse=reverse,
            )
        elif sort_by == "impressions":
            items.sort(key=lambda r: (r.impressions, r.clicks, r.raw_page_url), reverse=reverse)
        else:
            items.sort(key=lambda r: (r.clicks, r.impressions, r.raw_page_url), reverse=reverse)

        total = len(items)
        total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1
        offset = (page - 1) * page_size
        return GscPageObservationPage(
            items=tuple(items[offset : offset + page_size]),
            total=total,
            page=page,
            page_size=page_size,
            total_pages=total_pages,
        )

    async def _load_and_resolve(
        self,
        *,
        property_code: str,
        date_from: date,
        date_to: date,
        principal: PrincipalContext | None = None,
    ) -> tuple[GscPropertyConfig, tuple[GscFactRecord, ...], dict[str, GscUrlResolution]]:
        caller = self._require_principal(principal)
        caller.require_gsc_property(property_code)
        validate_inclusive_date_window(
            date_from=date_from,
            date_to=date_to,
            max_days=self._window_policy.max_overview_days,
            scope_label="GSC organic overview",
            error_cls=GscValidationError,
        )
        prop = await self._repository.get_property(property_code)
        if prop is None:
            raise GscNotFoundError(f"GSC property '{property_code}' was not found.")

        facts = await self._repository.list_facts_for_window(
            property_code=property_code,
            report_definition=ACTIVE_GSC_REPORT_DEFINITION,
            search_type=GSC_SEARCH_TYPE_WEB,
            date_from=date_from,
            date_to=date_to,
        )
        candidates = await self._repository.list_eligible_candidates(prop.eligible_source_codes)
        aliases = await self._repository.list_url_aliases(prop.eligible_source_codes)

        canonical_hosts = frozenset(h.lower() for h in prop.canonical_hosts)
        allowed_catalog_hosts = canonical_hosts | frozenset(h.lower() for h in prop.snapshot_hosts)
        direct_by_path, alias_by_path = build_gsc_lookup_index(
            candidates=candidates,
            aliases=aliases,
            allowed_catalog_hosts=allowed_catalog_hosts,
        )

        resolutions: dict[str, GscUrlResolution] = {}
        for fact in facts:
            if fact.raw_page_url not in resolutions:
                resolutions[fact.raw_page_url] = resolve_gsc_page_url(
                    raw_page_url=fact.raw_page_url,
                    canonical_hosts=canonical_hosts,
                    direct_by_path=direct_by_path,
                    alias_by_path=alias_by_path,
                )

        return prop, facts, resolutions


def cast_set(obj: object) -> set[str]:
    """Narrow dynamic dict value to set[str] for strict type checking."""
    assert isinstance(obj, set)
    return obj  # type: ignore[return-value]
