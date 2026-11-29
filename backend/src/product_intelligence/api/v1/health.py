from typing import Literal

from fastapi import APIRouter, Response, status
from pydantic import BaseModel

from product_intelligence.api.dependencies import AppSettings, HealthServiceDep

router = APIRouter(prefix="/health", tags=["health"])


class LivenessResponse(BaseModel):
    """Response schema for liveness checks."""

    status: Literal["ok"]
    service: str
    environment: str


class ReadinessResponse(BaseModel):
    """Response schema for readiness checks."""

    status: Literal["ok", "degraded"]
    database: Literal["ok", "unavailable"]
    detail: str


@router.get(
    "/live",
    response_model=LivenessResponse,
    status_code=status.HTTP_200_OK,
    summary="Liveness probe",
)
async def liveness(
    settings: AppSettings,
    health_service: HealthServiceDep,
) -> LivenessResponse:
    """Return 200 OK when the API process is alive."""
    report = health_service.check_liveness()
    return LivenessResponse(
        status=report.status,
        service=settings.app_name,
        environment=settings.app_env,
    )


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    summary="Readiness probe",
)
async def readiness(
    response: Response,
    health_service: HealthServiceDep,
) -> ReadinessResponse:
    """Verify database connectivity and return 200 OK or 503 Service Unavailable."""
    report = await health_service.check_readiness()
    if not report.database_ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadinessResponse(
        status=report.status,
        database="ok" if report.database_ok else "unavailable",
        detail=report.detail,
    )
