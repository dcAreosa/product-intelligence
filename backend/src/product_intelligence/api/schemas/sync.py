"""Pydantic wire schemas for operational synchronization status, job history, and triggers."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from product_intelligence.application.sync_operations import (
    DatasetConfigurationStatus,
    DatasetExecutionActivity,
    DatasetExecutionHealth,
    DatasetHealthSummaryStatus,
    DatasetScheduleMode,
    ManualSyncMode,
    OverallSyncStatus,
    TriggerOutcomeKind,
)
from product_intelligence.domain.sync import (
    SyncAttemptStatus,
    SyncDatasetKind,
    SyncJobMode,
    SyncJobStatus,
    SyncTriggerKind,
    SyncWorkerObservabilityStatus,
)


class SyncDateIntervalResponse(BaseModel):
    start: date
    end: date


class SyncNativeRunRefResponse(BaseModel):
    table: str
    run_id: int
    report_type: str | None = None


class SyncCuratedJobSummaryResponse(BaseModel):
    requested_date_start: date | None = None
    requested_date_end: date | None = None
    report_type: str | None = None
    fetched_count: int | None = None
    imported_count: int | None = None
    created_count: int | None = None
    updated_count: int | None = None
    unchanged_count: int | None = None
    deactivated_count: int | None = None
    chained_job_ids: list[int] = Field(default_factory=list[int])
    price_tax_basis: str | None = None


class SyncJobItemResponse(BaseModel):
    job_id: int
    dataset_kind: SyncDatasetKind
    target_code: str
    source_code: str
    mode: SyncJobMode
    trigger_kind: SyncTriggerKind
    triggered_by_principal_id: str | None = None
    correlation_id: str | None = None
    status: SyncJobStatus
    attempt: int
    max_attempts: int
    created_at: datetime
    available_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_seconds: Decimal | None = None
    elapsed_seconds: Decimal | None = None
    error_code: str | None = None
    error_summary: str | None = None
    native_run_refs: list[SyncNativeRunRefResponse] = Field(
        default_factory=list[SyncNativeRunRefResponse]
    )
    summary: SyncCuratedJobSummaryResponse


class SyncWorkerRuntimeResponse(BaseModel):
    status: SyncWorkerObservabilityStatus
    worker_id: str | None = None
    started_at: datetime | None = None
    last_heartbeat_at: datetime | None = None
    stopped_at: datetime | None = None
    scheduler_enabled: bool | None = None
    current_job_id: int | None = None
    app_revision: str | None = None
    stale_after_seconds: int
    heartbeat_age_seconds: int | None = None


class SyncDatasetStatusResponse(BaseModel):
    dataset_kind: SyncDatasetKind
    target_code: str
    source_code: str
    display_label: str
    purpose: str
    configuration_status: DatasetConfigurationStatus
    execution_activity: DatasetExecutionActivity
    execution_health: DatasetExecutionHealth
    special_conditions: list[str] = Field(default_factory=list)
    schedule_enabled: bool
    schedule_timezone: str
    schedule_mode: DatasetScheduleMode
    schedule_summary: str
    next_scheduled_at: datetime | None = None
    next_incremental_at: datetime | None = None
    next_complete_reconciliation_at: datetime | None = None
    depends_on_dataset_kind: SyncDatasetKind | None = None
    dependency_note: str | None = None
    last_attempted_at: datetime | None = None
    last_attempted_status: SyncAttemptStatus | None = None
    last_succeeded_at: datetime | None = None
    consecutive_failures: int
    last_error_code: str | None = None
    last_error_summary: str | None = None
    last_incremental_succeeded_at: datetime | None = None
    last_complete_reconciliation_at: datetime | None = None
    watermark_at: datetime | None = None
    latest_product_observed_at: datetime | None = None
    latest_product_observation_note: str | None = None
    price_tax_basis: str | None = None
    managed_history_start_date: date | None = None
    last_requested_window: SyncDateIntervalResponse | None = None
    last_completed_window: SyncDateIntervalResponse | None = None
    max_observed_fact_date: date | None = None
    derived_coverage_intervals: list[SyncDateIntervalResponse] = Field(
        default_factory=list[SyncDateIntervalResponse]
    )
    ads_campaign_coverage_intervals: list[SyncDateIntervalResponse] = Field(
        default_factory=list[SyncDateIntervalResponse]
    )
    ads_product_coverage_intervals: list[SyncDateIntervalResponse] = Field(
        default_factory=list[SyncDateIntervalResponse]
    )
    reporting_timezone: str | None = None
    coverage_note: str | None = None
    running_job: SyncJobItemResponse | None = None
    queued_job_count: int
    next_queued_job: SyncJobItemResponse | None = None
    supported_manual_modes: list[ManualSyncMode] = Field(default_factory=list[ManualSyncMode])


class SyncStoreGroupResponse(BaseModel):
    source_code: str
    source_name: str
    price_tax_basis: str
    datasets: list[SyncDatasetStatusResponse] = Field(
        default_factory=list[SyncDatasetStatusResponse]
    )


class SyncOperationalStatusResponse(BaseModel):
    server_time: datetime
    can_trigger_sync: bool
    overall_status: OverallSyncStatus
    dataset_health_status: DatasetHealthSummaryStatus
    configured_dataset_count: int
    active_job_count: int
    running_job_count: int
    queued_job_count: int
    attention_dataset_count: int
    worker_runtime: SyncWorkerRuntimeResponse
    stores: list[SyncStoreGroupResponse] = Field(default_factory=list[SyncStoreGroupResponse])


class SyncJobHistoryPageResponse(BaseModel):
    items: list[SyncJobItemResponse] = Field(default_factory=list[SyncJobItemResponse])
    total: int
    page: int
    page_size: int


class SyncTriggerRequest(BaseModel):
    """Strict manual trigger request (no arbitrary dates, backfill, or CLI parameters)."""

    model_config = ConfigDict(extra="forbid")

    dataset_kind: SyncDatasetKind
    target_code: str = Field(min_length=1, max_length=64)
    mode: ManualSyncMode = "default"


class SyncTriggerResponse(BaseModel):
    accepted: Literal[True] = True
    dataset_kind: SyncDatasetKind
    target_code: str
    source_code: str
    outcome: TriggerOutcomeKind
    job: SyncJobItemResponse | None = None
    accepted_jobs: list[SyncJobItemResponse] = Field(default_factory=list[SyncJobItemResponse])
    superseded_job_ids: list[int] = Field(default_factory=list[int])
    parent_job_id: int | None = None
    chained_note: str | None = None
    execution_note: str


class SyncTriggerAllRequest(BaseModel):
    """Strict store-scoped Sync all request."""

    model_config = ConfigDict(extra="forbid")

    source_code: str = Field(min_length=1, max_length=64)


class SyncTriggerAllResponse(BaseModel):
    accepted: Literal[True] = True
    source_code: str
    correlation_id: str
    items: list[SyncTriggerResponse] = Field(default_factory=list[SyncTriggerResponse])
    enqueued_count: int
    reused_count: int
    superseded_count: int
    satisfied_by_parent_count: int
    skipped_count: int
    execution_note: str
