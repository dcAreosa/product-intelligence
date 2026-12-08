"""Unit tests for the read-only GA4 Data API v1beta connector and sync service."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any

import httpx
import pytest

from product_intelligence.application.analytics_ingestion import AnalyticsIngestionService
from product_intelligence.application.ga4_sync import Ga4ReportSyncService
from product_intelligence.domain.analytics import (
    AnalyticsImportRunView,
    AnalyticsIngestionRepository,
    AnalyticsPropertyConfig,
    AnalyticsValidationError,
    Ga4ImportSummary,
    NormalizedGa4FactInput,
)
from product_intelligence.domain.ga4_connector import (
    Ga4AccessTokenProvider,
    Ga4CompatibilityResult,
    Ga4ConnectorConfig,
    Ga4DataApiClient,
    Ga4ReportPage,
    Ga4ReportRow,
    Ga4TransportError,
)
from product_intelligence.infrastructure.ga4.client import HttpxGa4DataApiClient


class _StaticTokenProvider(Ga4AccessTokenProvider):
    def get_access_token(self) -> str:
        return "ya29.test-readonly-token"


class _FakeAnalyticsIngestionRepo(AnalyticsIngestionRepository):
    def __init__(self) -> None:
        self.properties: dict[str, AnalyticsPropertyConfig] = {}
        self.failed_runs: list[dict[str, object]] = []
        self.imported_snapshots: list[list[NormalizedGa4FactInput]] = []

    async def upsert_property(self, config: AnalyticsPropertyConfig) -> AnalyticsPropertyConfig:
        self.properties[config.property_code] = config
        return config

    async def get_property(self, property_code: str) -> AnalyticsPropertyConfig | None:
        return self.properties.get(property_code)

    async def import_report_snapshot(
        self,
        *,
        property_code: str,
        report_definition: str,
        fixture_name: str,
        currency_code: str,
        date_start: date,
        date_end: date,
        quality_metadata: dict[str, object],
        facts: Sequence[NormalizedGa4FactInput],
        fence: object | None = None,
    ) -> Ga4ImportSummary:
        self.imported_snapshots.append(list(facts))
        return Ga4ImportSummary(
            run_id=len(self.imported_snapshots),
            property_code=property_code,
            status="succeeded",
            records_total=len(facts),
            records_created=len(facts),
            records_updated=0,
            records_unchanged=0,
            records_removed=0,
        )

    async def record_failed_import(
        self,
        *,
        property_code: str,
        report_definition: str,
        fixture_name: str,
        currency_code: str,
        date_start: date,
        date_end: date,
        total_records: int,
        quality_metadata: dict[str, object],
        error_summary: str,
    ) -> int:
        self.failed_runs.append(
            {
                "property_code": property_code,
                "fixture_name": fixture_name,
                "error_summary": error_summary,
                "total_records": total_records,
            }
        )
        return len(self.failed_runs)

    async def list_import_runs(
        self,
        *,
        property_code: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[Sequence[AnalyticsImportRunView], int]:
        return [], 0


class _FakeGa4Client(Ga4DataApiClient):
    def __init__(
        self,
        *,
        compat: Ga4CompatibilityResult,
        pages: list[Ga4ReportPage],
    ) -> None:
        self._compat = compat
        self._pages = pages
        self.requested_offsets: list[int] = []

    async def check_compatibility(
        self,
        *,
        ga4_property_id: str,
        dimensions: Sequence[str],
        metrics: Sequence[str],
    ) -> Ga4CompatibilityResult:
        return self._compat

    async def run_report_page(
        self,
        *,
        ga4_property_id: str,
        date_start: date,
        date_end: date,
        dimensions: Sequence[str],
        metrics: Sequence[str],
        limit: int,
        offset: int,
        currency_code: str | None = None,
    ) -> Ga4ReportPage:
        self.requested_offsets.append(offset)
        return self._pages.pop(0)


def _sample_config() -> Ga4ConnectorConfig:
    return Ga4ConnectorConfig(
        property_code="zoca-es",
        ga4_property_id="123456789",
        display_name="Zoca GA4 (ES)",
        time_zone="Europe/Madrid",
        currency_code="EUR",
        eligible_source_codes=("zoca-woo-es",),
        item_id_strategy="sku_then_external_id",
        credentials_path="/secret/path/sa.json",
        credentials_json='{"private_key": "super-secret"}',
        page_limit=2,
    )


def test_ga4_connector_config_redacts_credentials() -> None:
    cfg = _sample_config()
    rendered = repr(cfg)
    assert "/secret/path/sa.json" not in rendered
    assert "super-secret" not in rendered
    assert "[REDACTED]" in rendered

    summary = cfg.redacted_summary()
    assert summary["has_credentials_path"] is True
    assert summary["has_credentials_json"] is True
    assert "credentials_path" not in summary
    assert "credentials_json" not in summary


@pytest.mark.asyncio
async def test_httpx_ga4_client_compatibility_and_pagination_and_retries() -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    sleeps: list[float] = []
    attempt_counter = 0

    async def _fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempt_counter
        assert request.headers.get("Authorization") == "Bearer ya29.test-readonly-token"
        body = json.loads(request.content.decode("utf-8"))
        calls.append((request.url.path, body))

        if request.url.path.endswith(":checkCompatibility"):
            return httpx.Response(
                200,
                json={
                    "dimensionCompatibilities": [
                        {"compatibility": "COMPATIBLE", "dimensionMetadata": {"apiName": "date"}},
                        {"compatibility": "COMPATIBLE", "dimensionMetadata": {"apiName": "itemId"}},
                        {
                            "compatibility": "COMPATIBLE",
                            "dimensionMetadata": {"apiName": "itemVariant"},
                        },
                    ],
                    "metricCompatibilities": [
                        {
                            "compatibility": "COMPATIBLE",
                            "metricMetadata": {"apiName": "itemsViewed"},
                        },
                    ],
                },
            )

        attempt_counter += 1
        if attempt_counter == 1:
            return httpx.Response(429, headers={"Retry-After": "0.5"}, json={"error": "quota"})

        offset = int(body["offset"])
        if offset == 0:
            return httpx.Response(
                200,
                json={
                    "dimensionHeaders": [
                        {"name": "date"},
                        {"name": "itemId"},
                        {"name": "itemVariant"},
                    ],
                    "metricHeaders": [
                        {"name": "itemsViewed"},
                        {"name": "itemsAddedToCart"},
                        {"name": "itemsPurchased"},
                        {"name": "itemRevenue"},
                    ],
                    "rows": [
                        {
                            "dimensionValues": [
                                {"value": "20261001"},
                                {"value": "01001"},
                                {"value": ""},
                            ],
                            "metricValues": [
                                {"value": "120"},
                                {"value": "10"},
                                {"value": "2"},
                                {"value": "45.50"},
                            ],
                        }
                    ],
                    "rowCount": 1,
                    "metadata": {"currencyCode": "EUR", "timeZone": "Europe/Madrid"},
                },
            )
        return httpx.Response(404, json={"error": {"message": "unexpected offset"}})

    client = HttpxGa4DataApiClient(
        token_provider=_StaticTokenProvider(),
        transport=httpx.MockTransport(_handler),
        max_retries=2,
        sleep_fn=_fake_sleep,
    )
    compat = await client.check_compatibility(
        ga4_property_id="123456789",
        dimensions=("date", "itemId", "itemVariant"),
        metrics=("itemsViewed",),
    )
    assert compat.compatible is True

    page = await client.run_report_page(
        ga4_property_id="123456789",
        date_start=date(2026, 10, 1),
        date_end=date(2026, 10, 7),
        dimensions=("date", "itemId", "itemVariant"),
        metrics=("itemsViewed", "itemsAddedToCart", "itemsPurchased", "itemRevenue"),
        limit=100,
        offset=0,
        currency_code="EUR",
    )
    assert sleeps == [0.5]
    assert page.row_count == 1
    assert len(page.rows) == 1
    assert page.rows[0].report_date == date(2026, 10, 1)
    assert page.rows[0].item_id == "01001"
    assert page.rows[0].item_variant is None
    assert page.rows[0].item_revenue == Decimal("45.50")


@pytest.mark.asyncio
async def test_httpx_ga4_client_does_not_leak_token_on_403() -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            json={
                "error": {"message": "User does not have sufficient permissions for this property."}
            },
        )

    client = HttpxGa4DataApiClient(
        token_provider=_StaticTokenProvider(),
        transport=httpx.MockTransport(_handler),
        max_retries=1,
    )
    with pytest.raises(Ga4TransportError) as exc_info:
        await client.check_compatibility(
            ga4_property_id="123456789",
            dimensions=("date",),
            metrics=("itemsViewed",),
        )
    msg = str(exc_info.value)
    assert "403" in msg
    assert "ya29.test-readonly-token" not in msg


@pytest.mark.asyncio
async def test_ga4_sync_service_paginates_and_blocks_incomplete_snapshot() -> None:
    repo = _FakeAnalyticsIngestionRepo()
    ingestion_service = AnalyticsIngestionService(repo)
    client = _FakeGa4Client(
        compat=Ga4CompatibilityResult(
            compatible=True,
            incompatible_dimensions=(),
            incompatible_metrics=(),
        ),
        pages=[
            Ga4ReportPage(
                rows=(
                    Ga4ReportRow(date(2026, 10, 1), "SKU-1", None, 10, 2, 1, Decimal("19.95")),
                    Ga4ReportRow(date(2026, 10, 1), "SKU-2", None, 20, 3, 0, Decimal("0.00")),
                ),
                row_count=3,
                is_sampled=False,
                sampling_metadatas=(),
                data_loss_from_other_row=False,
                empty_reason=None,
                metadata_currency_code="EUR",
                metadata_time_zone="Europe/Madrid",
            ),
            Ga4ReportPage(
                rows=(Ga4ReportRow(date(2026, 10, 2), "4411", None, 5, 1, 1, Decimal("9.50")),),
                row_count=3,
                is_sampled=False,
                sampling_metadatas=(),
                data_loss_from_other_row=False,
                empty_reason=None,
                metadata_currency_code="EUR",
                metadata_time_zone="Europe/Madrid",
            ),
        ],
    )
    sync = Ga4ReportSyncService(
        client=client,
        ingestion_service=ingestion_service,
        ingestion_repository=repo,
    )
    cfg = _sample_config()
    result = await sync.sync_report(cfg, date_start=date(2026, 10, 1), date_end=date(2026, 10, 2))
    assert client.requested_offsets == [0, 2]
    assert result.rows_fetched == 3
    assert result.total_row_count == 3
    assert repo.properties["zoca-es"].source_kind == "ga4_data_api"
    assert len(repo.imported_snapshots) == 1

    # Incomplete pagination (row_count=3, only 2 returned) must NOT replace snapshot
    incomplete_client = _FakeGa4Client(
        compat=Ga4CompatibilityResult(
            compatible=True,
            incompatible_dimensions=(),
            incompatible_metrics=(),
        ),
        pages=[
            Ga4ReportPage(
                rows=(
                    Ga4ReportRow(date(2026, 10, 1), "SKU-1", None, 10, 2, 1, Decimal("19.95")),
                    Ga4ReportRow(date(2026, 10, 1), "SKU-2", None, 20, 3, 0, Decimal("0.00")),
                ),
                row_count=3,
                is_sampled=False,
                sampling_metadatas=(),
                data_loss_from_other_row=False,
                empty_reason=None,
                metadata_currency_code="EUR",
                metadata_time_zone="Europe/Madrid",
            ),
            Ga4ReportPage(
                rows=(),
                row_count=3,
                is_sampled=False,
                sampling_metadatas=(),
                data_loss_from_other_row=False,
                empty_reason=None,
                metadata_currency_code="EUR",
                metadata_time_zone="Europe/Madrid",
            ),
        ],
    )
    sync_incomplete = Ga4ReportSyncService(
        client=incomplete_client,
        ingestion_service=ingestion_service,
        ingestion_repository=repo,
    )
    with pytest.raises(AnalyticsValidationError, match="Incomplete GA4 report retrieval"):
        await sync_incomplete.sync_report(
            cfg, date_start=date(2026, 10, 1), date_end=date(2026, 10, 2)
        )
    assert len(repo.imported_snapshots) == 1  # untouched
    assert len(repo.failed_runs) == 1


@pytest.mark.asyncio
async def test_check_compatibility_ignores_unrequested_schema_fields() -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "dimensionCompatibilities": [
                    {"dimensionMetadata": {"apiName": "date"}, "compatibility": "COMPATIBLE"},
                    {"dimensionMetadata": {"apiName": "itemId"}, "compatibility": "COMPATIBLE"},
                    {
                        "dimensionMetadata": {"apiName": "campaignId"},
                        "compatibility": "INCOMPATIBLE",
                    },
                ],
                "metricCompatibilities": [
                    {"metricMetadata": {"apiName": "itemsViewed"}, "compatibility": "COMPATIBLE"},
                    {"metricMetadata": {"apiName": "addToCarts"}, "compatibility": "INCOMPATIBLE"},
                ],
            },
        )

    client = HttpxGa4DataApiClient(
        token_provider=_StaticTokenProvider(),
        transport=httpx.MockTransport(_handler),
    )
    res = await client.check_compatibility(
        ga4_property_id="100000020",
        dimensions=("date", "itemId"),
        metrics=("itemsViewed",),
    )
    assert res.compatible is True
    assert res.incompatible_dimensions == ()
    assert res.incompatible_metrics == ()
