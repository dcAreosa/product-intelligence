"""Read-only HTTP API endpoint for the bounded Local AI Analyst."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from product_intelligence.api.dependencies import AiAnalystServiceDep, PrincipalContextDep
from product_intelligence.api.errors import ApiErrorResponse
from product_intelligence.domain.ai_analyst import (
    AiAnalystQuestionRequest,
    AiAnalystResult,
    AiCoverageStatus,
    AiExecutionStatus,
    AiMetricStatus,
    AiToolErrorCode,
)
from product_intelligence.domain.gsc import GscValidationError

router = APIRouter(
    prefix="/intelligence/analyst",
    tags=["intelligence"],
    responses={
        503: {
            "model": ApiErrorResponse,
            "description": "Local AI inference runtime is unavailable or returned invalid output.",
        }
    },
)


class AiAnalystQueryRequest(BaseModel):
    """Read-only natural-language analytical question plus trusted scope context."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=2000)
    source_code: str | None = Field(default=None, min_length=1, max_length=64)
    canonical_product_id: int | None = Field(default=None, ge=1)
    gsc_property_code: str | None = Field(default=None, min_length=1, max_length=64)
    ga4_property_code: str | None = Field(default=None, min_length=1, max_length=64)
    ads_account_code: str | None = Field(default=None, min_length=1, max_length=64)
    date_from: date | None = None
    date_to: date | None = None


class AiToolExecutionResponse(BaseModel):
    """Sanitized execution trace entry for one bounded tool call."""

    call_id: str
    tool_name: str
    arguments: dict[str, object]
    status: Literal["ok", "error"]
    error_code: AiToolErrorCode | None = None
    error_message: str | None = None
    payload_bytes: int
    estimated_tokens: int
    duration_ms: float
    compacted: bool = False


class AiSourceProvenanceResponse(BaseModel):
    """Source provenance, timezone, currency, and freshness metadata."""

    source_system: str
    source_code: str
    property_or_account_code: str | None = None
    time_zone: str | None = None
    currency_code: str | None = None
    last_import_at: datetime | None = None
    latest_data_date: date | None = None
    is_synthetic: bool = False
    freshness_note: str | None = None


class AiWindowCoverageResponse(BaseModel):
    """Reporting-window coverage metadata independent of metric validity."""

    source_system: str
    status: AiCoverageStatus
    requested_from: date | None = None
    requested_to: date | None = None
    covered_from: date | None = None
    covered_to: date | None = None
    requested_days: int
    covered_days: int
    uncovered_days: int
    note: str | None = None


class AiSupportingMetricResponse(BaseModel):
    """Evidence-linked metric citation supporting the analyst response."""

    tool_call_id: str
    source_code: str
    metric_id: str
    value: str | float | int | None = None
    unit: str
    status: AiMetricStatus
    coverage_status: AiCoverageStatus | None = None
    canonical_product_id: int | None = None
    currency_code: str | None = None


class AiTokenBudgetUsageResponse(BaseModel):
    """Explicit local estimates and optional provider-reported token usage."""

    evidence_tokens_used: int
    evidence_tokens_limit: int
    prompt_tokens_estimated: int
    prompt_tokens_limit: int
    completion_tokens_limit: int
    context_window_tokens: int
    estimated_prompt_tokens_cumulative: int = 0
    provider_prompt_tokens: int | None = None
    provider_completion_tokens: int | None = None
    provider_cached_prompt_tokens: int | None = None
    provider_reasoning_tokens: int | None = None
    provider_total_tokens: int | None = None
    provider_usage_reported_turns: int = 0
    inference_turns: int = 0


class AiAnalystQueryResponse(BaseModel):
    """Structured, grounded analytical answer with tool trace and caveats."""

    answer: str
    execution_status: AiExecutionStatus
    executed_tools: list[AiToolExecutionResponse]
    sources_consulted: list[AiSourceProvenanceResponse]
    periods_analyzed: list[AiWindowCoverageResponse]
    supporting_metrics: list[AiSupportingMetricResponse]
    quality_warnings: list[str]
    limitations: list[str]
    budget: AiTokenBudgetUsageResponse
    model_id: str | None = None
    provider_name: str | None = None


def _to_response(result: AiAnalystResult) -> AiAnalystQueryResponse:
    return AiAnalystQueryResponse(
        answer=result.answer,
        execution_status=result.execution_status,
        executed_tools=[
            AiToolExecutionResponse(
                call_id=t.call_id,
                tool_name=t.tool_name,
                arguments=dict(t.arguments),
                status=t.status,
                error_code=t.error_code,
                error_message=t.error_message,
                payload_bytes=t.payload_bytes,
                estimated_tokens=t.estimated_tokens,
                duration_ms=t.duration_ms,
                compacted=t.compacted,
            )
            for t in result.executed_tools
        ],
        sources_consulted=[
            AiSourceProvenanceResponse(
                source_system=s.source_system,
                source_code=s.source_code,
                property_or_account_code=s.property_or_account_code,
                time_zone=s.time_zone,
                currency_code=s.currency_code,
                last_import_at=s.last_import_at,
                latest_data_date=s.latest_data_date,
                is_synthetic=s.is_synthetic,
                freshness_note=s.freshness_note,
            )
            for s in result.sources_consulted
        ],
        periods_analyzed=[
            AiWindowCoverageResponse(
                source_system=p.source_system,
                status=p.status,
                requested_from=p.requested_from,
                requested_to=p.requested_to,
                covered_from=p.covered_from,
                covered_to=p.covered_to,
                requested_days=p.requested_days,
                covered_days=p.covered_days,
                uncovered_days=p.uncovered_days,
                note=p.note,
            )
            for p in result.periods_analyzed
        ],
        supporting_metrics=[
            AiSupportingMetricResponse(
                tool_call_id=m.tool_call_id,
                source_code=m.source_code,
                metric_id=m.metric_id,
                value=m.value,
                unit=m.unit,
                status=m.status,
                coverage_status=m.coverage_status,
                canonical_product_id=m.canonical_product_id,
                currency_code=m.currency_code,
            )
            for m in result.supporting_metrics
        ],
        quality_warnings=list(result.quality_warnings),
        limitations=list(result.limitations),
        budget=AiTokenBudgetUsageResponse(
            evidence_tokens_used=result.budget.evidence_tokens_used,
            evidence_tokens_limit=result.budget.evidence_tokens_limit,
            prompt_tokens_estimated=result.budget.prompt_tokens_estimated,
            prompt_tokens_limit=result.budget.prompt_tokens_limit,
            completion_tokens_limit=result.budget.completion_tokens_limit,
            context_window_tokens=result.budget.context_window_tokens,
            estimated_prompt_tokens_cumulative=result.budget.estimated_prompt_tokens_cumulative,
            provider_prompt_tokens=result.budget.provider_prompt_tokens,
            provider_completion_tokens=result.budget.provider_completion_tokens,
            provider_cached_prompt_tokens=result.budget.provider_cached_prompt_tokens,
            provider_reasoning_tokens=result.budget.provider_reasoning_tokens,
            provider_total_tokens=result.budget.provider_total_tokens,
            provider_usage_reported_turns=result.budget.provider_usage_reported_turns,
            inference_turns=result.budget.inference_turns,
        ),
        model_id=result.model_id,
        provider_name=result.provider_name,
    )


@router.post("/query", response_model=AiAnalystQueryResponse)
async def query_ai_analyst(
    payload: AiAnalystQueryRequest,
    service: AiAnalystServiceDep,
    principal: PrincipalContextDep,
) -> AiAnalystQueryResponse:
    """Answer an analytical question using bounded, principal-scoped deterministic tools."""
    req = AiAnalystQuestionRequest(
        question=payload.question,
        source_code=payload.source_code,
        canonical_product_id=payload.canonical_product_id,
        gsc_property_code=payload.gsc_property_code,
        ga4_property_code=payload.ga4_property_code,
        ads_account_code=payload.ads_account_code,
        date_from=payload.date_from,
        date_to=payload.date_to,
    )
    try:
        result = await service.answer_question(request=req, principal=principal)
    except GscValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    return _to_response(result)
