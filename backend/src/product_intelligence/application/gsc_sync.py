"""Application orchestration for read-only GSC Search Analytics sync and WPML alias import."""

from __future__ import annotations

import csv
from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal
from pathlib import Path

from product_intelligence.domain.gsc import (
    ACTIVE_GSC_REPORT_DEFINITION,
    GSC_DATA_STATE_FINAL,
    GSC_MAX_ROW_LIMIT,
    GSC_SEARCH_TYPE_WEB,
    GscIngestionRepository,
    GscPropertyConfig,
    GscReportRowInput,
    GscSearchAnalyticsClient,
    GscSyncResult,
    GscValidationError,
    NormalizedGscFactInput,
    SourceProductUrlAliasInput,
    compute_gsc_fact_content_hash,
    normalize_url_for_store,
)
from product_intelligence.domain.gsc_auth import GscTransportError
from product_intelligence.domain.localization import DEFAULT_WPML_PRODUCT_PREFIXES
from product_intelligence.domain.sync import SyncExecutionFence


class GscReportSyncService:
    """Fetch complete GSC date+page web reports and persist atomically."""

    def __init__(
        self,
        *,
        client: GscSearchAnalyticsClient,
        ingestion_repository: GscIngestionRepository,
    ) -> None:
        self._client = client
        self._repository = ingestion_repository

    async def sync_report(
        self,
        config: GscPropertyConfig,
        *,
        date_start: date,
        date_end: date,
        row_limit: int = GSC_MAX_ROW_LIMIT,
        max_pages: int = 20,
        fence: SyncExecutionFence | None = None,
    ) -> GscSyncResult:
        """Paginate searchAnalytics.query (type=web, dataState=final) and import atomically."""
        if date_start > date_end:
            raise GscValidationError(f"date_start ({date_start}) must be <= date_end ({date_end}).")
        if not config.site_url.strip():
            raise GscValidationError("site_url must not be empty.")
        if row_limit < 1 or row_limit > GSC_MAX_ROW_LIMIT:
            raise GscValidationError(f"row_limit must be between 1 and {GSC_MAX_ROW_LIMIT}.")
        if max_pages < 1:
            raise GscValidationError("max_pages must be >= 1.")

        await self._repository.upsert_property(config)

        fixture_name = f"gsc_api:{config.site_url.strip()}"
        all_rows: list[GscReportRowInput] = []
        pages_fetched = 0
        start_row = 0
        response_agg_type: str | None = None
        pagination_complete = False

        async def _record_failure(reason: str) -> None:
            await self._repository.record_failed_import(
                property_code=config.property_code,
                report_definition=ACTIVE_GSC_REPORT_DEFINITION,
                fixture_name=fixture_name,
                date_start=date_start,
                date_end=date_end,
                search_type=GSC_SEARCH_TYPE_WEB,
                data_state=GSC_DATA_STATE_FINAL,
                total_records=len(all_rows),
                quality_metadata={
                    "site_url": config.site_url,
                    "pages_fetched": pages_fetched,
                    "row_limit": row_limit,
                    "pagination_complete": pagination_complete,
                    "response_aggregation_type": response_agg_type,
                },
                error_summary=reason,
            )

        while pages_fetched < max_pages:
            try:
                page = await self._client.query_search_analytics_page(
                    site_url=config.site_url,
                    date_start=date_start,
                    date_end=date_end,
                    dimensions=("date", "page"),
                    search_type=GSC_SEARCH_TYPE_WEB,
                    data_state=GSC_DATA_STATE_FINAL,
                    aggregation_type="byPage",
                    row_limit=row_limit,
                    start_row=start_row,
                )
            except GscTransportError as exc:
                await _record_failure(str(exc))
                raise

            pages_fetched += 1
            if response_agg_type is None:
                response_agg_type = page.response_aggregation_type

            all_rows.extend(page.rows)
            if len(page.rows) < row_limit:
                pagination_complete = True
                break
            start_row += len(page.rows)

        if not pagination_complete:
            msg = (
                f"Incomplete GSC pagination: reached max_pages={max_pages} "
                f"with row_limit={row_limit}; refusing partial snapshot replacement."
            )
            await _record_failure(msg)
            raise GscValidationError(msg)

        canonical_hosts = frozenset(h.lower() for h in config.canonical_hosts)
        facts: list[NormalizedGscFactInput] = []
        for row in all_rows:
            if row.report_date < date_start or row.report_date > date_end:
                msg = (
                    f"GSC row date {row.report_date} is outside requested "
                    f"window {date_start}..{date_end}."
                )
                await _record_failure(msg)
                raise GscValidationError(msg)

            norm = normalize_url_for_store(row.raw_page_url, allowed_hosts=canonical_hosts)
            pos_impr_sum = (row.reported_position * Decimal(row.impressions)).quantize(
                Decimal("0.000001")
            )
            content_hash = compute_gsc_fact_content_hash(
                report_date=row.report_date,
                search_type=GSC_SEARCH_TYPE_WEB,
                raw_page_url=row.raw_page_url,
                clicks=row.clicks,
                impressions=row.impressions,
                reported_position=row.reported_position,
            )
            facts.append(
                NormalizedGscFactInput(
                    report_date=row.report_date,
                    search_type=GSC_SEARCH_TYPE_WEB,
                    raw_page_url=row.raw_page_url,
                    normalized_path=norm.normalized_path,
                    clicks=row.clicks,
                    impressions=row.impressions,
                    reported_position=row.reported_position,
                    position_impressions_sum=pos_impr_sum,
                    content_hash=content_hash,
                )
            )

        quality_meta: dict[str, object] = {
            "site_url": config.site_url,
            "pages_fetched": pages_fetched,
            "row_limit": row_limit,
            "pagination_complete": pagination_complete,
            "response_aggregation_type": response_agg_type,
            "data_state": GSC_DATA_STATE_FINAL,
            "reported_rows_caveat": (
                "Page-level GSC rows omit anonymized/thresholded queries and may differ "
                "from property-level totals due to multi-URL SERP impressions."
            ),
        }
        if fence is not None:
            summary = await self._repository.import_facts_snapshot(
                property_code=config.property_code,
                report_definition=ACTIVE_GSC_REPORT_DEFINITION,
                fixture_name=fixture_name,
                date_start=date_start,
                date_end=date_end,
                search_type=GSC_SEARCH_TYPE_WEB,
                data_state=GSC_DATA_STATE_FINAL,
                quality_metadata=quality_meta,
                facts=facts,
                fence=fence,
            )
        else:
            summary = await self._repository.import_facts_snapshot(
                property_code=config.property_code,
                report_definition=ACTIVE_GSC_REPORT_DEFINITION,
                fixture_name=fixture_name,
                date_start=date_start,
                date_end=date_end,
                search_type=GSC_SEARCH_TYPE_WEB,
                data_state=GSC_DATA_STATE_FINAL,
                quality_metadata=quality_meta,
                facts=facts,
            )

        return GscSyncResult(
            property_code=config.property_code,
            site_url=config.site_url,
            date_start=date_start,
            date_end=date_end,
            report_definition=ACTIVE_GSC_REPORT_DEFINITION,
            rows_fetched=len(all_rows),
            pages_fetched=pages_fetched,
            import_summary=summary,
        )


class GscAliasImportService:
    """Import verified WPML translation URL aliases into source_product_url_aliases."""

    def __init__(self, ingestion_repository: GscIngestionRepository) -> None:
        self._repository = ingestion_repository

    async def import_wpml_tsv(
        self,
        *,
        source_code: str,
        tsv_path: Path,
        base_url: str,
        provenance_prefix: str = "wpml_trid",
        lang_product_prefixes: Mapping[str, str] | None = None,
    ) -> tuple[int, int]:
        """Load verified WPML trid TSV export and persist conflict-free aliases."""
        if not tsv_path.is_file():
            raise GscValidationError(f"WPML TSV file does not exist: {tsv_path}")

        prefixes = (
            lang_product_prefixes
            if lang_product_prefixes is not None
            else DEFAULT_WPML_PRODUCT_PREFIXES
        )
        cleaned_base = base_url.rstrip("/")
        aliases: list[SourceProductUrlAliasInput] = []
        with tsv_path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle, delimiter="\t")
            for row in reader:
                es_post_id = (row.get("es_post_id") or "").strip()
                lang = (row.get("language_code") or "").strip().lower()
                slug = (row.get("post_name") or "").strip()
                trid = (row.get("trid") or "").strip()
                trans_id = (row.get("trans_post_id") or "").strip()
                prefix = prefixes.get(lang)
                if not es_post_id or lang == "es" or not prefix or not slug:
                    continue
                norm_path = f"{prefix}{slug.lower()}/"
                ref_url = f"{cleaned_base}{norm_path}"
                aliases.append(
                    SourceProductUrlAliasInput(
                        source_code=source_code,
                        source_product_external_id=es_post_id,
                        normalized_path=norm_path,
                        reference_url=ref_url,
                        language_code=lang,
                        alias_type="wpml_translation",
                        provenance=f"{provenance_prefix}:{trid}:post:{trans_id}",
                    )
                )

        return await self.import_aliases(source_code=source_code, aliases=aliases)

    async def import_aliases(
        self,
        *,
        source_code: str,
        aliases: Sequence[SourceProductUrlAliasInput],
    ) -> tuple[int, int]:
        """Persist pre-validated URL aliases with conflict rejection."""
        return await self._repository.sync_url_aliases(
            source_code=source_code,
            aliases=aliases,
        )
