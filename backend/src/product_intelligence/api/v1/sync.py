"""Operational synchronization status, job history, and controlled manual trigger routes."""

from __future__ import annotations

from collections import deque
from threading import Lock
from time import monotonic
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from product_intelligence.api.dependencies import (
    AppSettings,
    get_principal_context,
    get_sync_operations_service,
)
from product_intelligence.api.errors import ApiErrorResponse
from product_intelligence.api.schemas.sync import (
    SyncCuratedJobSummaryResponse,
    SyncDatasetStatusResponse,
    SyncDateIntervalResponse,
    SyncJobHistoryPageResponse,
    SyncJobItemResponse,
    SyncNativeRunRefResponse,
    SyncOperationalStatusResponse,
    SyncStoreGroupResponse,
    SyncTriggerAllRequest,
    SyncTriggerAllResponse,
    SyncTriggerRequest,
    SyncTriggerResponse,
    SyncWorkerRuntimeResponse,
)
from product_intelligence.application.sync_operations import (
    SyncJobView,
    SyncOperationsService,
    SyncTargetNotFoundError,
    SyncTriggerOutcomeView,
)
from product_intelligence.domain.auth import PrincipalContext
from product_intelligence.domain.sync import (
    DateInterval,
    SyncDatasetKind,
    SyncJobStatus,
    SyncValidationError,
)

SYNC_REQUEST_HEADER = "X-PIP-Sync-Request"
SYNC_REQUEST_HEADER_VALUE = "1"

router = APIRouter(prefix="/sync", tags=["sync"])


class _SlidingWindowRateLimiter:
    """In-memory per-process per-principal sliding-window rate limiter (ADR 0012).

    Note: Under multi-worker Uvicorn (WEB_CONCURRENCY > 1), each process maintains its
    own window, making the effective burst ceiling up to `WEB_CONCURRENCY * max_requests`.
    """

    def __init__(self) -> None:
        self._lock = Lock()
        self._events: dict[str, deque[float]] = {}

    def check_and_record(
        self,
        *,
        key: str,
        max_requests: int,
        window_seconds: int,
    ) -> int | None:
        """Return None if allowed, or Retry-After seconds (>=1) if rate-limited."""
        now = monotonic()
        cutoff = now - float(window_seconds)
        with self._lock:
            bucket = self._events.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= max_requests:
                retry_after = max(1, int(window_seconds - (now - bucket[0])) + 1)
                return retry_after
            bucket.append(now)
            return None

    def reset(self) -> None:
        """Clear in-memory rate-limit state (for automated tests)."""
        with self._lock:
            self._events.clear()


sync_trigger_rate_limiter = _SlidingWindowRateLimiter()


def enforce_sync_trigger_browser_guards(
    request: Request,
    principal: Annotated[PrincipalContext, Depends(get_principal_context)],
    settings: AppSettings,
) -> PrincipalContext:
    """Enforce ADR 0012 authorization, Origin/Host/header CSRF guards, and rate limits."""
    # 1. Default-deny principal capability check first
    principal.require_sync_trigger()

    # 2. Strict Host and untrusted X-Forwarded-Host validation
    allowed_hosts = settings.parsed_sync_trigger_allowed_hosts()
    host_header = (request.headers.get("host") or "").strip().lower()
    if not host_header or host_header not in allowed_hosts:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Request Host is not authorized for synchronization triggers.",
        )
    forwarded_host = (request.headers.get("x-forwarded-host") or "").strip().lower()
    if forwarded_host and forwarded_host not in allowed_hosts:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Untrusted X-Forwarded-Host rejected for synchronization triggers.",
        )

    # 3. Require explicit allowed Origin (never rely on Sec-Fetch-Site alone)
    allowed_origins = settings.parsed_sync_trigger_allowed_origins()
    origin_header = (request.headers.get("origin") or "").strip().rstrip("/").lower()
    if not origin_header or origin_header not in allowed_origins:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Explicit allowed Origin header is required for synchronization triggers.",
        )

    # 4. Defense-in-depth Sec-Fetch-Site check (if sent by browser, reject cross-site)
    sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if sec_fetch_site and sec_fetch_site not in ("same-origin", "none"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cross-site browser synchronization trigger rejected.",
        )

    # 5. Require non-simple custom header + JSON content type
    if (request.headers.get(SYNC_REQUEST_HEADER) or "").strip() != SYNC_REQUEST_HEADER_VALUE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Required header '{SYNC_REQUEST_HEADER}: {SYNC_REQUEST_HEADER_VALUE}' missing.",
        )
    content_type = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    if content_type != "application/json":
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Synchronization trigger requests require Content-Type: application/json.",
        )

    # 6. Bounded per-principal sliding-window rate limit
    retry_after = sync_trigger_rate_limiter.check_and_record(
        key=principal.principal_id,
        max_requests=settings.sync_trigger_rate_limit_max_requests,
        window_seconds=settings.sync_trigger_rate_limit_window_seconds,
    )
    if retry_after is not None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many synchronization trigger requests. Please wait before retrying.",
            headers={"Retry-After": str(retry_after)},
        )

    return principal


def _map_interval(iv: DateInterval | None) -> SyncDateIntervalResponse | None:
    if iv is None:
        return None
    return SyncDateIntervalResponse(start=iv.start, end=iv.end)


def _map_job(job: SyncJobView) -> SyncJobItemResponse:
    return SyncJobItemResponse(
        job_id=job.job_id,
        dataset_kind=job.dataset_kind,
        target_code=job.target_code,
        source_code=job.source_code,
        mode=job.mode,
        trigger_kind=job.trigger_kind,
        triggered_by_principal_id=job.triggered_by_principal_id,
        correlation_id=job.correlation_id,
        status=job.status,
        attempt=job.attempt,
        max_attempts=job.max_attempts,
        created_at=job.created_at,
        available_at=job.available_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
        duration_seconds=job.duration_seconds,
        elapsed_seconds=job.elapsed_seconds,
        error_code=job.error_code,
        error_summary=job.error_summary,
        native_run_refs=[
            SyncNativeRunRefResponse(
                table=ref.table,
                run_id=ref.run_id,
                report_type=ref.report_type,
            )
            for ref in job.native_run_refs
        ],
        summary=SyncCuratedJobSummaryResponse(
            requested_date_start=job.summary.requested_date_start,
            requested_date_end=job.summary.requested_date_end,
            report_type=job.summary.report_type,
            fetched_count=job.summary.fetched_count,
            imported_count=job.summary.imported_count,
            created_count=job.summary.created_count,
            updated_count=job.summary.updated_count,
            unchanged_count=job.summary.unchanged_count,
            deactivated_count=job.summary.deactivated_count,
            chained_job_ids=list(job.summary.chained_job_ids),
            price_tax_basis=job.summary.price_tax_basis,
        ),
    )


def _map_trigger_outcome(out: SyncTriggerOutcomeView) -> SyncTriggerResponse:
    return SyncTriggerResponse(
        dataset_kind=out.dataset_kind,
        target_code=out.target_code,
        source_code=out.source_code,
        outcome=out.outcome,
        job=_map_job(out.job) if out.job is not None else None,
        accepted_jobs=[_map_job(j) for j in out.accepted_jobs],
        superseded_job_ids=list(out.superseded_job_ids),
        parent_job_id=out.parent_job_id,
        chained_note=out.chained_note,
        execution_note=out.execution_note,
    )


@router.get(
    "/status",
    response_model=SyncOperationalStatusResponse,
    summary="Read operational synchronization status grouped by authorized store",
)
async def get_sync_status(
    service: Annotated[SyncOperationsService, Depends(get_sync_operations_service)],
    source_code: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
) -> SyncOperationalStatusResponse:
    view = await service.get_operational_status(source_code=source_code)
    wr = view.worker_runtime
    return SyncOperationalStatusResponse(
        server_time=view.server_time,
        can_trigger_sync=view.can_trigger_sync,
        overall_status=view.overall_status,
        dataset_health_status=view.dataset_health_status,
        configured_dataset_count=view.configured_dataset_count,
        active_job_count=view.active_job_count,
        running_job_count=view.running_job_count,
        queued_job_count=view.queued_job_count,
        attention_dataset_count=view.attention_dataset_count,
        worker_runtime=SyncWorkerRuntimeResponse(
            status=wr.status,
            worker_id=wr.worker_id,
            started_at=wr.started_at,
            last_heartbeat_at=wr.last_heartbeat_at,
            stopped_at=wr.stopped_at,
            scheduler_enabled=wr.scheduler_enabled,
            current_job_id=wr.current_job_id,
            app_revision=wr.app_revision,
            stale_after_seconds=wr.stale_after_seconds,
            heartbeat_age_seconds=wr.heartbeat_age_seconds,
        ),
        stores=[
            SyncStoreGroupResponse(
                source_code=store.source_code,
                source_name=store.source_name,
                price_tax_basis=store.price_tax_basis,
                datasets=[
                    SyncDatasetStatusResponse(
                        dataset_kind=ds.dataset_kind,
                        target_code=ds.target_code,
                        source_code=ds.source_code,
                        display_label=ds.display_label,
                        purpose=ds.purpose,
                        configuration_status=ds.configuration_status,
                        execution_activity=ds.execution_activity,
                        execution_health=ds.execution_health,
                        special_conditions=list(ds.special_conditions),
                        schedule_enabled=ds.schedule_enabled,
                        schedule_timezone=ds.schedule_timezone,
                        schedule_mode=ds.schedule_mode,
                        schedule_summary=ds.schedule_summary,
                        next_scheduled_at=ds.next_scheduled_at,
                        next_incremental_at=ds.next_incremental_at,
                        next_complete_reconciliation_at=ds.next_complete_reconciliation_at,
                        depends_on_dataset_kind=ds.depends_on_dataset_kind,
                        dependency_note=ds.dependency_note,
                        last_attempted_at=ds.last_attempted_at,
                        last_attempted_status=ds.last_attempted_status,
                        last_succeeded_at=ds.last_succeeded_at,
                        consecutive_failures=ds.consecutive_failures,
                        last_error_code=ds.last_error_code,
                        last_error_summary=ds.last_error_summary,
                        last_incremental_succeeded_at=ds.last_incremental_succeeded_at,
                        last_complete_reconciliation_at=ds.last_complete_reconciliation_at,
                        watermark_at=ds.watermark_at,
                        latest_product_observed_at=ds.latest_product_observed_at,
                        latest_product_observation_note=ds.latest_product_observation_note,
                        price_tax_basis=ds.price_tax_basis,
                        managed_history_start_date=ds.managed_history_start_date,
                        last_requested_window=_map_interval(ds.last_requested_window),
                        last_completed_window=_map_interval(ds.last_completed_window),
                        max_observed_fact_date=ds.max_observed_fact_date,
                        derived_coverage_intervals=[
                            SyncDateIntervalResponse(start=iv.start, end=iv.end)
                            for iv in ds.derived_coverage_intervals
                        ],
                        ads_campaign_coverage_intervals=[
                            SyncDateIntervalResponse(start=iv.start, end=iv.end)
                            for iv in ds.ads_campaign_coverage_intervals
                        ],
                        ads_product_coverage_intervals=[
                            SyncDateIntervalResponse(start=iv.start, end=iv.end)
                            for iv in ds.ads_product_coverage_intervals
                        ],
                        reporting_timezone=ds.reporting_timezone,
                        coverage_note=ds.coverage_note,
                        running_job=_map_job(ds.running_job) if ds.running_job else None,
                        queued_job_count=ds.queued_job_count,
                        next_queued_job=(
                            _map_job(ds.next_queued_job) if ds.next_queued_job else None
                        ),
                        supported_manual_modes=list(ds.supported_manual_modes),
                    )
                    for ds in store.datasets
                ],
            )
            for store in view.stores
        ],
    )


@router.get(
    "/jobs",
    response_model=SyncJobHistoryPageResponse,
    summary="Read paginated, authorized synchronization execution history",
)
async def list_sync_jobs(
    service: Annotated[SyncOperationsService, Depends(get_sync_operations_service)],
    source_code: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    dataset_kind: Annotated[SyncDatasetKind | None, Query()] = None,
    target_code: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    job_status: Annotated[SyncJobStatus | None, Query(alias="status")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> SyncJobHistoryPageResponse:
    page_view = await service.list_job_history(
        source_code=source_code,
        dataset_kind=dataset_kind,
        target_code=target_code,
        status=job_status,
        page=page,
        page_size=page_size,
    )
    return SyncJobHistoryPageResponse(
        items=[_map_job(item) for item in page_view.items],
        total=page_view.total,
        page=page_view.page,
        page_size=page_view.page_size,
    )


@router.post(
    "/trigger",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=SyncTriggerResponse,
    responses={
        404: {"model": ApiErrorResponse, "description": "Dataset target not configured."},
        415: {"model": ApiErrorResponse, "description": "Content-Type must be application/json."},
        429: {"model": ApiErrorResponse, "description": "Synchronization trigger rate-limited."},
    },
    summary="Enqueue a policy-bounded asynchronous synchronization job for one dataset",
)
async def trigger_dataset_sync(
    request: Request,
    payload: SyncTriggerRequest,
    principal: Annotated[PrincipalContext, Depends(enforce_sync_trigger_browser_guards)],
    service: Annotated[SyncOperationsService, Depends(get_sync_operations_service)],
) -> SyncTriggerResponse:
    corr_id = getattr(request.state, "request_id", None)
    try:
        outcome = await service.trigger_dataset(
            dataset_kind=payload.dataset_kind,
            target_code=payload.target_code,
            mode=payload.mode,
            correlation_id=corr_id if isinstance(corr_id, str) else None,
            principal=principal,
        )
    except SyncTargetNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except SyncValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    return _map_trigger_outcome(outcome)


@router.post(
    "/trigger-all",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=SyncTriggerAllResponse,
    responses={
        404: {"model": ApiErrorResponse, "description": "Store has no configured datasets."},
        415: {"model": ApiErrorResponse, "description": "Content-Type must be application/json."},
        429: {"model": ApiErrorResponse, "description": "Synchronization trigger rate-limited."},
    },
    summary="Enqueue a coherent policy-driven current-store refresh across authorized datasets",
)
async def trigger_store_sync_all(
    request: Request,
    payload: SyncTriggerAllRequest,
    principal: Annotated[PrincipalContext, Depends(enforce_sync_trigger_browser_guards)],
    service: Annotated[SyncOperationsService, Depends(get_sync_operations_service)],
) -> SyncTriggerAllResponse:
    corr_id = getattr(request.state, "request_id", None)
    try:
        outcome = await service.trigger_store_all(
            source_code=payload.source_code,
            correlation_id=corr_id if isinstance(corr_id, str) else None,
            principal=principal,
        )
    except SyncTargetNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except SyncValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    return SyncTriggerAllResponse(
        source_code=outcome.source_code,
        correlation_id=outcome.correlation_id,
        items=[_map_trigger_outcome(it) for it in outcome.items],
        enqueued_count=outcome.enqueued_count,
        reused_count=outcome.reused_count,
        superseded_count=outcome.superseded_count,
        satisfied_by_parent_count=outcome.satisfied_by_parent_count,
        skipped_count=outcome.skipped_count,
        execution_note=outcome.execution_note,
    )
