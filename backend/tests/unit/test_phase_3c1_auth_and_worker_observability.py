"""Unit tests for Phase 3C.1 authorization, MCP non-escalation, and worker observability."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import get_args

import pytest

from product_intelligence.application.sync_operations import extract_curated_job_summary
from product_intelligence.domain.ai_analyst import AiMcpDataExposurePolicy, AiToolName
from product_intelligence.domain.auth import (
    AnalyticalAuthorizationError,
    PrincipalContext,
)
from product_intelligence.domain.sync import (
    SyncJobRecord,
    SyncWorkerRuntimeRecord,
    classify_worker_runtime,
)
from product_intelligence.infrastructure.config import Settings


def test_principal_can_trigger_sync_defaults_false_everywhere() -> None:
    p_default = PrincipalContext(principal_id="analyst-1")
    assert p_default.can_trigger_sync is False
    with pytest.raises(AnalyticalAuthorizationError):
        p_default.require_sync_trigger()

    p_dev = PrincipalContext.default_local_dev()
    assert p_dev.can_trigger_sync is False

    p_test = PrincipalContext.full_readonly_for_tests()
    assert p_test.can_trigger_sync is False

    p_op = PrincipalContext.default_local_dev(can_trigger_sync=True)
    assert p_op.can_trigger_sync is True
    p_op.require_sync_trigger()


def test_settings_local_dev_requires_explicit_opt_in_and_token_default_deny() -> None:
    dev_default = Settings(app_env="development", auth_mode="local_dev")
    assert dev_default.resolve_principal(authorization_header=None).can_trigger_sync is False

    dev_opt_in = Settings(
        app_env="development",
        auth_mode="local_dev",
        allow_local_dev_sync_trigger=True,
    )
    assert dev_opt_in.resolve_principal(authorization_header=None).can_trigger_sync is True

    tokens = json.dumps(
        [
            {
                "token": "tok-analyst",
                "principal_id": "analyst-ro",
                "role": "scoped_analyst",
                "allowed_source_codes": ["zoca_woocommerce"],
            },
            {
                "token": "tok-operator",
                "principal_id": "ops-local",
                "role": "scoped_analyst",
                "allowed_source_codes": ["zoca_woocommerce"],
                "can_trigger_sync": True,
            },
        ]
    )
    prod_settings = Settings(
        app_env="production",
        auth_mode="token",
        api_auth_tokens_json=tokens,
        allow_local_dev_sync_trigger=True,
        postgres_password="non-default-prod-password",
    )
    p_ro = prod_settings.resolve_principal(authorization_header="Bearer tok-analyst")
    assert p_ro.can_trigger_sync is False

    p_op = prod_settings.resolve_principal(authorization_header="Bearer tok-operator")
    assert p_op.can_trigger_sync is True


def test_mcp_and_ai_analyst_never_escalate_sync_trigger_permission() -> None:
    tokens = json.dumps(
        [
            {
                "token": "tok-operator",
                "principal_id": "ops-local",
                "role": "scoped_analyst",
                "allowed_source_codes": ["zoca_woocommerce"],
                "can_trigger_sync": True,
            }
        ]
    )
    settings = Settings(
        app_env="production",
        auth_mode="token",
        api_auth_tokens_json=tokens,
        ai_mcp_auth_token="tok-operator",
        ai_mcp_allow_real_data=True,
        postgres_password="non-default-prod-password",
    )
    mcp_principal = settings.resolve_mcp_principal()
    assert mcp_principal.can_trigger_sync is False
    assert mcp_principal.read_only is True

    # Even direct clamp_principal on an operator principal with allow_real_data=True clamps False.
    op_principal = PrincipalContext(
        principal_id="ops-direct",
        allow_all_scopes=True,
        read_only=True,
        can_trigger_sync=True,
        auth_mode="bearer_token",
    )
    clamped_real = AiMcpDataExposurePolicy(allow_real_data=True).clamp_principal(op_principal)
    assert clamped_real.can_trigger_sync is False
    clamped_synth = AiMcpDataExposurePolicy(allow_real_data=False).clamp_principal(op_principal)
    assert clamped_synth.can_trigger_sync is False

    # AI Analyst tool registry must never expose sync enqueue tools.
    tool_names = set(get_args(AiToolName))
    assert len(tool_names) == 7
    assert not any("sync" in name or "trigger" in name for name in tool_names)


def test_classify_worker_runtime_distinguishes_all_five_states() -> None:
    now = datetime(2026, 12, 3, 16, 0, 0, tzinfo=UTC)

    # 1. No evidence
    no_ev = classify_worker_runtime((), now_utc=now, stale_seconds=90)
    assert no_ev.status == "no_evidence"
    assert no_ev.worker_id is None

    # 2. Available and idle
    idle_rec = SyncWorkerRuntimeRecord(
        worker_id="w1:1",
        status="idle",
        started_at=now - timedelta(minutes=10),
        last_heartbeat_at=now - timedelta(seconds=20),
        stopped_at=None,
        scheduler_enabled=True,
        current_job_id=None,
        app_revision="rev-a6ad868",
        updated_at=now - timedelta(seconds=20),
    )
    obs_idle = classify_worker_runtime((idle_rec,), now_utc=now, stale_seconds=90)
    assert obs_idle.status == "available_idle"
    assert obs_idle.heartbeat_age_seconds == 20
    assert obs_idle.scheduler_enabled is True
    assert obs_idle.app_revision == "rev-a6ad868"

    # 3. Available and executing
    exec_rec = SyncWorkerRuntimeRecord(
        worker_id="w1:1",
        status="executing",
        started_at=now - timedelta(minutes=10),
        last_heartbeat_at=now - timedelta(seconds=15),
        stopped_at=None,
        scheduler_enabled=True,
        current_job_id=42,
        app_revision="rev-a6ad868",
        updated_at=now - timedelta(seconds=15),
    )
    obs_exec = classify_worker_runtime((exec_rec,), now_utc=now, stale_seconds=90)
    assert obs_exec.status == "available_executing"
    assert obs_exec.current_job_id == 42

    # 4. Stale (e.g., crashed or restored backup without graceful shutdown)
    stale_rec = SyncWorkerRuntimeRecord(
        worker_id="w-old:1",
        status="executing",
        started_at=now - timedelta(hours=2),
        last_heartbeat_at=now - timedelta(seconds=180),
        stopped_at=None,
        scheduler_enabled=True,
        current_job_id=9,
        app_revision="rev-old",
        updated_at=now - timedelta(seconds=180),
    )
    obs_stale = classify_worker_runtime((stale_rec,), now_utc=now, stale_seconds=90)
    assert obs_stale.status == "stale"
    assert obs_stale.heartbeat_age_seconds == 180

    # 5. Gracefully stopped
    stopped_rec = SyncWorkerRuntimeRecord(
        worker_id="w1:1",
        status="stopped",
        started_at=now - timedelta(hours=1),
        last_heartbeat_at=now - timedelta(seconds=120),
        stopped_at=now - timedelta(seconds=120),
        scheduler_enabled=True,
        current_job_id=None,
        app_revision="rev-a6ad868",
        updated_at=now - timedelta(seconds=120),
    )
    obs_stopped = classify_worker_runtime((stopped_rec,), now_utc=now, stale_seconds=90)
    assert obs_stopped.status == "gracefully_stopped"
    assert obs_stopped.stopped_at == stopped_rec.stopped_at


def test_curated_job_summary_omits_raw_unallowlisted_fields() -> None:
    now = datetime(2026, 12, 3, 16, 0, 0, tzinfo=UTC)
    job = SyncJobRecord(
        id=10,
        dataset_kind="woocommerce_products",
        target_code="zoca_woocommerce",
        source_code="zoca_woocommerce",
        mode="complete",
        params={
            "date_start": "2026-11-26",
            "date_end": "2026-11-30",
            "secret_debug": "Bearer supersecret",
        },
        trigger_kind="manual",
        triggered_by_principal_id="ops-local",
        correlation_id="req-123",
        status="succeeded",
        priority=20,
        attempt=1,
        max_attempts=3,
        available_at=now,
        worker_id="w1:1",
        lease_token=None,
        claimed_at=now,
        lease_expires_at=None,
        heartbeat_at=now,
        started_at=now,
        finished_at=now,
        duration_seconds=Decimal("12.345"),
        error_code=None,
        error_summary=None,
        result_summary={
            "fetched": 50,
            "imported": 50,
            "created": 2,
            "updated": 3,
            "unchanged": 45,
            "chained_job_ids": [11, 12],
            "raw_http_body": "<html>secret</html>",
        },
        native_run_refs=(),
        created_at=now,
        updated_at=now,
    )
    summary = extract_curated_job_summary(job)
    assert summary.fetched_count == 50
    assert summary.imported_count == 50
    assert summary.created_count == 2
    assert summary.updated_count == 3
    assert summary.unchanged_count == 45
    assert summary.chained_job_ids == (11, 12)
    assert not hasattr(summary, "secret_debug")
    assert not hasattr(summary, "raw_http_body")
