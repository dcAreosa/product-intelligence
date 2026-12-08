"""Single-worker PostgreSQL-backed synchronization executor, heartbeat, and lifecycle service."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import socket
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from time import monotonic
from typing import Literal, Protocol, cast

from product_intelligence.application.sync_diagnostics import (
    classify_sync_error,
    sanitize_error_summary,
)
from product_intelligence.application.sync_scheduler import (
    PRIORITY_COMPLETE_CATALOGUE,
    PRIORITY_TAX_RECONCILE,
    SyncSchedulerService,
)
from product_intelligence.domain.sync import (
    ChainedJobRequest,
    DateInterval,
    ExecutionLockKey,
    ExecutionLockManager,
    NativeRunRef,
    SyncDatasetKind,
    SyncDatasetState,
    SyncExecutionFence,
    SyncFenceViolationError,
    SyncJobMode,
    SyncJobRecord,
    SyncLockConflictError,
    SyncStateRepository,
    SyncWorkerRuntimeStatus,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class SyncWorkerConfig:
    """Validated runtime settings for the single-worker synchronization process."""

    worker_id: str = field(default_factory=lambda: f"{socket.gethostname()}:{os.getpid()}")
    lease_seconds: int = 180
    heartbeat_seconds: int = 30
    runtime_heartbeat_seconds: float = 30.0
    recovery_sweep_seconds: int = 60
    poll_interval_seconds: float = 5.0
    scheduler_interval_seconds: float = 30.0
    lock_defer_seconds: int = 30
    retry_base_delay_seconds: int = 60
    app_revision: str | None = None

    def __post_init__(self) -> None:
        if self.lease_seconds < 15:
            raise ValueError("lease_seconds must be >= 15.")
        if self.heartbeat_seconds < 1 or self.heartbeat_seconds >= self.lease_seconds:
            raise ValueError("heartbeat_seconds must be >= 1 and < lease_seconds.")
        if self.runtime_heartbeat_seconds <= 0:
            raise ValueError("runtime_heartbeat_seconds must be > 0.")
        if self.recovery_sweep_seconds < 5:
            raise ValueError("recovery_sweep_seconds must be >= 5.")
        if self.poll_interval_seconds <= 0:
            raise ValueError("poll_interval_seconds must be > 0.")


@dataclass(frozen=True, slots=True)
class SyncExecutionOutcome:
    """Structured result returned by an explicit dataset handler."""

    native_run_refs: tuple[NativeRunRef, ...] = ()
    result_summary: Mapping[str, object] = field(default_factory=lambda: dict[str, object]())
    watermark_at: datetime | None = None
    is_incremental_success: bool = False
    is_complete_reconciliation: bool = False
    requested_window: DateInterval | None = None
    completed_window: DateInterval | None = None
    max_observed_fact_date: date | None = None
    state_metadata_patch: Mapping[str, object] | None = None
    requires_tax_reconciliation: bool = False


class SyncDatasetExecutor(Protocol):
    """Explicit dataset-to-service execution port (no arbitrary CLI dispatch)."""

    async def resolve_lock_keys(self, job: SyncJobRecord) -> tuple[ExecutionLockKey, ...]:
        """Resolve all shared execution-level lock keys required for this job."""
        ...

    async def execute(
        self,
        job: SyncJobRecord,
        *,
        fence: SyncExecutionFence,
        state: SyncDatasetState | None,
    ) -> SyncExecutionOutcome:
        """Execute the dataset's ingestion service, propagating fence into all DB writes."""
        ...


JobProcessingDisposition = Literal[
    "idle",
    "succeeded",
    "deferred_lock_conflict",
    "failed",
    "retried",
    "aborted_stale_ownership",
    "interrupted",
]


@dataclass(frozen=True, slots=True)
class JobProcessingResult:
    """Observable outcome of attempting to claim and process one job."""

    disposition: JobProcessingDisposition
    job_id: int | None = None
    dataset_kind: str | None = None
    target_code: str | None = None
    mode: str | None = None
    chained_job_ids: tuple[int, ...] = ()
    error_code: str | None = None
    error_summary: str | None = None


class SyncWorkerService:
    """Single-worker, global-concurrency-1 PostgreSQL job executor & lifecycle manager."""

    def __init__(
        self,
        *,
        sync_repository: SyncStateRepository,
        lock_manager: ExecutionLockManager,
        executor: SyncDatasetExecutor,
        scheduler: SyncSchedulerService | None = None,
        config: SyncWorkerConfig | None = None,
    ) -> None:
        self._sync_repo = sync_repository
        self._lock_manager = lock_manager
        self._executor = executor
        self._scheduler = scheduler
        self._config = config or SyncWorkerConfig()
        self._shutdown_requested = asyncio.Event()
        self._started_at: datetime | None = None
        self._runtime_scheduler_enabled: bool = False
        self._current_job_id: int | None = None

    @property
    def config(self) -> SyncWorkerConfig:
        return self._config

    def request_shutdown(self) -> None:
        """Signal the worker loop to stop claiming new jobs and shut down gracefully."""
        self._shutdown_requested.set()

    async def emit_runtime_heartbeat(
        self,
        *,
        status: SyncWorkerRuntimeStatus | None = None,
        now_utc: datetime | None = None,
    ) -> None:
        """Persist an independent worker-runtime heartbeat (separate from job ownership leases)."""
        started_at = self._started_at or now_utc or datetime.now(UTC)
        effective_status: SyncWorkerRuntimeStatus = (
            status if status is not None else ("executing" if self._current_job_id else "idle")
        )
        try:
            await self._sync_repo.upsert_worker_runtime(
                worker_id=self._config.worker_id,
                status=effective_status,
                started_at=started_at,
                scheduler_enabled=self._runtime_scheduler_enabled,
                current_job_id=self._current_job_id if effective_status == "executing" else None,
                app_revision=self._config.app_revision,
                now=now_utc,
            )
        except Exception as exc:
            logger.warning(
                "Worker runtime heartbeat update failed for '%s': %s",
                self._config.worker_id,
                sanitize_error_summary(str(exc)),
            )

    async def _runtime_heartbeat_loop(self) -> None:
        """Continuously refresh worker-runtime heartbeat even during long-running acquisitions."""
        while not self._shutdown_requested.is_set():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(
                    self._shutdown_requested.wait(),
                    timeout=self._config.runtime_heartbeat_seconds,
                )
            if self._shutdown_requested.is_set():
                break
            await self.emit_runtime_heartbeat()

    async def recover_expired_leases(self, *, now_utc: datetime | None = None) -> tuple[int, ...]:
        """Reclaim any running jobs whose lease expired (e.g., crash or backup restore)."""
        reclaimed = await self._sync_repo.reclaim_expired_leases(
            now=now_utc,
            retry_delay_seconds=self._config.retry_base_delay_seconds,
        )
        if reclaimed:
            logger.warning(
                "Reclaimed %d expired sync job lease(s): %s",
                len(reclaimed),
                list(reclaimed),
            )
        return reclaimed

    async def process_one_job(self, *, now_utc: datetime | None = None) -> JobProcessingResult:
        """Atomically claim and execute at most one eligible queued job."""
        if self._shutdown_requested.is_set():
            return JobProcessingResult(disposition="idle")

        claimed = await self._sync_repo.claim_next_job(
            worker_id=self._config.worker_id,
            lease_seconds=self._config.lease_seconds,
            now=now_utc,
        )
        if claimed is None:
            return JobProcessingResult(disposition="idle")

        job, fence = claimed
        started = monotonic()
        self._current_job_id = job.id
        if self._started_at is not None:
            await self.emit_runtime_heartbeat(status="executing", now_utc=now_utc)
        logger.info(
            "Claimed sync job #%d (%s:%s mode=%s attempt=%d/%d)",
            job.id,
            job.dataset_kind,
            job.target_code,
            job.mode,
            job.attempt,
            job.max_attempts,
        )

        try:
            # 1. Resolve and acquire shared execution locks BEFORE invoking dataset acquisition
            try:
                lock_keys = await self._executor.resolve_lock_keys(job)
            except Exception as exc:
                return await self._record_failure(job, fence, exc, started=started, now_utc=now_utc)

            try:
                async with self._lock_manager.acquire(lock_keys):
                    return await self._execute_locked_job(
                        job,
                        fence=fence,
                        started=started,
                        now_utc=now_utc,
                    )
            except SyncLockConflictError as exc:
                reason = sanitize_error_summary(str(exc))
                logger.info(
                    "Deferring sync job #%d (%s:%s) due to execution lock contention: %s",
                    job.id,
                    job.dataset_kind,
                    job.target_code,
                    reason,
                )
                try:
                    await self._sync_repo.defer_job_on_lock_conflict(
                        fence=fence,
                        delay_seconds=self._config.lock_defer_seconds,
                        reason=reason,
                        now=now_utc,
                    )
                except SyncFenceViolationError:
                    return JobProcessingResult(
                        disposition="aborted_stale_ownership",
                        job_id=job.id,
                        dataset_kind=job.dataset_kind,
                        target_code=job.target_code,
                        mode=job.mode,
                        error_code="fence_violation",
                    )
                return JobProcessingResult(
                    disposition="deferred_lock_conflict",
                    job_id=job.id,
                    dataset_kind=job.dataset_kind,
                    target_code=job.target_code,
                    mode=job.mode,
                    error_code="lock_contention_deferred",
                    error_summary=reason,
                )
        finally:
            self._current_job_id = None
            if self._started_at is not None and not self._shutdown_requested.is_set():
                await self.emit_runtime_heartbeat(status="idle", now_utc=now_utc)

    async def _execute_locked_job(
        self,
        job: SyncJobRecord,
        *,
        fence: SyncExecutionFence,
        started: float,
        now_utc: datetime | None,
    ) -> JobProcessingResult:
        state = await self._sync_repo.get_dataset_state(
            dataset_kind=job.dataset_kind,
            target_code=job.target_code,
        )
        lease_lost = asyncio.Event()
        exec_task = asyncio.create_task(
            self._executor.execute(job, fence=fence, state=state),
            name=f"sync-exec-{job.id}",
        )
        heartbeat_task = asyncio.create_task(
            self._heartbeat_loop(fence, lease_lost=lease_lost, exec_task=exec_task),
            name=f"sync-hb-{job.id}",
        )

        try:
            outcome = await exec_task
        except asyncio.CancelledError:
            if lease_lost.is_set():
                logger.warning(
                    "Sync job #%d (%s:%s) aborted: lease ownership lost during heartbeat.",
                    job.id,
                    job.dataset_kind,
                    job.target_code,
                )
                return JobProcessingResult(
                    disposition="aborted_stale_ownership",
                    job_id=job.id,
                    dataset_kind=job.dataset_kind,
                    target_code=job.target_code,
                    mode=job.mode,
                    error_code="lease_lost",
                )
            # Graceful shutdown interruption: re-queue cleanly if we still hold the fence
            duration = Decimal(str(round(monotonic() - started, 3)))
            with contextlib.suppress(SyncFenceViolationError):
                await self._sync_repo.fail_job(
                    fence=fence,
                    error_code="worker_interrupted",
                    error_summary="Worker interrupted during graceful shutdown; re-queued safely.",
                    retryable=True,
                    retry_delay_seconds=15,
                    duration_seconds=duration,
                    attempt_status="aborted",
                    now=now_utc,
                )
            return JobProcessingResult(
                disposition="interrupted",
                job_id=job.id,
                dataset_kind=job.dataset_kind,
                target_code=job.target_code,
                mode=job.mode,
                error_code="worker_interrupted",
            )
        except SyncFenceViolationError as exc:
            logger.warning(
                "Sync job #%d (%s:%s) publication rejected by execution fence: %s",
                job.id,
                job.dataset_kind,
                job.target_code,
                sanitize_error_summary(str(exc)),
            )
            return JobProcessingResult(
                disposition="aborted_stale_ownership",
                job_id=job.id,
                dataset_kind=job.dataset_kind,
                target_code=job.target_code,
                mode=job.mode,
                error_code="fence_violation",
                error_summary=sanitize_error_summary(str(exc)),
            )
        except Exception as exc:
            return await self._record_failure(job, fence, exc, started=started, now_utc=now_utc)
        finally:
            heartbeat_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await heartbeat_task

        duration = Decimal(str(round(monotonic() - started, 3)))
        chained_requests = await self._build_dependent_requests(job, outcome)
        try:
            completed_job = await self._sync_repo.complete_job(
                fence=fence,
                duration_seconds=duration,
                result_summary=outcome.result_summary,
                native_run_refs=outcome.native_run_refs,
                watermark_at=outcome.watermark_at,
                is_incremental_success=outcome.is_incremental_success,
                is_complete_reconciliation=outcome.is_complete_reconciliation,
                requested_window=outcome.requested_window,
                completed_window=outcome.completed_window,
                max_observed_fact_date=outcome.max_observed_fact_date,
                state_metadata_patch=outcome.state_metadata_patch,
                chained_jobs=chained_requests,
                now=now_utc,
            )
        except SyncFenceViolationError as exc:
            logger.warning(
                "Sync job #%d (%s:%s) completion rejected by execution fence: %s",
                job.id,
                job.dataset_kind,
                job.target_code,
                sanitize_error_summary(str(exc)),
            )
            return JobProcessingResult(
                disposition="aborted_stale_ownership",
                job_id=job.id,
                dataset_kind=job.dataset_kind,
                target_code=job.target_code,
                mode=job.mode,
                error_code="fence_violation",
                error_summary=sanitize_error_summary(str(exc)),
            )

        raw_chained = completed_job.result_summary.get("chained_job_ids")
        chained_ids: tuple[int, ...] = (
            tuple(x for x in cast(list[object], raw_chained) if isinstance(x, int))
            if isinstance(raw_chained, list)
            else ()
        )
        logger.info(
            "Completed sync job #%d (%s:%s mode=%s) in %ss (chained=%s)",
            job.id,
            job.dataset_kind,
            job.target_code,
            job.mode,
            duration,
            list(chained_ids),
        )
        return JobProcessingResult(
            disposition="succeeded",
            job_id=job.id,
            dataset_kind=job.dataset_kind,
            target_code=job.target_code,
            mode=job.mode,
            chained_job_ids=chained_ids,
        )

    async def _heartbeat_loop(
        self,
        fence: SyncExecutionFence,
        *,
        lease_lost: asyncio.Event,
        exec_task: asyncio.Task[SyncExecutionOutcome],
    ) -> None:
        while not exec_task.done():
            await asyncio.sleep(self._config.heartbeat_seconds)
            if exec_task.done():
                return
            try:
                alive = await self._sync_repo.heartbeat_job(
                    fence=fence,
                    lease_seconds=self._config.lease_seconds,
                )
            except Exception as exc:
                logger.warning(
                    "Heartbeat error for sync job #%d: %s",
                    fence.job_id,
                    sanitize_error_summary(str(exc)),
                )
                continue
            if not alive:
                lease_lost.set()
                exec_task.cancel()
                return

    async def _record_failure(
        self,
        job: SyncJobRecord,
        fence: SyncExecutionFence,
        exc: Exception,
        *,
        started: float,
        now_utc: datetime | None,
    ) -> JobProcessingResult:
        classification = classify_sync_error(
            exc,
            attempt=job.attempt,
            base_delay_seconds=self._config.retry_base_delay_seconds,
            lock_defer_seconds=self._config.lock_defer_seconds,
        )
        duration = Decimal(str(round(monotonic() - started, 3)))
        logger.warning(
            "Sync job #%d (%s:%s mode=%s) failed [%s]: %s",
            job.id,
            job.dataset_kind,
            job.target_code,
            job.mode,
            classification.error_code,
            classification.error_summary,
        )
        try:
            updated = await self._sync_repo.fail_job(
                fence=fence,
                error_code=classification.error_code,
                error_summary=classification.error_summary,
                retryable=classification.retryable,
                retry_delay_seconds=classification.retry_delay_seconds,
                duration_seconds=duration,
                attempt_status=classification.attempt_status,
                now=now_utc,
            )
        except SyncFenceViolationError as fence_exc:
            return JobProcessingResult(
                disposition="aborted_stale_ownership",
                job_id=job.id,
                dataset_kind=job.dataset_kind,
                target_code=job.target_code,
                mode=job.mode,
                error_code="fence_violation",
                error_summary=sanitize_error_summary(str(fence_exc)),
            )

        return JobProcessingResult(
            disposition="retried" if updated.status == "queued" else "failed",
            job_id=job.id,
            dataset_kind=job.dataset_kind,
            target_code=job.target_code,
            mode=job.mode,
            error_code=classification.error_code,
            error_summary=classification.error_summary,
        )

    async def _build_dependent_requests(
        self,
        job: SyncJobRecord,
        outcome: SyncExecutionOutcome,
    ) -> tuple[ChainedJobRequest, ...]:
        """Build explicit success-dependent follow-up requests for atomic commit with parent."""
        requests: list[ChainedJobRequest] = []

        # After successful complete WooCommerce reconciliation -> chain metadata & WPML localization
        if job.dataset_kind == "woocommerce_products" and outcome.is_complete_reconciliation:
            chained_deps: tuple[tuple[SyncDatasetKind, SyncJobMode], ...] = (
                ("woocommerce_metadata", "metadata"),
                ("wpml_localization", "complete"),
            )
            for dep_kind, dep_mode in chained_deps:
                dep_state = await self._sync_repo.get_dataset_state(
                    dataset_kind=dep_kind,
                    target_code=job.source_code,
                )
                if dep_state is not None:
                    requests.append(
                        ChainedJobRequest(
                            dataset_kind=dep_kind,
                            target_code=dep_state.target_code,
                            source_code=job.source_code,
                            mode=dep_mode,
                            params={
                                "chained_from_job_id": job.id,
                                "reason": "after_complete_catalogue_reconciliation",
                            },
                            correlation_id=job.correlation_id or f"job-{job.id}",
                            priority=PRIORITY_COMPLETE_CATALOGUE - 5,
                        )
                    )

        # If metadata sync detected a tax-basis flip -> automatically arrange complete tax reconcile
        if job.dataset_kind == "woocommerce_metadata" and outcome.requires_tax_reconciliation:
            requests.append(
                ChainedJobRequest(
                    dataset_kind="woocommerce_products",
                    target_code=job.source_code,
                    source_code=job.source_code,
                    mode="tax_reconcile",
                    params={
                        "chained_from_job_id": job.id,
                        "reason": "tax_basis_flip_detected_by_metadata_sync",
                    },
                    correlation_id=job.correlation_id or f"job-{job.id}",
                    priority=PRIORITY_TAX_RECONCILE,
                )
            )

        return tuple(requests)

    async def run_once(
        self,
        *,
        run_scheduler: bool = False,
        run_recovery: bool = True,
        now_utc: datetime | None = None,
    ) -> JobProcessingResult:
        """Execute one recovery/schedule check and process at most one ready job."""
        if run_recovery:
            await self.recover_expired_leases(now_utc=now_utc)
        if run_scheduler and self._scheduler is not None and not self._shutdown_requested.is_set():
            await self._scheduler.tick(now_utc=now_utc)
        return await self.process_one_job(now_utc=now_utc)

    async def drain_ready_jobs(
        self,
        *,
        max_jobs: int = 50,
        run_scheduler: bool = False,
        run_recovery: bool = True,
        now_utc: datetime | None = None,
    ) -> tuple[JobProcessingResult, ...]:
        """Drain currently ready queued jobs sequentially up to max_jobs and exit cleanly."""
        if run_recovery:
            await self.recover_expired_leases(now_utc=now_utc)
        if run_scheduler and self._scheduler is not None and not self._shutdown_requested.is_set():
            await self._scheduler.tick(now_utc=now_utc)

        results: list[JobProcessingResult] = []
        for _ in range(max(1, max_jobs)):
            if self._shutdown_requested.is_set():
                break
            res = await self.process_one_job(now_utc=now_utc)
            if res.disposition == "idle":
                break
            results.append(res)
            if res.disposition in ("deferred_lock_conflict", "interrupted"):
                break
        return tuple(results)

    async def run_forever(self, *, run_scheduler: bool = True) -> None:
        """Continuous single-worker loop with periodic recovery, scheduling, and graceful stop."""
        self._started_at = datetime.now(UTC)
        self._runtime_scheduler_enabled = run_scheduler and self._scheduler is not None
        logger.info(
            "Starting PIP sync worker '%s' (lease=%ds heartbeat=%ds runtime_hb=%.1fs "
            "recovery=%ds scheduler=%s)",
            self._config.worker_id,
            self._config.lease_seconds,
            self._config.heartbeat_seconds,
            self._config.runtime_heartbeat_seconds,
            self._config.recovery_sweep_seconds,
            self._runtime_scheduler_enabled,
        )
        await self.emit_runtime_heartbeat(status="idle", now_utc=self._started_at)
        runtime_hb_task = asyncio.create_task(self._runtime_heartbeat_loop())
        last_recovery = 0.0
        last_schedule = 0.0

        try:
            while not self._shutdown_requested.is_set():
                now_mono = monotonic()
                if now_mono - last_recovery >= self._config.recovery_sweep_seconds:
                    try:
                        await self.recover_expired_leases()
                    except Exception as exc:
                        logger.warning(
                            "Expired-lease recovery sweep failed: %s",
                            sanitize_error_summary(str(exc)),
                        )
                    last_recovery = monotonic()

                if (
                    run_scheduler
                    and self._scheduler is not None
                    and not self._shutdown_requested.is_set()
                    and now_mono - last_schedule >= self._config.scheduler_interval_seconds
                ):
                    try:
                        await self._scheduler.tick()
                    except Exception as exc:
                        logger.warning(
                            "Scheduler tick failed: %s",
                            sanitize_error_summary(str(exc)),
                        )
                    last_schedule = monotonic()

                if self._shutdown_requested.is_set():
                    break

                res = await self.process_one_job()
                if res.disposition == "idle":
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(
                            self._shutdown_requested.wait(),
                            timeout=self._config.poll_interval_seconds,
                        )
        finally:
            runtime_hb_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await runtime_hb_task
            try:
                await self._sync_repo.record_worker_shutdown(worker_id=self._config.worker_id)
            except Exception as exc:
                logger.warning(
                    "Failed to record graceful worker shutdown for '%s': %s",
                    self._config.worker_id,
                    sanitize_error_summary(str(exc)),
                )

        logger.info("PIP sync worker '%s' stopped cleanly.", self._config.worker_id)
