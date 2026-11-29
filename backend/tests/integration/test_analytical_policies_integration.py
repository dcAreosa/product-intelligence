"""Integration tests for analytical window bounds and PostgreSQL statement timeouts."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, text

from product_intelligence.api.dependencies import get_intelligence_query_repository
from product_intelligence.domain.policies import AnalyticalTimeoutError
from product_intelligence.infrastructure.config import get_settings
from product_intelligence.infrastructure.db.models import SourceSystemModel
from product_intelligence.infrastructure.db.session import (
    DatabaseManager,
    open_readonly_session,
)
from product_intelligence.main import create_app


@pytest.mark.asyncio
async def test_http_endpoints_enforce_inclusive_window_limits(client: AsyncClient) -> None:
    db = DatabaseManager(get_settings().database_url)
    try:
        async with db.session_factory() as session, session.begin():
            await session.execute(
                delete(SourceSystemModel).where(SourceSystemModel.code == "policy_test_store")
            )
            session.add(
                SourceSystemModel(
                    code="policy_test_store",
                    name="Policy Test Store",
                    source_type="woocommerce_rest",
                )
            )
    finally:
        await db.dispose()

    # Explorer: 366 inclusive days (2025-01-01..2026-01-01) is allowed
    ok_exp = await client.get(
        "/api/v1/intelligence/products",
        params={
            "source_code": "policy_test_store",
            "date_from": "2025-01-01",
            "date_to": "2026-01-01",
        },
    )
    assert ok_exp.status_code == 200

    # Explorer: 367 inclusive days (2025-01-01..2026-01-02) is rejected with 422
    bad_exp = await client.get(
        "/api/v1/intelligence/products",
        params={
            "source_code": "policy_test_store",
            "date_from": "2025-01-01",
            "date_to": "2026-01-02",
        },
    )
    assert bad_exp.status_code == 422
    assert "367 inclusive days" in bad_exp.json()["detail"]

    # Explorer: inverted date range is rejected with 422
    inv_exp = await client.get(
        "/api/v1/intelligence/products",
        params={
            "source_code": "policy_test_store",
            "date_from": "2026-02-10",
            "date_to": "2026-02-01",
        },
    )
    assert inv_exp.status_code == 422
    assert "must be <=" in inv_exp.json()["detail"]

    # Source overviews: 367 days rejected with 422
    for url, param_name, param_val in (
        ("/api/v1/analytics/summary", "property_code", "nonexistent"),
        ("/api/v1/gsc/summary", "property_code", "nonexistent"),
        ("/api/v1/ads/summary", "account_code", "nonexistent"),
    ):
        resp = await client.get(
            url,
            params={
                param_name: param_val,
                "date_from": "2025-01-01",
                "date_to": "2026-01-02",
            },
        )
        assert resp.status_code == 422
        assert "367 inclusive days" in resp.json()["detail"]

    # Performance, comparisons, and cohort: 180 inclusive days passes window validation
    ok_perf = await client.get(
        "/api/v1/intelligence/products/999999/performance",
        params={
            "source_code": "policy_test_store",
            "date_from": "2026-01-01",
            "date_to": "2026-06-29",
        },
    )
    assert ok_perf.status_code == 404  # Passed window validation, product missing

    # 181 inclusive days rejected across performance, comparisons, and cohort
    bad_perf = await client.get(
        "/api/v1/intelligence/products/999999/performance",
        params={
            "source_code": "policy_test_store",
            "date_from": "2026-01-01",
            "date_to": "2026-06-30",
        },
    )
    assert bad_perf.status_code == 422
    assert "181 inclusive days" in bad_perf.json()["detail"]

    bad_cmp_prod = await client.post(
        "/api/v1/intelligence/comparisons/products",
        json={
            "source_code": "policy_test_store",
            "targets": [
                {"canonical_product_id": 1},
                {"canonical_product_id": 2},
            ],
            "date_from": "2026-01-01",
            "date_to": "2026-06-30",
        },
    )
    assert bad_cmp_prod.status_code == 422
    assert "181 inclusive days" in bad_cmp_prod.json()["detail"]

    bad_cmp_per = await client.post(
        "/api/v1/intelligence/comparisons/periods",
        json={
            "source_code": "policy_test_store",
            "targets": [{"canonical_product_id": 1}],
            "date_from": "2026-01-01",
            "date_to": "2026-06-30",
        },
    )
    assert bad_cmp_per.status_code == 422
    assert "181 inclusive days" in bad_cmp_per.json()["detail"]

    bad_cohort = await client.post(
        "/api/v1/intelligence/comparisons/cohort",
        json={
            "source_code": "policy_test_store",
            "target": {"canonical_product_id": 1},
            "cohort_type": "same_category",
            "date_from": "2026-01-01",
            "date_to": "2026-06-30",
        },
    )
    assert bad_cohort.status_code == 422
    assert "181 inclusive days" in bad_cohort.json()["detail"]


@pytest.mark.asyncio
async def test_readonly_session_statement_timeout_does_not_affect_writes() -> None:
    db = DatabaseManager(get_settings().database_url)
    try:
        with pytest.raises(AnalyticalTimeoutError) as exc_info:
            async with open_readonly_session(db.session_factory, statement_timeout_ms=25) as s:
                await s.execute(text("SELECT pg_sleep(0.25)"))
        msg = str(exc_info.value)
        assert "postgresql" not in msg.lower()
        assert "password" not in msg.lower()

        # Verify pooled connection write transaction is completely unaffected afterward
        async with db.session_factory() as s, s.begin():
            await s.execute(text("SELECT pg_sleep(0.06)"))
            now_val = (await s.execute(text("SELECT :ts"), {"ts": datetime.now(UTC)})).scalar_one()
            assert now_val is not None
    finally:
        await db.dispose()


@pytest.mark.asyncio
async def test_analytical_timeout_maps_to_http_504() -> None:
    app = create_app()
    failing_repo = AsyncMock()
    failing_repo.list_products.side_effect = AnalyticalTimeoutError(
        "Analytical query exceeded the configured database statement timeout."
    )
    app.dependency_overrides[get_intelligence_query_repository] = lambda: failing_repo

    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as async_client:
            resp = await async_client.get(
                "/api/v1/intelligence/products",
                params={
                    "source_code": "zoca_woocommerce",
                    "date_from": "2026-11-01",
                    "date_to": "2026-11-10",
                },
            )
            assert resp.status_code == 504
            assert "statement timeout" in resp.json()["detail"].lower()
