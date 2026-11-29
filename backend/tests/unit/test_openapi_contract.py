"""Unit tests verifying deterministic OpenAPI export and drift protection."""

from __future__ import annotations

import json
from pathlib import Path

from product_intelligence.openapi_export import (
    DEFAULT_OPENAPI_OUTPUT,
    build_openapi_document,
    render_openapi_json,
)


def test_exported_openapi_spec_is_up_to_date_and_complete() -> None:
    spec_path = Path(DEFAULT_OPENAPI_OUTPUT)
    assert spec_path.exists(), "Committed OpenAPI spec docs/api/openapi.v1.json is missing."

    committed_text = spec_path.read_text(encoding="utf-8")
    current_text = render_openapi_json()
    assert committed_text == current_text, (
        "Committed OpenAPI specification drifted from FastAPI app. "
        "Re-run: cd backend && uv run python -m product_intelligence.openapi_export"
    )

    doc = json.loads(committed_text)
    paths = doc["paths"]
    for required_route in (
        "/api/v1/health/live",
        "/api/v1/health/ready",
        "/api/v1/products",
        "/api/v1/ingestion/runs",
        "/api/v1/ingestion/sources",
        "/api/v1/reconciliation/candidates",
        "/api/v1/reconciliation/candidates/page",
        "/api/v1/reconciliation/summary",
        "/api/v1/gsc/properties",
        "/api/v1/gsc/summary",
        "/api/v1/analytics/properties",
        "/api/v1/analytics/summary",
        "/api/v1/ads/accounts",
        "/api/v1/ads/summary",
        "/api/v1/ads/campaigns",
        "/api/v1/ads/products",
        "/api/v1/intelligence/context",
        "/api/v1/intelligence/products",
        "/api/v1/intelligence/products/{canonical_product_id}",
        "/api/v1/intelligence/products/{canonical_product_id}/performance",
        "/api/v1/intelligence/comparisons/products",
        "/api/v1/intelligence/comparisons/periods",
        "/api/v1/intelligence/comparisons/cohort",
        "/api/v1/intelligence/analyst/query",
    ):
        assert required_route in paths, f"Missing expected route {required_route} in OpenAPI."

    schemas = doc["components"]["schemas"]
    assert "ApiErrorResponse" in schemas
    assert "ApiValidationErrorItem" in schemas
    assert "AnalyticalQualityResponse" in schemas
    assert "MetricRegistryEntryResponse" in schemas
    assert "AiAnalystQueryRequest" in schemas
    assert "AiAnalystQueryResponse" in schemas


def test_openapi_builder_succeeds_without_running_server() -> None:
    doc = build_openapi_document()
    assert doc["openapi"].startswith("3.")  # type: ignore[union-attr]
