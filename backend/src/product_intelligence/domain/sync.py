"""Pure domain contracts for durable synchronization state, jobs, fencing, and execution locks."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Protocol

SyncDatasetKind = Literal[
    "woocommerce_products",
    "woocommerce_metadata",
    "wpml_localization",
    "gsc",
    "ga4",
    "ads",
]
VALID_SYNC_DATASET_KINDS: frozenset[str] = frozenset(
    {
        "woocommerce_products",
        "woocommerce_metadata",
        "wpml_localization",
        "gsc",
        "ga4",
        "ads",
    }
)

SyncJobMode = Literal[
    "incremental",
    "complete",
    "rolling",
    "backfill",
    "gap_recovery",
    "metadata",
    "tax_reconcile",
]
VALID_SYNC_JOB_MODES: frozenset[str] = frozenset(
    {
        "incremental",
        "complete",
        "rolling",
        "backfill",
        "gap_recovery",
        "metadata",
        "tax_reconcile",
    }
)

SyncTriggerKind = Literal["scheduled", "manual", "chained", "cli"]
SyncJobStatus = Literal["queued", "running", "succeeded", "failed", "cancelled", "abandoned"]
SyncAttemptStatus = Literal["succeeded", "failed", "aborted", "cancelled", "attention_required"]
SyncWorkerRuntimeStatus = Literal["idle", "executing", "stopped"]
SyncWorkerObservabilityStatus = Literal[
    "available_idle",
    "available_executing",
    "stale",
    "gracefully_stopped",
    "no_evidence",
]


class SyncValidationError(ValueError):
    """Raised when synchronization policies, windows, or job requests are invalid."""


class SyncLockConflictError(RuntimeError):
    """Raised when an execution-level lock is already held by another active sync or maintenance."""


class SyncFenceViolationError(RuntimeError):
    """Raised when a stale worker/execution attempts to publish after losing lease ownership."""


class SyncParentDependencyActiveError(RuntimeError):
    """Raised when a dependent dataset enqueue encounters an active complete parent job."""

    def __init__(self, *, parent_job_id: int) -> None:
        super().__init__(f"Active parent complete reconciliation job #{parent_job_id} exists.")
        self.parent_job_id = parent_job_id


@dataclass(frozen=True, slots=True)
class SyncEnqueueRequest:
    """Validated request item for single or atomic batch job enqueueing."""

    dataset_kind: SyncDatasetKind
    target_code: str
    source_code: str
    mode: SyncJobMode
    params: Mapping[str, object] = field(default_factory=lambda: dict[str, object]())
    trigger_kind: SyncTriggerKind = "cli"
    triggered_by_principal_id: str | None = None
    correlation_id: str | None = None
    priority: int = 0
    max_attempts: int = 3
    available_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ChainedJobRequest:
    """Dependent synchronization job enqueued atomically with parent job completion."""

    dataset_kind: SyncDatasetKind
    target_code: str
    source_code: str
    mode: SyncJobMode
    params: Mapping[str, object] = field(default_factory=lambda: dict[str, object]())
    correlation_id: str | None = None
    priority: int = 0


@dataclass(frozen=True, slots=True)
class SyncExecutionFence:
    """Publication-level ownership proof verified inside data-writing transactions."""

    job_id: int
    lease_token: str


@dataclass(frozen=True, slots=True)
class NativeRunRef:
    """Reference from a sync_job to a detailed native import-run record."""

    table: str
    run_id: int
    report_type: str | None = None

    def to_dict(self) -> dict[str, object]:
        out: dict[str, object] = {"table": self.table, "run_id": self.run_id}
        if self.report_type is not None:
            out["report_type"] = self.report_type
        return out


@dataclass(frozen=True, slots=True)
class DateInterval:
    """Inclusive reporting-date interval [start, end]."""

    start: date
    end: date

    def __post_init__(self) -> None:
        if self.start > self.end:
            raise SyncValidationError(
                f"DateInterval start ({self.start}) must be <= end ({self.end})."
            )

    @property
    def day_count(self) -> int:
        return (self.end - self.start).days + 1

    def to_dict(self) -> dict[str, str]:
        return {"start": self.start.isoformat(), "end": self.end.isoformat()}

    @classmethod
    def from_dict(cls, raw: Mapping[str, object]) -> DateInterval:
        return cls(
            start=date.fromisoformat(str(raw["start"])),
            end=date.fromisoformat(str(raw["end"])),
        )


@dataclass(frozen=True, slots=True)
class SyncDatasetState:
    """Durable synchronization policy, execution status, watermark, and derived coverage."""

    id: int
    dataset_kind: SyncDatasetKind
    target_code: str
    source_code: str
    enabled: bool
    schedule_policy: dict[str, object]
    managed_history_start_date: date | None
    last_attempted_at: datetime | None
    last_attempted_status: SyncAttemptStatus | None
    last_error_code: str | None
    last_error_summary: str | None
    consecutive_failures: int
    last_job_id: int | None
    last_succeeded_at: datetime | None
    last_incremental_succeeded_at: datetime | None
    last_complete_reconciliation_at: datetime | None
    watermark_at: datetime | None
    last_requested_date_start: date | None
    last_requested_date_end: date | None
    last_completed_date_start: date | None
    last_completed_date_end: date | None
    max_observed_fact_date: date | None
    derived_coverage_intervals: tuple[DateInterval, ...]
    next_scheduled_at: datetime | None
    state_metadata: dict[str, object]
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class SyncJobRecord:
    """Persisted synchronization execution job with lease ownership and timing evidence."""

    id: int
    dataset_kind: SyncDatasetKind
    target_code: str
    source_code: str
    mode: SyncJobMode
    params: dict[str, object]
    trigger_kind: SyncTriggerKind
    triggered_by_principal_id: str | None
    correlation_id: str | None
    status: SyncJobStatus
    priority: int
    attempt: int
    max_attempts: int
    available_at: datetime
    worker_id: str | None
    lease_token: str | None
    claimed_at: datetime | None
    lease_expires_at: datetime | None
    heartbeat_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    duration_seconds: Decimal | None
    error_code: str | None
    error_summary: str | None
    result_summary: dict[str, object]
    native_run_refs: tuple[NativeRunRef, ...]
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class SyncEnqueueOutcome:
    """Outcome of enqueueing a synchronization job with deduplication/superseding."""

    job: SyncJobRecord
    action: Literal["enqueued", "deduplicated", "superseded_existing", "coalesced"]
    superseded_job_ids: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class SyncWorkerRuntimeRecord:
    """Durable runtime heartbeat snapshot for one synchronization worker process."""

    worker_id: str
    status: SyncWorkerRuntimeStatus
    started_at: datetime
    last_heartbeat_at: datetime
    stopped_at: datetime | None
    scheduler_enabled: bool
    current_job_id: int | None
    app_revision: str | None
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class SyncWorkerObservabilitySummary:
    """Classified worker runtime availability derived strictly from durable heartbeats."""

    status: SyncWorkerObservabilityStatus
    worker_id: str | None
    started_at: datetime | None
    last_heartbeat_at: datetime | None
    stopped_at: datetime | None
    scheduler_enabled: bool | None
    current_job_id: int | None
    app_revision: str | None
    stale_after_seconds: int
    heartbeat_age_seconds: int | None


@dataclass(frozen=True, slots=True)
class SyncStoreMetadata:
    """Read-only store metadata supporting Data Sources grouping and catalogue freshness."""

    source_code: str
    source_name: str
    price_tax_basis: str
    latest_product_observed_at: datetime | None


def classify_worker_runtime(
    records: Sequence[SyncWorkerRuntimeRecord],
    *,
    now_utc: datetime,
    stale_seconds: int = 90,
) -> SyncWorkerObservabilitySummary:
    """Classify worker availability from persisted runtime records without assuming liveness.

    Fresh live records (`idle`/`executing`, `stopped_at is None`, age <= `stale_seconds`)
    take precedence over historical stopped/stale records. Stale non-stopped records are
    explicitly classified as `stale` (never misrepresented as live after crash/restore).
    """
    if not records:
        return SyncWorkerObservabilitySummary(
            status="no_evidence",
            worker_id=None,
            started_at=None,
            last_heartbeat_at=None,
            stopped_at=None,
            scheduler_enabled=None,
            current_job_id=None,
            app_revision=None,
            stale_after_seconds=stale_seconds,
            heartbeat_age_seconds=None,
        )

    def _age_seconds(rec: SyncWorkerRuntimeRecord) -> int:
        delta = (now_utc - rec.last_heartbeat_at).total_seconds()
        return max(0, int(delta))

    ordered = sorted(records, key=lambda r: (r.last_heartbeat_at, r.updated_at), reverse=True)
    for rec in ordered:
        age = _age_seconds(rec)
        if rec.status in ("idle", "executing") and rec.stopped_at is None and age <= stale_seconds:
            obs_status: SyncWorkerObservabilityStatus = (
                "available_executing" if rec.status == "executing" else "available_idle"
            )
            return SyncWorkerObservabilitySummary(
                status=obs_status,
                worker_id=rec.worker_id,
                started_at=rec.started_at,
                last_heartbeat_at=rec.last_heartbeat_at,
                stopped_at=None,
                scheduler_enabled=rec.scheduler_enabled,
                current_job_id=rec.current_job_id,
                app_revision=rec.app_revision,
                stale_after_seconds=stale_seconds,
                heartbeat_age_seconds=age,
            )

    latest = ordered[0]
    latest_age = _age_seconds(latest)
    if latest.status == "stopped" and latest.stopped_at is not None:
        return SyncWorkerObservabilitySummary(
            status="gracefully_stopped",
            worker_id=latest.worker_id,
            started_at=latest.started_at,
            last_heartbeat_at=latest.last_heartbeat_at,
            stopped_at=latest.stopped_at,
            scheduler_enabled=latest.scheduler_enabled,
            current_job_id=None,
            app_revision=latest.app_revision,
            stale_after_seconds=stale_seconds,
            heartbeat_age_seconds=latest_age,
        )

    return SyncWorkerObservabilitySummary(
        status="stale",
        worker_id=latest.worker_id,
        started_at=latest.started_at,
        last_heartbeat_at=latest.last_heartbeat_at,
        stopped_at=latest.stopped_at,
        scheduler_enabled=latest.scheduler_enabled,
        current_job_id=latest.current_job_id,
        app_revision=latest.app_revision,
        stale_after_seconds=stale_seconds,
        heartbeat_age_seconds=latest_age,
    )


@dataclass(frozen=True, slots=True)
class SyncBootstrapSummary:
    """Summary of bootstrapping sync_dataset_states from existing native evidence."""

    created_count: int
    updated_count: int
    states: tuple[SyncDatasetState, ...] = ()


@dataclass(frozen=True, slots=True)
class ExecutionLockKey:
    """Typed PostgreSQL session-level advisory lock key (namespace, key)."""

    namespace: int
    key: int
    label: str


class ExecutionLockManager(Protocol):
    """Port for session-level execution exclusion across worker and direct CLI commands."""

    def acquire(
        self,
        locks: Sequence[ExecutionLockKey],
    ) -> AbstractAsyncContextManager[None]:
        """Acquire all requested execution locks in deterministic order, releasing on exit."""
        ...


class SyncStateRepository(Protocol):
    """Port for durable synchronization state, queue persistence, fencing, and coverage."""

    async def bootstrap_dataset_states(
        self,
        *,
        dry_run: bool = False,
    ) -> SyncBootstrapSummary:
        """Bootstrap sync_dataset_states from registered targets and native import history."""
        ...

    async def list_dataset_states(
        self,
        *,
        source_code: str | None = None,
        dataset_kind: SyncDatasetKind | None = None,
    ) -> tuple[SyncDatasetState, ...]:
        """Return durable dataset synchronization states."""
        ...

    async def get_dataset_state(
        self,
        *,
        dataset_kind: SyncDatasetKind,
        target_code: str,
    ) -> SyncDatasetState | None:
        """Return one dataset synchronization state if registered."""
        ...

    async def list_jobs(
        self,
        *,
        source_code: str | None = None,
        dataset_kind: SyncDatasetKind | None = None,
        status: SyncJobStatus | None = None,
        limit: int = 25,
    ) -> tuple[SyncJobRecord, ...]:
        """Return recent sync_jobs ordered newest first."""
        ...

    async def enqueue_job(
        self,
        *,
        dataset_kind: SyncDatasetKind,
        target_code: str,
        source_code: str,
        mode: SyncJobMode,
        params: Mapping[str, object] | None = None,
        trigger_kind: SyncTriggerKind = "cli",
        triggered_by_principal_id: str | None = None,
        correlation_id: str | None = None,
        priority: int = 0,
        max_attempts: int = 3,
        available_at: datetime | None = None,
    ) -> SyncEnqueueOutcome:
        """Enqueue a synchronization job with deduplication, coalescing, and superseding."""
        ...

    async def enqueue_jobs_atomic(
        self,
        requests: Sequence[SyncEnqueueRequest],
    ) -> tuple[SyncEnqueueOutcome, ...]:
        """Atomically enqueue/deduplicate a batch of jobs within one PostgreSQL transaction."""
        ...

    async def claim_next_job(
        self,
        *,
        worker_id: str,
        lease_seconds: int = 300,
        now: datetime | None = None,
    ) -> tuple[SyncJobRecord, SyncExecutionFence] | None:
        """Atomically claim the highest-priority eligible queued job with a fresh lease token."""
        ...

    async def heartbeat_job(
        self,
        *,
        fence: SyncExecutionFence,
        lease_seconds: int = 300,
        now: datetime | None = None,
    ) -> bool:
        """Extend an active job lease only when fence matches current ownership."""
        ...

    async def reclaim_expired_leases(
        self,
        *,
        now: datetime | None = None,
        retry_delay_seconds: int = 60,
    ) -> tuple[int, ...]:
        """Reclaim running jobs whose lease expired, re-queuing or marking abandoned."""
        ...

    async def complete_job(
        self,
        *,
        fence: SyncExecutionFence,
        duration_seconds: Decimal,
        result_summary: Mapping[str, object] | None = None,
        native_run_refs: Sequence[NativeRunRef] = (),
        watermark_at: datetime | None = None,
        is_incremental_success: bool = False,
        is_complete_reconciliation: bool = False,
        requested_window: DateInterval | None = None,
        completed_window: DateInterval | None = None,
        max_observed_fact_date: date | None = None,
        state_metadata_patch: Mapping[str, object] | None = None,
        chained_jobs: Sequence[ChainedJobRequest] = (),
        now: datetime | None = None,
    ) -> SyncJobRecord:
        """Mark a fenced job succeeded and advance durable state atomically."""
        ...

    async def fail_job(
        self,
        *,
        fence: SyncExecutionFence,
        error_code: str,
        error_summary: str,
        retryable: bool = False,
        retry_delay_seconds: int = 60,
        duration_seconds: Decimal | None = None,
        native_run_refs: Sequence[NativeRunRef] = (),
        attempt_status: SyncAttemptStatus = "failed",
        state_metadata_patch: Mapping[str, object] | None = None,
        now: datetime | None = None,
    ) -> SyncJobRecord:
        """Record fenced job failure without advancing watermarks or completed coverage."""
        ...

    async def defer_job_on_lock_conflict(
        self,
        *,
        fence: SyncExecutionFence,
        delay_seconds: int = 30,
        reason: str = "Deferred due to active execution lock contention.",
        now: datetime | None = None,
    ) -> SyncJobRecord:
        """Re-queue a lock-contended job without burning retries or marking state unhealthy."""
        ...

    async def update_dataset_schedule(
        self,
        *,
        dataset_kind: SyncDatasetKind,
        target_code: str,
        enabled: bool | None = None,
        schedule_policy: Mapping[str, object] | None = None,
        next_scheduled_at: datetime | None = None,
        clear_next_scheduled_at: bool = False,
        managed_history_start_date: date | None = None,
        now: datetime | None = None,
    ) -> SyncDatasetState:
        """Update durable dataset schedule configuration, enabled flag, or next-due timestamp."""
        ...

    async def refresh_derived_coverage(
        self,
        *,
        dataset_kind: SyncDatasetKind,
        target_code: str,
    ) -> tuple[DateInterval, ...]:
        """Rebuild derived_coverage_intervals directly from authoritative native run tables."""
        ...

    async def list_active_jobs(
        self,
        *,
        source_codes: Sequence[str] | None = None,
    ) -> tuple[SyncJobRecord, ...]:
        """Return all currently queued or running sync_jobs ordered by priority and age."""
        ...

    async def list_jobs_page(
        self,
        *,
        allowed_pairs: Sequence[tuple[SyncDatasetKind, str]] | None = None,
        source_code: str | None = None,
        dataset_kind: SyncDatasetKind | None = None,
        target_code: str | None = None,
        status: SyncJobStatus | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[tuple[SyncJobRecord, ...], int]:
        """Return a server-paginated, authorization-filtered page of sync_jobs and total count."""
        ...

    async def list_store_metadata(
        self,
        *,
        source_codes: Sequence[str] | None = None,
    ) -> tuple[SyncStoreMetadata, ...]:
        """Return source display names, price_tax_basis, and latest product observation time."""
        ...

    async def upsert_worker_runtime(
        self,
        *,
        worker_id: str,
        status: SyncWorkerRuntimeStatus,
        started_at: datetime,
        scheduler_enabled: bool,
        current_job_id: int | None = None,
        app_revision: str | None = None,
        now: datetime | None = None,
    ) -> SyncWorkerRuntimeRecord:
        """Insert or update the durable runtime heartbeat row for worker_id in place."""
        ...

    async def record_worker_shutdown(
        self,
        *,
        worker_id: str,
        now: datetime | None = None,
    ) -> SyncWorkerRuntimeRecord | None:
        """Mark worker_id gracefully stopped with stopped_at timestamp."""
        ...

    async def list_worker_runtimes(self) -> tuple[SyncWorkerRuntimeRecord, ...]:
        """Return persisted worker runtime heartbeat records ordered newest first."""
        ...


# Keep AsyncIterator referenced for callers implementing async context managers.
__all__ = [
    "VALID_SYNC_DATASET_KINDS",
    "VALID_SYNC_JOB_MODES",
    "AsyncIterator",
    "ChainedJobRequest",
    "DateInterval",
    "ExecutionLockKey",
    "ExecutionLockManager",
    "NativeRunRef",
    "SyncAttemptStatus",
    "SyncBootstrapSummary",
    "SyncDatasetKind",
    "SyncDatasetState",
    "SyncEnqueueOutcome",
    "SyncEnqueueRequest",
    "SyncExecutionFence",
    "SyncFenceViolationError",
    "SyncJobMode",
    "SyncJobRecord",
    "SyncJobStatus",
    "SyncLockConflictError",
    "SyncParentDependencyActiveError",
    "SyncStateRepository",
    "SyncStoreMetadata",
    "SyncTriggerKind",
    "SyncValidationError",
    "SyncWorkerObservabilityStatus",
    "SyncWorkerObservabilitySummary",
    "SyncWorkerRuntimeRecord",
    "SyncWorkerRuntimeStatus",
    "classify_worker_runtime",
]
