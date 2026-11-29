from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel

from product_intelligence.api.dependencies import ObservabilityQueryServiceDep
from product_intelligence.domain.products import IngestionStatus

router = APIRouter(prefix="/ingestion", tags=["ingestion"])


class IngestionRunResponse(BaseModel):
    """Read-only ingestion run telemetry."""

    id: int
    source_code: str
    source_name: str
    fixture_name: str
    status: IngestionStatus
    records_total: int
    records_created: int
    records_updated: int
    records_unchanged: int
    records_rejected: int
    error_summary: str | None
    started_at: datetime
    finished_at: datetime | None


class SourceOverviewResponse(BaseModel):
    """Read-only source system summary."""

    code: str
    name: str
    source_type: str
    product_count: int
    run_count: int
    last_run_status: IngestionStatus | None
    last_run_at: datetime | None


@router.get(
    "/runs",
    response_model=list[IngestionRunResponse],
    summary="List historical ingestion runs",
)
async def list_ingestion_runs(
    service: ObservabilityQueryServiceDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> list[IngestionRunResponse]:
    """Return recent ingestion runs ordered newest first."""
    runs = await service.list_ingestion_runs(limit=limit)
    return [
        IngestionRunResponse(
            id=r.id,
            source_code=r.source_code,
            source_name=r.source_name,
            fixture_name=r.fixture_name,
            status=r.status,
            records_total=r.records_total,
            records_created=r.records_created,
            records_updated=r.records_updated,
            records_unchanged=r.records_unchanged,
            records_rejected=r.records_rejected,
            error_summary=r.error_summary,
            started_at=r.started_at,
            finished_at=r.finished_at,
        )
        for r in runs
    ]


@router.get(
    "/sources",
    response_model=list[SourceOverviewResponse],
    summary="List registered source systems and ingestion counts",
)
async def list_sources_overview(
    service: ObservabilityQueryServiceDep,
) -> list[SourceOverviewResponse]:
    """Return all registered source systems with product and run counts."""
    sources = await service.list_sources_overview()
    return [
        SourceOverviewResponse(
            code=s.code,
            name=s.name,
            source_type=s.source_type,
            product_count=s.product_count,
            run_count=s.run_count,
            last_run_status=s.last_run_status,
            last_run_at=s.last_run_at,
        )
        for s in sources
    ]
