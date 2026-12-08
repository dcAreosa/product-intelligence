"""PostgreSQL integration tests for Phase 3C.1 sync API, security, dependencies, and heartbeats."""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from decimal import Decimal

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from product_intelligence.api.v1.sync import sync_trigger_rate_limiter
from product_intelligence.application.sync_worker import (
    SyncDatasetExecutor,
    SyncExecutionOutcome,
    SyncWorkerConfig,
    SyncWorkerService,
)
from product_intelligence.domain.sync import (
    ExecutionLockKey,
    SyncDatasetState,
    SyncExecutionFence,
    SyncJobRecord,
    classify_worker_runtime,
)
from product_intelligence.infrastructure.config import Settings, get_settings
from product_intelligence.infrastructure.db.models import (
    AdsAccountModel,
    AnalyticsPropertyModel,
    GscPropertyModel,
    SourceSystemModel,
)
from product_intelligence.infrastructure.db.session import DatabaseManager
from product_intelligence.infrastructure.db.sync_locks import PostgresExecutionLockManager
from product_intelligence.infrastructure.db.sync_repository import SqlAlchemySyncStateRepository
from product_intelligence.main import create_app

_TEST_DB = os.environ.get("TEST_POSTGRES_DB", "")
if not _TEST_DB or "test" not in _TEST_DB.lower():
    pytest.skip(
        "TEST_POSTGRES_DB containing 'test' is required for PostgreSQL integration tests.",
        allow_module_level=True,
    )

_OPERATOR_TOKEN = "tok-phase3c1-operator"
_ANALYST_TOKEN = "tok-phase3c1-analyst"
_STORE_B_OPERATOR_TOKEN = "tok-phase3c1-store-b-op"
_ALLOWED_ORIGIN = "http://127.0.0.1:5183"
_ALLOWED_HOST = "127.0.0.1:5183"


def _operator_headers(token: str = _OPERATOR_TOKEN) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Host": _ALLOWED_HOST,
        "Origin": _ALLOWED_ORIGIN,
        "X-PIP-Sync-Request": "1",
        "Content-Type": "application/json",
    }


def _build_test_settings(*, rate_limit_max: int = 20) -> Settings:
    tokens = json.dumps(
        [
            {
                "token": _OPERATOR_TOKEN,
                "principal_id": "ops-store-a",
                "role": "scoped_analyst",
                "allowed_source_codes": ["store_a"],
                "allowed_gsc_properties": ["gsc-a"],
                "allowed_ga4_properties": ["ga4-a"],
                "allowed_ads_accounts": ["ads-a"],
                "can_trigger_sync": True,
            },
            {
                "token": _ANALYST_TOKEN,
                "principal_id": "analyst-store-a",
                "role": "scoped_analyst",
                "allowed_source_codes": ["store_a"],
                "allowed_gsc_properties": ["gsc-a"],
                "allowed_ga4_properties": ["ga4-a"],
                "allowed_ads_accounts": ["ads-a"],
                "can_trigger_sync": False,
            },
            {
                "token": _STORE_B_OPERATOR_TOKEN,
                "principal_id": "ops-store-b",
                "role": "scoped_analyst",
                "allowed_source_codes": ["store_b"],
                "allowed_gsc_properties": [],
                "allowed_ga4_properties": [],
                "allowed_ads_accounts": [],
                "can_trigger_sync": True,
            },
        ]
    )
    base = get_settings()
    return Settings(
        app_env="test",
        auth_mode="token",
        api_auth_tokens_json=tokens,
        postgres_host=base.postgres_host,
        postgres_port=base.postgres_port,
        postgres_user=base.postgres_user,
        postgres_password=base.postgres_password,
        postgres_db=_TEST_DB,
        sync_trigger_allowed_origins=_ALLOWED_ORIGIN,
        sync_trigger_allowed_hosts=_ALLOWED_HOST,
        sync_trigger_rate_limit_max_requests=rate_limit_max,
        sync_trigger_rate_limit_window_seconds=60,
    )


@pytest_asyncio.fixture
async def db_manager() -> AsyncGenerator[DatabaseManager]:
    settings = _build_test_settings()
    manager = DatabaseManager(settings.database_url)
    async with manager.session_factory() as session, session.begin():
        await session.execute(
            text(
                "TRUNCATE TABLE sync_worker_runtime, sync_jobs, sync_dataset_states, "
                "ads_accounts, analytics_properties, gsc_properties, source_systems "
                "RESTART IDENTITY CASCADE"
            )
        )
    try:
        yield manager
    finally:
        await manager.dispose()


@pytest_asyncio.fixture
async def seeded_stores(db_manager: DatabaseManager) -> SqlAlchemySyncStateRepository:
    async with db_manager.session_factory() as session, session.begin():
        s_a = SourceSystemModel(
            code="store_a",
            name="Store A",
            source_type="woocommerce_rest",
            canonical_hosts=["store-a.example"],
            local_hosts=[],
            price_tax_basis="tax_exclusive",
        )
        s_b = SourceSystemModel(
            code="store_b",
            name="Store B",
            source_type="woocommerce_rest",
            canonical_hosts=["store-b.example"],
            local_hosts=[],
            price_tax_basis="tax_exclusive",
        )
        session.add_all([s_a, s_b])
        await session.flush()

        session.add(
            GscPropertyModel(
                property_code="gsc-a",
                display_name="GSC A",
                site_url="https://store-a.example/",
                canonical_hosts=["store-a.example"],
                eligible_source_codes=["store_a"],
            )
        )
        session.add(
            AnalyticsPropertyModel(
                property_code="ga4-a",
                ga4_property_id="100001",
                display_name="GA4 A",
                currency_code="EUR",
                time_zone="Europe/Madrid",
                eligible_source_codes=["store_a"],
                item_id_strategy="sku_then_external_id",
                is_preferred=True,
            )
        )
        session.add(
            AdsAccountModel(
                account_code="ads-a",
                customer_id="200001",
                display_name="Ads A",
                currency_code="EUR",
                time_zone="Europe/Madrid",
                eligible_source_codes=["store_a"],
                is_preferred=True,
            )
        )

    repo = SqlAlchemySyncStateRepository(db_manager.session_factory)
    await repo.bootstrap_dataset_states()
    return repo


class _SlowMockExecutor(SyncDatasetExecutor):
    def __init__(self, delay_seconds: float = 0.25) -> None:
        self._delay = delay_seconds

    async def resolve_lock_keys(self, job: SyncJobRecord) -> tuple[ExecutionLockKey, ...]:
        return ()

    async def execute(
        self,
        job: SyncJobRecord,
        *,
        fence: SyncExecutionFence,
        state: SyncDatasetState | None,
    ) -> SyncExecutionOutcome:
        await asyncio.sleep(self._delay)
        return SyncExecutionOutcome(
            result_summary={"fetched": 3, "imported": 3, "created": 1, "updated": 2},
            watermark_at=datetime.now(UTC),
            is_complete_reconciliation=(job.mode == "complete"),
            is_incremental_success=(job.mode == "incremental"),
        )


@pytest.mark.asyncio
async def test_worker_runtime_heartbeat_lifecycle_and_long_job(
    db_manager: DatabaseManager,
    seeded_stores: SqlAlchemySyncStateRepository,
) -> None:
    repo = seeded_stores
    enq = await repo.enqueue_job(
        dataset_kind="gsc",
        target_code="gsc-a",
        source_code="store_a",
        mode="rolling",
        params={"date_start": "2026-11-26", "date_end": "2026-11-30"},
        trigger_kind="cli",
    )

    lock_mgr = PostgresExecutionLockManager(_build_test_settings().database_url)
    worker = SyncWorkerService(
        sync_repository=repo,
        lock_manager=lock_mgr,
        executor=_SlowMockExecutor(delay_seconds=0.35),
        config=SyncWorkerConfig(
            worker_id="worker-hb-test:1",
            lease_seconds=30,
            heartbeat_seconds=10,
            runtime_heartbeat_seconds=0.1,
            recovery_sweep_seconds=60,
            poll_interval_seconds=0.05,
            app_revision="rev-test-3c1",
        ),
    )

    task = asyncio.create_task(worker.run_forever(run_scheduler=False))
    try:
        # Wait until executing state is observed and heartbeat updates mid-job
        saw_executing = False
        first_hb: datetime | None = None
        hb_advanced_during_job = False
        for _ in range(30):
            await asyncio.sleep(0.04)
            records = await repo.list_worker_runtimes()
            if records and records[0].status == "executing":
                saw_executing = True
                assert records[0].current_job_id == enq.job.id
                assert records[0].app_revision == "rev-test-3c1"
                if first_hb is None:
                    first_hb = records[0].last_heartbeat_at
                elif records[0].last_heartbeat_at > first_hb:
                    hb_advanced_during_job = True
                    break
        assert saw_executing is True
        assert hb_advanced_during_job is True

        # Wait until worker returns to idle after completing job
        for _ in range(30):
            await asyncio.sleep(0.05)
            records = await repo.list_worker_runtimes()
            if records and records[0].status == "idle":
                break
        records = await repo.list_worker_runtimes()
        assert len(records) == 1  # Upserted in place, never accumulates history
        obs_idle = classify_worker_runtime(records, now_utc=datetime.now(UTC), stale_seconds=90)
        assert obs_idle.status == "available_idle"
    finally:
        worker.request_shutdown()
        await asyncio.wait_for(task, timeout=5.0)

    # Graceful shutdown recorded cleanly
    after_stop = await repo.list_worker_runtimes()
    assert len(after_stop) == 1
    assert after_stop[0].status == "stopped"
    assert after_stop[0].stopped_at is not None
    obs_stop = classify_worker_runtime(after_stop, now_utc=datetime.now(UTC), stale_seconds=90)
    assert obs_stop.status == "gracefully_stopped"


@pytest.mark.asyncio
async def test_sync_api_auth_browser_guards_and_rate_limit(
    db_manager: DatabaseManager,
    seeded_stores: SqlAlchemySyncStateRepository,
) -> None:
    sync_trigger_rate_limiter.reset()
    test_settings = _build_test_settings(rate_limit_max=2)
    app = create_app()
    app.state.db_manager = db_manager
    app.dependency_overrides[get_settings] = lambda: test_settings

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://127.0.0.1:5183"
    ) as ac:
        # 1. Unauthenticated rejected (401)
        r = await ac.get("/api/v1/sync/status")
        assert r.status_code == 401

        # 2. Read-only analyst can read status (can_trigger_sync=False) but cannot trigger (403)
        r_ro = await ac.get(
            "/api/v1/sync/status",
            headers={"Authorization": f"Bearer {_ANALYST_TOKEN}"},
        )
        assert r_ro.status_code == 200
        body = r_ro.json()
        assert body["can_trigger_sync"] is False
        assert body["configured_dataset_count"] == 6  # store_a only (store_b hidden!)
        assert [s["source_code"] for s in body["stores"]] == ["store_a"]

        r_ro_trig = await ac.post(
            "/api/v1/sync/trigger",
            headers=_operator_headers(_ANALYST_TOKEN),
            json={"dataset_kind": "woocommerce_products", "target_code": "store_a"},
        )
        assert r_ro_trig.status_code == 403

        # 3. Browser CSRF / Host / Origin / Header protections on operator token
        # Missing Origin (even with Sec-Fetch-Site: same-origin) -> 403
        h_no_origin = _operator_headers()
        del h_no_origin["Origin"]
        h_no_origin["Sec-Fetch-Site"] = "same-origin"
        assert (
            await ac.post(
                "/api/v1/sync/trigger",
                headers=h_no_origin,
                json={"dataset_kind": "woocommerce_products", "target_code": "store_a"},
            )
        ).status_code == 403

        # Wrong Origin -> 403
        h_bad_origin = _operator_headers()
        h_bad_origin["Origin"] = "https://evil.example"
        assert (
            await ac.post(
                "/api/v1/sync/trigger",
                headers=h_bad_origin,
                json={"dataset_kind": "woocommerce_products", "target_code": "store_a"},
            )
        ).status_code == 403

        # Untrusted Host -> 403
        h_bad_host = _operator_headers()
        h_bad_host["Host"] = "evil.example:5183"
        assert (
            await ac.post(
                "/api/v1/sync/trigger",
                headers=h_bad_host,
                json={"dataset_kind": "woocommerce_products", "target_code": "store_a"},
            )
        ).status_code == 403

        # Untrusted X-Forwarded-Host -> 403
        h_bad_xfh = _operator_headers()
        h_bad_xfh["X-Forwarded-Host"] = "attacker.example"
        assert (
            await ac.post(
                "/api/v1/sync/trigger",
                headers=h_bad_xfh,
                json={"dataset_kind": "woocommerce_products", "target_code": "store_a"},
            )
        ).status_code == 403

        # Missing X-PIP-Sync-Request header -> 403
        h_no_hdr = _operator_headers()
        del h_no_hdr["X-PIP-Sync-Request"]
        assert (
            await ac.post(
                "/api/v1/sync/trigger",
                headers=h_no_hdr,
                json={"dataset_kind": "woocommerce_products", "target_code": "store_a"},
            )
        ).status_code == 403

        # Non-JSON Content-Type -> 415
        h_form = _operator_headers()
        h_form["Content-Type"] = "application/x-www-form-urlencoded"
        assert (
            await ac.post(
                "/api/v1/sync/trigger",
                headers=h_form,
                content="dataset_kind=woocommerce_products&target_code=store_a",
            )
        ).status_code == 415

        # 4. Cross-store isolation -> 403
        r_cross = await ac.post(
            "/api/v1/sync/trigger",
            headers=_operator_headers(_STORE_B_OPERATOR_TOKEN),
            json={"dataset_kind": "woocommerce_products", "target_code": "store_a"},
        )
        assert r_cross.status_code == 403

        # 5. Invalid payload (extra field / disallowed mode) -> 422
        assert (
            await ac.post(
                "/api/v1/sync/trigger",
                headers=_operator_headers(),
                json={
                    "dataset_kind": "woocommerce_products",
                    "target_code": "store_a",
                    "date_start": "2020-01-01",
                },
            )
        ).status_code == 422

        # 6. Rate-limit enforcement (max=2)
        sync_trigger_rate_limiter.reset()
        r1 = await ac.post(
            "/api/v1/sync/trigger",
            headers=_operator_headers(),
            json={"dataset_kind": "gsc", "target_code": "gsc-a"},
        )
        assert r1.status_code == 202
        r2 = await ac.post(
            "/api/v1/sync/trigger",
            headers=_operator_headers(),
            json={"dataset_kind": "ga4", "target_code": "ga4-a"},
        )
        assert r2.status_code == 202
        r3 = await ac.post(
            "/api/v1/sync/trigger",
            headers=_operator_headers(),
            json={"dataset_kind": "ads", "target_code": "ads-a"},
        )
        assert r3.status_code == 429
        assert "retry-after" in {k.lower() for k in r3.headers}


@pytest.mark.asyncio
async def test_dependency_guard_sync_all_and_status_health_dimensions(
    db_manager: DatabaseManager,
    seeded_stores: SqlAlchemySyncStateRepository,
) -> None:
    sync_trigger_rate_limiter.reset()
    test_settings = _build_test_settings(rate_limit_max=50)
    app = create_app()
    app.state.db_manager = db_manager
    app.dependency_overrides[get_settings] = lambda: test_settings

    # Seed a failed attempt on ga4 so we verify execution_health stays "failing" while queued
    repo = seeded_stores
    fail_enq = await repo.enqueue_job(
        dataset_kind="ga4",
        target_code="ga4-a",
        source_code="store_a",
        mode="rolling",
        params={"date_start": "2026-11-26", "date_end": "2026-12-02"},
        trigger_kind="cli",
    )
    claimed = await repo.claim_next_job(worker_id="w-fail:1", lease_seconds=60)
    assert claimed is not None
    _, fence = claimed
    await repo.fail_job(
        fence=fence,
        error_code="upstream_http_error",
        error_summary='HTTP 500 {"secret": "token=abc123"}',
        retryable=False,
        duration_seconds=Decimal("1.200"),
    )
    assert fail_enq.job.id == claimed[0].id

    # Enqueue a store_b job to verify cross-store job history isolation
    await repo.enqueue_job(
        dataset_kind="woocommerce_products",
        target_code="store_b",
        source_code="store_b",
        mode="complete",
        trigger_kind="cli",
    )

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://127.0.0.1:5183"
    ) as ac:
        # 1. Trigger Sync all for store_a -> complete WooCommerce + satisfied_by_parent for
        #    metadata/WPML + independent GSC/GA4/Ads rolling jobs
        r_all = await ac.post(
            "/api/v1/sync/trigger-all",
            headers=_operator_headers(),
            json={"source_code": "store_a"},
        )
        assert r_all.status_code == 202
        data = r_all.json()
        assert data["source_code"] == "store_a"
        assert data["satisfied_by_parent_count"] == 2
        by_kind = {it["dataset_kind"]: it for it in data["items"]}
        woo_job_id = by_kind["woocommerce_products"]["job"]["job_id"]
        assert by_kind["woocommerce_products"]["job"]["mode"] == "complete"
        assert by_kind["woocommerce_metadata"]["outcome"] == "satisfied_by_parent"
        assert by_kind["woocommerce_metadata"]["job"] is None
        assert by_kind["woocommerce_metadata"]["parent_job_id"] == woo_job_id
        assert by_kind["wpml_localization"]["outcome"] == "satisfied_by_parent"
        assert by_kind["wpml_localization"]["job"] is None
        assert by_kind["wpml_localization"]["parent_job_id"] == woo_job_id
        assert by_kind["gsc"]["job"]["mode"] == "rolling"
        assert by_kind["ga4"]["job"]["mode"] == "rolling"
        assert by_kind["ads"]["job"]["mode"] == "rolling"
        assert by_kind["ads"]["job"]["summary"]["report_type"] == "all"

        # 2. Mandatory dependency guard: manual WPML trigger while parent complete is queued
        #    must NOT create a conflicting child job
        r_wpml = await ac.post(
            "/api/v1/sync/trigger",
            headers=_operator_headers(),
            json={"dataset_kind": "wpml_localization", "target_code": "store_a"},
        )
        assert r_wpml.status_code == 202
        wpml_body = r_wpml.json()
        assert wpml_body["outcome"] == "satisfied_by_parent"
        assert wpml_body["job"] is None
        assert wpml_body["parent_job_id"] == woo_job_id

        # 3. Check GET /api/v1/sync/status independent dimensions:
        #    GA4 has a queued job (activity=queued) AND retains prior unresolved failure (failing)
        r_st = await ac.get(
            "/api/v1/sync/status",
            headers={"Authorization": f"Bearer {_OPERATOR_TOKEN}"},
        )
        assert r_st.status_code == 200
        st = r_st.json()
        assert st["can_trigger_sync"] is True
        assert st["overall_status"] == "attention_required"
        ds_by_kind = {d["dataset_kind"]: d for d in st["stores"][0]["datasets"]}
        assert ds_by_kind["ga4"]["execution_activity"] == "queued"
        assert ds_by_kind["ga4"]["execution_health"] == "failing"
        assert "[REDACTED]" in (ds_by_kind["ga4"]["last_error_summary"] or "")
        assert "abc123" not in (ds_by_kind["ga4"]["last_error_summary"] or "")
        assert ds_by_kind["woocommerce_metadata"]["schedule_mode"] == "dependency_chained"
        assert ds_by_kind["woocommerce_metadata"]["next_scheduled_at"] is None
        assert ds_by_kind["wpml_localization"]["next_scheduled_at"] is None
        assert "zero-activity" in (ds_by_kind["gsc"]["coverage_note"] or "")

        # 4. Check GET /api/v1/sync/jobs authorization & pagination: store_b job MUST NOT appear
        r_jobs = await ac.get(
            "/api/v1/sync/jobs?page=1&page_size=50",
            headers={"Authorization": f"Bearer {_OPERATOR_TOKEN}"},
        )
        assert r_jobs.status_code == 200
        jobs_page = r_jobs.json()
        assert all(it["source_code"] == "store_a" for it in jobs_page["items"])
        assert jobs_page["total"] == len(jobs_page["items"])
        assert all("abc123" not in (it.get("error_summary") or "") for it in jobs_page["items"])


@pytest.mark.asyncio
async def test_intra_store_scope_worker_unavailable_and_restart_pruning(
    db_manager: DatabaseManager,
    seeded_stores: SqlAlchemySyncStateRepository,
) -> None:
    sync_trigger_rate_limiter.reset()
    repo = seeded_stores
    now = datetime.now(UTC)

    # 1. Worker restart pruning: old stopped worker row is pruned when new worker starts
    await repo.upsert_worker_runtime(
        worker_id="old-container:1",
        status="idle",
        started_at=now,
        scheduler_enabled=True,
        now=now,
    )
    await repo.record_worker_shutdown(worker_id="old-container:1", now=now)
    await repo.upsert_worker_runtime(
        worker_id="new-container:1",
        status="idle",
        started_at=now,
        scheduler_enabled=True,
        now=now,
    )
    runtimes = await repo.list_worker_runtimes()
    assert len(runtimes) == 1
    assert runtimes[0].worker_id == "new-container:1"

    # Now stop the new worker so we verify healthy datasets + stopped worker -> worker_unavailable
    await repo.record_worker_shutdown(worker_id="new-container:1", now=now)

    # Build a principal authorized for store_a + gsc-a ONLY (not ga4-a or ads-a)
    partial_token = "tok-partial-store-a"
    base = get_settings()
    tokens = json.dumps(
        [
            {
                "token": partial_token,
                "principal_id": "ops-partial-a",
                "role": "scoped_analyst",
                "allowed_source_codes": ["store_a"],
                "allowed_gsc_properties": ["gsc-a"],
                "allowed_ga4_properties": [],
                "allowed_ads_accounts": [],
                "can_trigger_sync": True,
            }
        ]
    )
    partial_settings = Settings(
        app_env="test",
        auth_mode="token",
        api_auth_tokens_json=tokens,
        postgres_host=base.postgres_host,
        postgres_port=base.postgres_port,
        postgres_user=base.postgres_user,
        postgres_password=base.postgres_password,
        postgres_db=_TEST_DB,
        sync_trigger_allowed_origins=_ALLOWED_ORIGIN,
        sync_trigger_allowed_hosts=_ALLOWED_HOST,
    )
    app = create_app()
    app.state.db_manager = db_manager
    app.dependency_overrides[get_settings] = lambda: partial_settings

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://127.0.0.1:5183"
    ) as ac:
        r_st = await ac.get(
            "/api/v1/sync/status",
            headers={"Authorization": f"Bearer {partial_token}"},
        )
        assert r_st.status_code == 200
        st = r_st.json()
        # Only 4 datasets visible (woo_products, woo_metadata, wpml, gsc-a); ga4-a & ads-a hidden
        assert st["configured_dataset_count"] == 4
        assert st["dataset_health_status"] == "healthy"
        assert st["worker_runtime"]["status"] == "gracefully_stopped"
        assert st["overall_status"] == "worker_unavailable"

        # Intra-store unauthorized analytical property rejected with 403
        r_ga4 = await ac.post(
            "/api/v1/sync/trigger",
            headers=_operator_headers(partial_token),
            json={"dataset_kind": "ga4", "target_code": "ga4-a"},
        )
        assert r_ga4.status_code == 403

        # Atomic trigger-all enqueues only authorized targets (woo complete + gsc-a) and
        # marks metadata/wpml satisfied_by_parent
        r_all = await ac.post(
            "/api/v1/sync/trigger-all",
            headers=_operator_headers(partial_token),
            json={"source_code": "store_a"},
        )
        assert r_all.status_code == 202
        kinds = {it["dataset_kind"] for it in r_all.json()["items"]}
        assert kinds == {
            "woocommerce_products",
            "woocommerce_metadata",
            "wpml_localization",
            "gsc",
        }
