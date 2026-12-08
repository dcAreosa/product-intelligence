"""Unit tests for Phase 3B sync diagnostics, error classification, and scheduler policies."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import pytest

from product_intelligence.application.sync_diagnostics import (
    classify_sync_error,
    compute_retry_delay_seconds,
    sanitize_error_summary,
)
from product_intelligence.application.sync_scheduler import (
    PRIORITY_CATCHUP_OR_GAP,
    PRIORITY_COMPLETE_CATALOGUE,
    PRIORITY_CURRENT_REFRESH,
    PRIORITY_TAX_RECONCILE,
    SyncSchedulerService,
)
from product_intelligence.domain.categories import PriceTaxBasis
from product_intelligence.domain.ga4_connector import Ga4ConfigurationError, Ga4TransportError
from product_intelligence.domain.sync import (
    DateInterval,
    SyncDatasetKind,
    SyncDatasetState,
    SyncEnqueueOutcome,
    SyncFenceViolationError,
    SyncJobRecord,
    SyncLockConflictError,
    SyncValidationError,
)
from product_intelligence.domain.sync_planning import default_policy_for_dataset


def test_sanitize_error_summary_redacts_secrets_and_truncates() -> None:
    raw = (
        "HTTP 401 Authorization: Bearer eyJhbGciOi.secret.token "
        "consumer_key=ck_0123456789abcdef0123456789abcdef "
        "consumer_secret=cs_fedcba9876543210fedcba9876543210 "
        "access_token=ya29.a0AfH6SMBx1234567890abcdef1234567890 "
        "password=supersecret " + ("x" * 600)
    )
    cleaned = sanitize_error_summary(raw)
    assert "eyJhbGciOi" not in cleaned
    assert "ck_0123456789" not in cleaned
    assert "cs_fedcba9876" not in cleaned
    assert "ya29.a0Af" not in cleaned
    assert "supersecret" not in cleaned
    assert "[REDACTED" in cleaned
    assert len(cleaned) <= 480

    # Raw JSON/HTML response bodies are stripped before persistence
    json_err = 'HTTP 502 Bad Gateway: {"error": {"message": "internal stack trace", "secret": "x"}}'
    html_err = "HTTP 503 Service Unavailable <!DOCTYPE html><html><body>Cloudflare</body></html>"
    assert "[response body omitted]" in sanitize_error_summary(json_err)
    assert "internal stack trace" not in sanitize_error_summary(json_err)
    assert "[response body omitted]" in sanitize_error_summary(html_err)
    assert "Cloudflare" not in sanitize_error_summary(html_err)


def test_classify_sync_error_categories_and_retry_after() -> None:
    lock_cls = classify_sync_error(SyncLockConflictError("lock busy"))
    assert lock_cls.category == "lock_contention"
    assert lock_cls.retryable is True
    assert lock_cls.consume_attempt is False

    fence_cls = classify_sync_error(SyncFenceViolationError("stale lease"))
    assert fence_cls.category == "stale_ownership"
    assert fence_cls.retryable is False
    assert fence_cls.attempt_status == "aborted"

    cfg_cls = classify_sync_error(Ga4ConfigurationError("missing credentials"))
    assert cfg_cls.category == "attention_required"
    assert cfg_cls.retryable is False
    assert cfg_cls.attempt_status == "attention_required"

    auth_cls = classify_sync_error(Ga4TransportError("HTTP 403 permission denied"))
    assert auth_cls.category == "attention_required"
    assert auth_cls.retryable is False

    rl_cls = classify_sync_error(Ga4TransportError("HTTP 429 too many requests Retry-After: 240"))
    assert rl_cls.category == "rate_limited"
    assert rl_cls.retryable is True
    assert rl_cls.retry_delay_seconds == 240

    tr_cls = classify_sync_error(Ga4TransportError("HTTP 503 service unavailable"), attempt=2)
    assert tr_cls.category == "transient_transport"
    assert tr_cls.retryable is True
    assert tr_cls.retry_delay_seconds == 120

    val_cls = classify_sync_error(SyncValidationError("bad window"))
    assert val_cls.category == "permanent_validation"
    assert val_cls.retryable is False

    assert (
        compute_retry_delay_seconds(attempt=10, base_delay_seconds=60, max_delay_seconds=1800)
        == 1800
    )


class _StubSyncRepo:
    def __init__(self, states: list[SyncDatasetState]) -> None:
        self.states = states
        self.enqueued: list[dict[str, Any]] = []
        self.schedule_updates: list[dict[str, Any]] = []
        self._next_id = 1

    async def list_dataset_states(
        self,
        *,
        source_code: str | None = None,
        dataset_kind: SyncDatasetKind | None = None,
    ) -> tuple[SyncDatasetState, ...]:
        return tuple(self.states)

    async def enqueue_job(self, **kwargs: Any) -> SyncEnqueueOutcome:
        self.enqueued.append(kwargs)
        jid = self._next_id
        self._next_id += 1
        now = datetime.now(UTC)
        rec = SyncJobRecord(
            id=jid,
            dataset_kind=kwargs["dataset_kind"],
            target_code=kwargs["target_code"],
            source_code=kwargs["source_code"],
            mode=kwargs["mode"],
            params=dict(kwargs.get("params") or {}),
            trigger_kind=kwargs.get("trigger_kind", "scheduled"),
            triggered_by_principal_id=None,
            correlation_id=None,
            status="queued",
            priority=kwargs.get("priority", 0),
            attempt=0,
            max_attempts=kwargs.get("max_attempts", 3),
            available_at=kwargs.get("available_at", now),
            worker_id=None,
            lease_token=None,
            claimed_at=None,
            started_at=None,
            heartbeat_at=None,
            lease_expires_at=None,
            finished_at=None,
            duration_seconds=None,
            result_summary={},
            native_run_refs=(),
            error_code=None,
            error_summary=None,
            created_at=now,
            updated_at=now,
        )
        return SyncEnqueueOutcome(job=rec, action="enqueued")

    async def update_dataset_schedule(self, **kwargs: Any) -> SyncDatasetState:
        self.schedule_updates.append(kwargs)
        for i, st in enumerate(self.states):
            if (
                st.dataset_kind == kwargs["dataset_kind"]
                and st.target_code == kwargs["target_code"]
            ):
                updated = SyncDatasetState(
                    id=st.id,
                    dataset_kind=st.dataset_kind,
                    target_code=st.target_code,
                    source_code=st.source_code,
                    enabled=st.enabled,
                    schedule_policy=st.schedule_policy,
                    next_scheduled_at=kwargs.get("next_scheduled_at", st.next_scheduled_at),
                    watermark_at=st.watermark_at,
                    last_incremental_succeeded_at=st.last_incremental_succeeded_at,
                    last_complete_reconciliation_at=st.last_complete_reconciliation_at,
                    managed_history_start_date=st.managed_history_start_date,
                    derived_coverage_intervals=st.derived_coverage_intervals,
                    last_requested_date_start=st.last_requested_date_start,
                    last_requested_date_end=st.last_requested_date_end,
                    last_completed_date_start=st.last_completed_date_start,
                    last_completed_date_end=st.last_completed_date_end,
                    max_observed_fact_date=st.max_observed_fact_date,
                    last_succeeded_at=st.last_succeeded_at,
                    last_attempted_at=st.last_attempted_at,
                    last_attempted_status=st.last_attempted_status,
                    last_error_code=st.last_error_code,
                    last_error_summary=st.last_error_summary,
                    consecutive_failures=st.consecutive_failures,
                    last_job_id=st.last_job_id,
                    state_metadata=st.state_metadata,
                    updated_at=st.updated_at,
                )
                self.states[i] = updated
                return updated
        raise AssertionError("state not found")


class _StubMetaLookup:
    def __init__(self, tax_basis: PriceTaxBasis = "tax_exclusive") -> None:
        self.tax_basis: PriceTaxBasis = tax_basis

    async def get_source_price_tax_basis(self, source_code: str) -> PriceTaxBasis:
        return self.tax_basis

    async def get_reporting_timezone(
        self,
        *,
        dataset_kind: SyncDatasetKind,
        target_code: str,
    ) -> str:
        return "America/Los_Angeles" if dataset_kind == "gsc" else "Europe/Madrid"


def _make_state(
    *,
    kind: SyncDatasetKind,
    target: str,
    enabled: bool = True,
    next_scheduled_at: datetime | None = None,
    watermark_at: datetime | None = None,
    last_complete_at: datetime | None = None,
    covered: tuple[DateInterval, ...] = (),
    managed_start: date | None = None,
) -> SyncDatasetState:
    now = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
    return SyncDatasetState(
        id=1,
        dataset_kind=kind,
        target_code=target,
        source_code="zoca_woocommerce",
        enabled=enabled,
        schedule_policy=default_policy_for_dataset(kind).to_dict(),
        next_scheduled_at=next_scheduled_at,
        watermark_at=watermark_at,
        last_incremental_succeeded_at=None,
        last_complete_reconciliation_at=last_complete_at,
        managed_history_start_date=managed_start,
        derived_coverage_intervals=covered,
        last_requested_date_start=None,
        last_requested_date_end=None,
        last_completed_date_start=None,
        last_completed_date_end=None,
        max_observed_fact_date=None,
        last_succeeded_at=None,
        last_attempted_at=None,
        last_attempted_status=None,
        last_error_code=None,
        last_error_summary=None,
        consecutive_failures=0,
        last_job_id=None,
        state_metadata={},
        updated_at=now,
    )


@pytest.mark.asyncio
async def test_scheduler_skips_disabled_and_chained_and_collapses_missed_outage() -> None:
    now = datetime(2026, 12, 3, 12, 10, tzinfo=UTC)  # 13:10 Europe/Madrid
    # Missed 6 hours of WooCommerce 30-min ticks, plus disabled GSC, plus chained metadata/WPML
    states = [
        _make_state(
            kind="woocommerce_products",
            target="zoca_woocommerce",
            enabled=True,
            next_scheduled_at=datetime(2026, 12, 3, 6, 0, tzinfo=UTC),
            watermark_at=datetime(2026, 12, 3, 5, 30, tzinfo=UTC),
            last_complete_at=datetime(2026, 12, 3, 1, 5, tzinfo=UTC),  # Already completed today
        ),
        _make_state(kind="woocommerce_metadata", target="zoca_woocommerce", enabled=True),
        _make_state(kind="wpml_localization", target="zoca_woocommerce", enabled=True),
        _make_state(kind="gsc", target="zoca-gsc", enabled=False),
    ]
    repo = _StubSyncRepo(states)
    scheduler = SyncSchedulerService(
        sync_repository=repo,  # type: ignore[arg-type]
        metadata_lookup=_StubMetaLookup("tax_exclusive"),
    )

    summary = await scheduler.tick(now_utc=now)
    assert summary.skipped_disabled == 1
    assert summary.skipped_dependency_chained == 2
    # Outage collapsed into ONE current incremental job, NOT 12 missed 30-min intervals!
    assert len(summary.enqueued_outcomes) == 1
    assert repo.enqueued[0]["mode"] == "incremental"
    assert repo.enqueued[0]["priority"] == PRIORITY_CURRENT_REFRESH
    # Next scheduled time advanced past `now` (12:30 UTC) -> immediate restart tick is a no-op!
    assert repo.states[0].next_scheduled_at == datetime(2026, 12, 3, 12, 30, tzinfo=UTC)

    summary2 = await scheduler.tick(now_utc=now)
    assert len(summary2.enqueued_outcomes) == 0
    assert summary2.skipped_not_due == 1


@pytest.mark.asyncio
async def test_scheduler_enforces_tax_reconcile_and_analytical_priority_separation() -> None:
    now = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
    states = [
        _make_state(
            kind="woocommerce_products",
            target="zoca_woocommerce",
            enabled=True,
            watermark_at=datetime(2026, 12, 3, 10, 0, tzinfo=UTC),
        ),
        _make_state(
            kind="ga4",
            target="zoca-ga4",
            enabled=True,
            covered=(
                DateInterval(date(2026, 11, 1), date(2026, 11, 5)),
                # Internal gap: 2026-11-06..2026-11-12
                DateInterval(date(2026, 11, 13), date(2026, 11, 20)),
            ),
            managed_start=date(2026, 11, 1),
        ),
    ]
    repo = _StubSyncRepo(states)
    scheduler = SyncSchedulerService(
        sync_repository=repo,  # type: ignore[arg-type]
        metadata_lookup=_StubMetaLookup("uncertain_pending_reconciliation"),
    )

    summary = await scheduler.tick(now_utc=now)
    woo_jobs = [e for e in repo.enqueued if e["dataset_kind"] == "woocommerce_products"]
    assert len(woo_jobs) == 1
    assert woo_jobs[0]["mode"] == "tax_reconcile"
    assert woo_jobs[0]["priority"] == PRIORITY_TAX_RECONCILE

    ga4_jobs = [e for e in repo.enqueued if e["dataset_kind"] == "ga4"]
    assert any(
        j["mode"] == "rolling" and j["priority"] == PRIORITY_CURRENT_REFRESH for j in ga4_jobs
    )
    assert any(
        j["mode"] == "gap_recovery" and j["priority"] == PRIORITY_CATCHUP_OR_GAP for j in ga4_jobs
    )
    assert len(summary.enqueued_outcomes) == len(repo.enqueued)
    assert PRIORITY_COMPLETE_CATALOGUE > PRIORITY_CURRENT_REFRESH > PRIORITY_CATCHUP_OR_GAP


@pytest.mark.asyncio
async def test_scheduler_coexistence_of_30min_incremental_and_nightly_complete_with_outage() -> (
    None
):
    # Offline 01:30..08:15 Europe/Madrid (00:30..07:15 UTC), missing 02:00 CET complete
    last_complete_yesterday = datetime(2026, 12, 2, 1, 5, tzinfo=UTC)  # 02:05 CET yesterday
    st = _make_state(
        kind="woocommerce_products",
        target="zoca_woocommerce",
        enabled=True,
        next_scheduled_at=datetime(2026, 12, 3, 0, 30, tzinfo=UTC),
        watermark_at=datetime(2026, 12, 3, 0, 0, tzinfo=UTC),
        last_complete_at=last_complete_yesterday,
    )
    repo = _StubSyncRepo([st])
    scheduler = SyncSchedulerService(
        sync_repository=repo,  # type: ignore[arg-type]
        metadata_lookup=_StubMetaLookup("tax_exclusive"),
    )

    # 1. Wakes at 07:15 UTC (08:15 CET): missed 02:00 complete runs (not 13 incrementals)
    t_wake = datetime(2026, 12, 3, 7, 15, tzinfo=UTC)
    s1 = await scheduler.tick(now_utc=t_wake)
    assert len(s1.enqueued_outcomes) == 1
    assert repo.enqueued[0]["mode"] == "complete"
    assert repo.enqueued[0]["priority"] == PRIORITY_COMPLETE_CATALOGUE
    # Next tick scheduled 30 minutes later (07:30 UTC)
    assert repo.states[0].next_scheduled_at == datetime(2026, 12, 3, 7, 30, tzinfo=UTC)

    # 2. Complete reconciliation succeeds at 07:20 UTC -> 07:30 tick resumes incremental
    completed_state = _make_state(
        kind="woocommerce_products",
        target="zoca_woocommerce",
        enabled=True,
        next_scheduled_at=datetime(2026, 12, 3, 7, 30, tzinfo=UTC),
        watermark_at=datetime(2026, 12, 3, 7, 16, tzinfo=UTC),
        last_complete_at=datetime(2026, 12, 3, 7, 20, tzinfo=UTC),
    )
    repo.states[0] = completed_state
    s2 = await scheduler.tick(now_utc=datetime(2026, 12, 3, 7, 30, tzinfo=UTC))
    assert len(s2.enqueued_outcomes) == 1
    assert repo.enqueued[1]["mode"] == "incremental"
    assert repo.enqueued[1]["priority"] == PRIORITY_CURRENT_REFRESH
