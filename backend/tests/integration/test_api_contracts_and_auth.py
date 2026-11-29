"""HTTP integration tests for endpoint auth matrix, error contracts, and correlation IDs."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from product_intelligence.api.dependencies import get_unified_intelligence_service
from product_intelligence.domain.policies import AnalyticalTimeoutError
from product_intelligence.infrastructure.config import get_settings
from product_intelligence.infrastructure.db.models import (
    AdsAccountModel,
    AdsCampaignDailyFactModel,
    AdsImportRunModel,
    AdsProductDailyFactModel,
    AnalyticsImportRunModel,
    AnalyticsPropertyModel,
    CanonicalProductModel,
    Ga4ItemDailyFactModel,
    GscImportRunModel,
    GscPageDailyFactModel,
    GscPropertyModel,
    IngestionRunModel,
    LocalizationSyncRunModel,
    MatchCandidateModel,
    SourceCategoryModel,
    SourceProductCategoryModel,
    SourceProductIdentifierHistoryModel,
    SourceProductModel,
    SourceProductUrlAliasModel,
    SourceSystemModel,
)
from product_intelligence.infrastructure.db.session import DatabaseManager
from product_intelligence.main import create_app


async def _seed_auth_contract_fixture(db: DatabaseManager) -> dict[str, int]:
    now = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
    async with db.session_factory() as session, session.begin():
        for model in (
            AdsProductDailyFactModel,
            AdsCampaignDailyFactModel,
            AdsImportRunModel,
            AdsAccountModel,
            Ga4ItemDailyFactModel,
            AnalyticsImportRunModel,
            AnalyticsPropertyModel,
            GscPageDailyFactModel,
            GscImportRunModel,
            GscPropertyModel,
            MatchCandidateModel,
            LocalizationSyncRunModel,
            SourceProductUrlAliasModel,
            SourceProductIdentifierHistoryModel,
            SourceProductCategoryModel,
            SourceCategoryModel,
            SourceProductModel,
            CanonicalProductModel,
            IngestionRunModel,
            SourceSystemModel,
        ):
            await session.execute(delete(model))

        zoca = SourceSystemModel(
            code="zoca_woocommerce", name="Zoca WooCommerce", source_type="woocommerce_rest"
        )
        demo = SourceSystemModel(
            code="woocommerce_demo_eu", name="Demo Store EU", source_type="woocommerce"
        )
        session.add_all([zoca, demo])
        await session.flush()

        run_zoca = IngestionRunModel(
            source_system_id=zoca.id,
            fixture_name="zoca.json",
            status="succeeded",
            records_total=1,
            started_at=now,
            finished_at=now,
        )
        run_demo = IngestionRunModel(
            source_system_id=demo.id,
            fixture_name="demo.json",
            status="succeeded",
            records_total=1,
            started_at=now,
            finished_at=now,
        )
        session.add_all([run_zoca, run_demo])
        await session.flush()

        c1 = CanonicalProductModel(canonical_slug="canon-1", title="Zoca Server")
        c2 = CanonicalProductModel(canonical_slug="canon-2", title="Demo Server")
        session.add_all([c1, c2])
        await session.flush()

        sp_z = SourceProductModel(
            source_system_id=zoca.id,
            canonical_product_id=c1.id,
            last_imported_run_id=run_zoca.id,
            external_id="101",
            sku="SRV-001",
            title="Zoca Server",
            status="publish",
            product_type="simple",
            price_amount=Decimal("499.00"),
            currency="EUR",
            stock_status="instock",
            permalink="https://zoca.es/producto/srv-001/",
            language_code="es",
            is_active=True,
            content_hash="h-sp-z",
            raw_payload={},
            last_seen_at=now,
        )
        sp_d = SourceProductModel(
            source_system_id=demo.id,
            canonical_product_id=c2.id,
            last_imported_run_id=run_demo.id,
            external_id="202",
            sku="SRV-001",
            title="Demo Server",
            status="publish",
            product_type="simple",
            price_amount=Decimal("519.00"),
            currency="EUR",
            stock_status="instock",
            permalink="https://demo-eu.example.test/producto/srv-001/",
            language_code="es",
            is_active=True,
            content_hash="h-sp-d",
            raw_payload={},
            last_seen_at=now,
        )
        session.add_all([sp_z, sp_d])
        await session.flush()

        session.add(
            MatchCandidateModel(
                left_source_product_id=sp_z.id,
                right_source_product_id=sp_d.id,
                status="pending",
                rule_name="exact_sku",
                confidence_score=Decimal("0.920"),
                evidence={"sku": "SRV-001"},
                created_at=now,
                updated_at=now,
            )
        )
        return {"c_zoca": c1.id, "c_demo": c2.id}


@pytest.mark.asyncio
async def test_endpoint_authorization_matrix_error_contracts_and_correlation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = DatabaseManager(get_settings().database_url)
    try:
        ids = await _seed_auth_contract_fixture(db)
        tokens_payload = json.dumps(
            [
                {
                    "token": "zoca-scoped-secret",
                    "principal_id": "zoca-reader",
                    "role": "scoped_analyst",
                    "allowed_source_codes": ["zoca_woocommerce"],
                    "allowed_gsc_properties": ["zoca-gsc"],
                    "allowed_ga4_properties": ["zoca-ga4"],
                    "allowed_ads_accounts": ["zoca-ads"],
                    "allow_all_scopes": False,
                },
                {
                    "token": "admin-readonly-secret",
                    "principal_id": "admin-reader",
                    "role": "admin_readonly",
                    "allow_all_scopes": True,
                },
            ]
        )
        monkeypatch.setenv("AUTH_MODE", "token")
        monkeypatch.setenv("API_AUTH_TOKENS_JSON", tokens_payload)
        get_settings.cache_clear()

        app = create_app()
        async with app.router.lifespan_context(app):
            transport = ASGITransport(app=app, raise_app_exceptions=False)
            async with AsyncClient(transport=transport, base_url="http://testserver") as client:
                # 1. Public health probes succeed without Bearer token
                live = await client.get(
                    "/api/v1/health/live",
                    headers={"X-Request-ID": "trace-health-1"},
                )
                assert live.status_code == 200
                assert live.headers["X-Request-ID"] == "trace-health-1"

                ready = await client.get("/api/v1/health/ready")
                assert ready.status_code == 200
                assert "X-Request-ID" in ready.headers

                # 2. Protected routes reject unauthenticated calls with 401 + structured error
                protected_gets = [
                    "/api/v1/products",
                    "/api/v1/reconciliation/candidates",
                    "/api/v1/reconciliation/candidates/page",
                    "/api/v1/reconciliation/summary",
                    "/api/v1/ingestion/runs",
                    "/api/v1/ingestion/sources",
                    "/api/v1/gsc/properties",
                    "/api/v1/analytics/properties",
                    "/api/v1/ads/accounts",
                    "/api/v1/intelligence/context",
                ]
                for path in protected_gets:
                    r = await client.get(path)
                    assert r.status_code == 401, f"{path} did not reject anonymous access"
                    body = r.json()
                    assert body["code"] == "authentication_required"
                    assert body["request_id"] == r.headers["X-Request-ID"]
                    assert r.headers["WWW-Authenticate"] == "Bearer"

                # Invalid token + unsafe X-Request-ID rejected/replaced
                bad_tok = await client.get(
                    "/api/v1/reconciliation/summary",
                    headers={
                        "Authorization": "Bearer invalid-secret",
                        "X-Request-ID": "bad\nheader with spaces",
                    },
                )
                assert bad_tok.status_code == 401
                assert bad_tok.json()["code"] == "authentication_required"
                assert "bad" not in bad_tok.headers["X-Request-ID"]

                # 3. Scoped token enforces store boundary across ingestion & reconciliation
                zoca_headers = {
                    "Authorization": "Bearer zoca-scoped-secret",
                    "X-Principal-ID": "forged-admin",
                    "X-Allowed-Sources": "woocommerce_demo_eu",
                }
                src_resp = await client.get("/api/v1/ingestion/sources", headers=zoca_headers)
                assert src_resp.status_code == 200
                assert [s["code"] for s in src_resp.json()] == ["zoca_woocommerce"]

                runs_resp = await client.get("/api/v1/ingestion/runs", headers=zoca_headers)
                assert runs_resp.status_code == 200
                assert [r["source_code"] for r in runs_resp.json()] == ["zoca_woocommerce"]

                cand_page = await client.get(
                    "/api/v1/reconciliation/candidates/page",
                    headers=zoca_headers,
                )
                assert cand_page.status_code == 200
                assert cand_page.json()["total"] == 0

                sum_scoped = await client.get(
                    "/api/v1/reconciliation/summary",
                    headers=zoca_headers,
                )
                assert sum_scoped.status_code == 200
                assert sum_scoped.json()["total_source_products"] == 1
                assert sum_scoped.json()["pending_candidates"] == 0

                cross_pair = await client.get(
                    "/api/v1/reconciliation/candidates/page",
                    params={"source_pair": "zoca_woocommerce:woocommerce_demo_eu"},
                    headers=zoca_headers,
                )
                assert cross_pair.status_code == 403
                assert cross_pair.json()["code"] == "authorization_forbidden"

                cross_prod = await client.get(
                    "/api/v1/products",
                    params={"source_code": "woocommerce_demo_eu"},
                    headers=zoca_headers,
                )
                assert cross_prod.status_code == 403
                assert cross_prod.json()["code"] == "authorization_forbidden"

                # Admin sees both sources & pending candidate
                admin_headers = {"Authorization": "Bearer admin-readonly-secret"}
                admin_sum = await client.get(
                    "/api/v1/reconciliation/summary", headers=admin_headers
                )
                assert admin_sum.status_code == 200
                assert admin_sum.json()["total_source_products"] == 2
                assert admin_sum.json()["pending_candidates"] == 1

                # 4. Actionable 422 structured validation errors (query & nested JSON body)
                bad_limit = await client.get(
                    "/api/v1/products",
                    params={"page_size": 999},
                    headers=zoca_headers,
                )
                assert bad_limit.status_code == 422
                bad_limit_body = bad_limit.json()
                assert bad_limit_body["code"] == "validation_error"
                assert bad_limit_body["errors"][0]["loc"] == ["query", "page_size"]
                assert "page_size" in bad_limit_body["detail"]

                bad_cmp = await client.post(
                    "/api/v1/intelligence/comparisons/products",
                    json={
                        "source_code": "zoca_woocommerce",
                        "targets": [{"canonical_product_id": ids["c_zoca"]}],
                        "date_from": "2026-11-10",
                        "date_to": "2026-11-12",
                    },
                    headers=zoca_headers,
                )
                assert bad_cmp.status_code == 422
                assert bad_cmp.json()["code"] == "validation_error"
                assert "at least 2 items" in bad_cmp.json()["detail"]
                assert bad_cmp.json()["errors"][0]["loc"] == ["body", "targets"]

                bad_dates = await client.post(
                    "/api/v1/intelligence/comparisons/products",
                    json={
                        "source_code": "zoca_woocommerce",
                        "targets": [
                            {"canonical_product_id": ids["c_zoca"]},
                            {"canonical_product_id": ids["c_zoca"]},
                        ],
                        "date_from": "2026-11-12",
                        "date_to": "2026-11-10",
                    },
                    headers=zoca_headers,
                )
                assert bad_dates.status_code == 422
                assert bad_dates.json()["code"] == "validation_error"
                assert "date_from" in bad_dates.json()["detail"]

                # 5. Not found error code (404)
                missing_prod = await client.get(
                    "/api/v1/intelligence/products/99999999",
                    params={"source_code": "zoca_woocommerce"},
                    headers=zoca_headers,
                )
                assert missing_prod.status_code == 404
                assert missing_prod.json()["code"] == "not_found"

                # 6. Query timeout error code (504)
                class _TimeoutService:
                    async def get_context(self, *, source_code: str | None = None) -> object:
                        raise AnalyticalTimeoutError("Statement exceeded 10000ms.")

                app.dependency_overrides[get_unified_intelligence_service] = lambda: (
                    _TimeoutService()
                )
                timed_out = await client.get(
                    "/api/v1/intelligence/context",
                    headers=zoca_headers,
                )
                assert timed_out.status_code == 504
                assert timed_out.json()["code"] == "query_timeout"
                assert "10000ms" in timed_out.json()["detail"]

                # 7. Unexpected exception never leaks stack traces -> safe 500
                class _CrashService:
                    async def get_context(self, *, source_code: str | None = None) -> object:
                        raise RuntimeError(f"secret-password={os.environ.get('POSTGRES_PASSWORD')}")

                app.dependency_overrides[get_unified_intelligence_service] = lambda: _CrashService()
                crashed = await client.get(
                    "/api/v1/intelligence/context",
                    headers=zoca_headers,
                )
                assert crashed.status_code == 500
                crashed_body = crashed.json()
                assert crashed_body["code"] == "internal_error"
                assert "secret-password" not in crashed.text
                assert "Traceback" not in crashed.text
                app.dependency_overrides.clear()

                # 8. No HTTP mutation endpoints exist
                for mut_method in ("post", "put", "patch", "delete"):
                    r_prod = await getattr(client, mut_method)(
                        "/api/v1/products",
                        headers=admin_headers,
                    )
                    assert r_prod.status_code in {404, 405}
                    r_rec = await getattr(client, mut_method)(
                        "/api/v1/reconciliation/candidates",
                        headers=admin_headers,
                    )
                    assert r_rec.status_code in {404, 405}
    finally:
        get_settings.cache_clear()
        await db.dispose()


def test_production_app_hides_openapi_and_docs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("POSTGRES_PASSWORD", "non-placeholder-strong-secret")
    monkeypatch.setenv("AUTH_MODE", "token")
    monkeypatch.setenv(
        "API_AUTH_TOKENS_JSON",
        json.dumps([{"token": "prod-token", "principal_id": "prod-op", "allow_all_scopes": True}]),
    )
    get_settings.cache_clear()
    try:
        prod_app = create_app()
        assert prod_app.openapi_url is None
        assert prod_app.docs_url is None
    finally:
        get_settings.cache_clear()
