"""Application orchestration for live read-only GA4 Data API v1beta report sync."""

from __future__ import annotations

from datetime import date

from product_intelligence.application.analytics_ingestion import AnalyticsIngestionService
from product_intelligence.domain.analytics import (
    ACTIVE_GA4_REPORT_DEFINITION,
    AnalyticsIngestionRepository,
    AnalyticsPropertyConfig,
    AnalyticsValidationError,
)
from product_intelligence.domain.ga4_connector import (
    GA4_ITEM_REPORT_DIMENSIONS,
    GA4_ITEM_REPORT_METRICS,
    Ga4ConnectorConfig,
    Ga4DataApiClient,
    Ga4ReportRow,
    Ga4SyncResult,
    Ga4TransportError,
)
from product_intelligence.domain.sync import SyncExecutionFence


class Ga4ReportSyncService:
    """Fetch complete GA4 item reports via Data API v1beta and persist atomically."""

    def __init__(
        self,
        *,
        client: Ga4DataApiClient,
        ingestion_service: AnalyticsIngestionService,
        ingestion_repository: AnalyticsIngestionRepository,
    ) -> None:
        self._client = client
        self._ingestion_service = ingestion_service
        self._ingestion_repository = ingestion_repository

    async def sync_report(
        self,
        config: Ga4ConnectorConfig,
        *,
        date_start: date,
        date_end: date,
        skip_compatibility_check: bool = False,
        fence: SyncExecutionFence | None = None,
    ) -> Ga4SyncResult:
        """Validate property compatibility, paginate full report, and import atomically."""
        if date_start > date_end:
            raise AnalyticsValidationError(
                f"date_start ({date_start}) must be <= date_end ({date_end})."
            )
        if not config.ga4_property_id.strip():
            raise AnalyticsValidationError("ga4_property_id must not be empty.")
        if config.page_limit < 1:
            raise AnalyticsValidationError("page_limit must be >= 1.")

        await self._ingestion_repository.upsert_property(
            AnalyticsPropertyConfig(
                property_code=config.property_code,
                display_name=config.display_name,
                time_zone=config.time_zone,
                currency_code=config.currency_code,
                eligible_source_codes=config.eligible_source_codes,
                item_id_strategy=config.item_id_strategy,
                source_kind="ga4_data_api",
                config_version=1,
                ga4_property_id=config.ga4_property_id.strip(),
                lifecycle_status=config.lifecycle_status,
                is_preferred=config.is_preferred,
            )
        )

        fixture_name = f"ga4_data_api:properties/{config.ga4_property_id.strip()}"

        async def _record_failure(reason: str, total_records: int = 0) -> None:
            await self._ingestion_repository.record_failed_import(
                property_code=config.property_code,
                report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                fixture_name=fixture_name,
                currency_code=config.currency_code,
                date_start=date_start,
                date_end=date_end,
                total_records=total_records,
                quality_metadata={"ga4_property_id": config.ga4_property_id},
                error_summary=reason,
            )

        if not skip_compatibility_check:
            try:
                compat = await self._client.check_compatibility(
                    ga4_property_id=config.ga4_property_id,
                    dimensions=GA4_ITEM_REPORT_DIMENSIONS,
                    metrics=GA4_ITEM_REPORT_METRICS,
                )
            except Ga4TransportError as exc:
                await _record_failure(str(exc))
                raise
            if not compat.compatible:
                msg = (
                    f"GA4 property '{config.ga4_property_id}' failed compatibility check: "
                    f"{compat.reason or 'incompatible dimensions/metrics'}"
                )
                await _record_failure(msg)
                raise AnalyticsValidationError(msg)

        all_rows: list[Ga4ReportRow] = []
        expected_row_count: int | None = None
        offset = 0
        is_sampled = False
        sampling_metadatas: list[dict[str, object]] = []
        data_loss_from_other_row = False
        empty_reason: str | None = None
        observed_currency: str | None = None
        observed_time_zone: str | None = None

        while True:
            try:
                page = await self._client.run_report_page(
                    ga4_property_id=config.ga4_property_id,
                    date_start=date_start,
                    date_end=date_end,
                    dimensions=GA4_ITEM_REPORT_DIMENSIONS,
                    metrics=GA4_ITEM_REPORT_METRICS,
                    limit=config.page_limit,
                    offset=offset,
                    currency_code=config.currency_code,
                )
            except Ga4TransportError as exc:
                await _record_failure(str(exc), total_records=len(all_rows))
                raise

            if expected_row_count is None:
                expected_row_count = page.row_count
            elif page.row_count != expected_row_count:
                msg = (
                    f"GA4 report rowCount changed mid-pagination from {expected_row_count} "
                    f"to {page.row_count}; refusing partial snapshot."
                )
                await _record_failure(msg, total_records=len(all_rows))
                raise AnalyticsValidationError(msg)

            if page.metadata_currency_code:
                if page.metadata_currency_code.upper() != config.currency_code.upper():
                    msg = (
                        f"GA4 metadata currencyCode '{page.metadata_currency_code}' does not "
                        f"match configured '{config.currency_code}'."
                    )
                    await _record_failure(msg, total_records=len(all_rows))
                    raise AnalyticsValidationError(msg)
                observed_currency = page.metadata_currency_code.upper()

            if page.metadata_time_zone:
                if page.metadata_time_zone != config.time_zone:
                    msg = (
                        f"GA4 metadata timeZone '{page.metadata_time_zone}' does not "
                        f"match configured '{config.time_zone}'."
                    )
                    await _record_failure(msg, total_records=len(all_rows))
                    raise AnalyticsValidationError(msg)
                observed_time_zone = page.metadata_time_zone

            if page.is_sampled:
                is_sampled = True
                sampling_metadatas.extend(page.sampling_metadatas)
            if page.data_loss_from_other_row:
                data_loss_from_other_row = True
            if page.empty_reason:
                empty_reason = page.empty_reason

            all_rows.extend(page.rows)

            if not page.rows:
                break
            offset += len(page.rows)
            if offset >= expected_row_count:
                break

        if len(all_rows) != expected_row_count:
            msg = (
                f"Incomplete GA4 report retrieval: fetched {len(all_rows)} of "
                f"{expected_row_count} expected rows; refusing partial snapshot replacement."
            )
            await _record_failure(msg, total_records=len(all_rows))
            raise AnalyticsValidationError(msg)

        payload: dict[str, object] = {
            "schema_version": 1,
            "property_code": config.property_code,
            "report_definition": ACTIVE_GA4_REPORT_DEFINITION,
            "currency_code": observed_currency or config.currency_code,
            "time_zone": observed_time_zone or config.time_zone,
            "date_start": date_start.isoformat(),
            "date_end": date_end.isoformat(),
            "pagination_complete": True,
            "row_count": expected_row_count,
            "response_quality": {
                "dataLossFromOtherRow": data_loss_from_other_row,
                "subjectToThresholding": bool(is_sampled),
                "samplingMetadatas": sampling_metadatas,
                "dataTruncationReasons": [empty_reason] if empty_reason else [],
            },
            "rows": [
                {
                    "date": row.report_date.isoformat(),
                    "itemId": row.item_id,
                    "itemVariant": row.item_variant,
                    "itemsViewed": row.items_viewed,
                    "itemsAddedToCart": row.items_added_to_cart,
                    "itemsPurchased": row.items_purchased,
                    "itemRevenue": str(row.item_revenue),
                }
                for row in all_rows
            ],
        }

        summary = await self._ingestion_service.import_report_payload(
            payload,
            fixture_name=fixture_name,
            fence=fence,
        )
        return Ga4SyncResult(
            property_code=config.property_code,
            ga4_property_id=config.ga4_property_id,
            date_start=date_start,
            date_end=date_end,
            report_definition=ACTIVE_GA4_REPORT_DEFINITION,
            rows_fetched=len(all_rows),
            total_row_count=expected_row_count,
            import_summary=summary,
        )
