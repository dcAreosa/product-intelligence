from datetime import datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel

from product_intelligence.api.dependencies import ObservabilityQueryServiceDep
from product_intelligence.domain.reconciliation import (
    CandidateFilterQuery,
    CandidateStatus,
    MatchCandidateView,
    parse_source_pair,
)

router = APIRouter(prefix="/reconciliation", tags=["reconciliation"])


class MatchCandidateResponse(BaseModel):
    """Read-only match candidate with explainable evidence."""

    id: int
    status: CandidateStatus
    rule_name: str
    confidence_score: Decimal
    evidence: dict[str, object]
    left_id: int
    left_source_code: str
    left_external_id: str
    left_sku: str | None
    left_title: str
    left_canonical_id: int
    right_id: int
    right_source_code: str
    right_external_id: str
    right_sku: str | None
    right_title: str
    right_canonical_id: int
    updated_at: datetime
    left_primary_thumbnail_url: str | None = None
    right_primary_thumbnail_url: str | None = None


class MatchCandidatePageResponse(BaseModel):
    """Paginated match candidates response with exact filtered total."""

    items: list[MatchCandidateResponse]
    total: int
    limit: int
    offset: int
    has_more: bool


class ReconciliationSummaryResponse(BaseModel):
    """Aggregate canonical and candidate counts."""

    total_source_products: int
    total_canonical_products: int
    pending_candidates: int
    accepted_candidates: int
    rejected_candidates: int
    superseded_candidates: int


def _to_candidate_response(c: MatchCandidateView) -> MatchCandidateResponse:
    return MatchCandidateResponse(
        id=c.id,
        status=c.status,
        rule_name=c.rule_name,
        confidence_score=c.confidence_score,
        evidence=c.evidence,
        left_id=c.left_id,
        left_source_code=c.left_source_code,
        left_external_id=c.left_external_id,
        left_sku=c.left_sku,
        left_title=c.left_title,
        left_canonical_id=c.left_canonical_id,
        right_id=c.right_id,
        right_source_code=c.right_source_code,
        right_external_id=c.right_external_id,
        right_sku=c.right_sku,
        right_title=c.right_title,
        right_canonical_id=c.right_canonical_id,
        updated_at=c.updated_at,
        left_primary_thumbnail_url=c.left_primary_thumbnail_url,
        right_primary_thumbnail_url=c.right_primary_thumbnail_url,
    )


def _validate_candidate_query(
    *,
    status: CandidateStatus | None,
    source_pair: str | None,
    left_source_code: str | None,
    right_source_code: str | None,
    rule_name: str | None,
    min_confidence: Decimal | None,
    max_confidence: Decimal | None,
    q: str | None,
    limit: int,
    offset: int,
) -> CandidateFilterQuery:
    if (
        min_confidence is not None
        and max_confidence is not None
        and min_confidence > max_confidence
    ):
        raise HTTPException(
            status_code=422,
            detail="min_confidence cannot exceed max_confidence.",
        )
    if source_pair is not None and parse_source_pair(source_pair) is None:
        raise HTTPException(
            status_code=422,
            detail="source_pair must have the format 'left_source:right_source'.",
        )
    return CandidateFilterQuery(
        status=status,
        left_source_code=left_source_code.strip() if left_source_code else None,
        right_source_code=right_source_code.strip() if right_source_code else None,
        source_pair=source_pair.strip() if source_pair else None,
        rule_name=rule_name.strip() if rule_name else None,
        min_confidence=min_confidence,
        max_confidence=max_confidence,
        search_query=q,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/candidates",
    response_model=list[MatchCandidateResponse],
    summary="List reconciliation match candidates (read-only)",
)
async def list_candidates(
    service: ObservabilityQueryServiceDep,
    response: Response,
    status: CandidateStatus | None = None,
    source_pair: str | None = None,
    left_source_code: str | None = None,
    right_source_code: str | None = None,
    rule_name: str | None = None,
    min_confidence: Annotated[Decimal | None, Query(ge=0.0, le=1.0)] = None,
    max_confidence: Annotated[Decimal | None, Query(ge=0.0, le=1.0)] = None,
    q: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[MatchCandidateResponse]:
    """Return filtered match candidates and their explainable evidence."""
    filter_query = _validate_candidate_query(
        status=status,
        source_pair=source_pair,
        left_source_code=left_source_code,
        right_source_code=right_source_code,
        rule_name=rule_name,
        min_confidence=min_confidence,
        max_confidence=max_confidence,
        q=q,
        limit=limit,
        offset=offset,
    )
    page = await service.list_candidates_page(filter_query)
    response.headers["X-Total-Count"] = str(page.total)
    response.headers["X-Limit"] = str(page.limit)
    response.headers["X-Offset"] = str(page.offset)
    return [_to_candidate_response(c) for c in page.items]


@router.get(
    "/candidates/page",
    response_model=MatchCandidatePageResponse,
    summary="List paginated reconciliation match candidates with total count",
)
async def list_candidates_page(
    service: ObservabilityQueryServiceDep,
    status: CandidateStatus | None = None,
    source_pair: str | None = None,
    left_source_code: str | None = None,
    right_source_code: str | None = None,
    rule_name: str | None = None,
    min_confidence: Annotated[Decimal | None, Query(ge=0.0, le=1.0)] = None,
    max_confidence: Annotated[Decimal | None, Query(ge=0.0, le=1.0)] = None,
    q: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> MatchCandidatePageResponse:
    """Return paginated, filtered match candidates with exact total count."""
    filter_query = _validate_candidate_query(
        status=status,
        source_pair=source_pair,
        left_source_code=left_source_code,
        right_source_code=right_source_code,
        rule_name=rule_name,
        min_confidence=min_confidence,
        max_confidence=max_confidence,
        q=q,
        limit=limit,
        offset=offset,
    )
    page = await service.list_candidates_page(filter_query)
    return MatchCandidatePageResponse(
        items=[_to_candidate_response(c) for c in page.items],
        total=page.total,
        limit=page.limit,
        offset=page.offset,
        has_more=(page.offset + len(page.items)) < page.total,
    )


@router.get(
    "/summary",
    response_model=ReconciliationSummaryResponse,
    summary="Get reconciliation status summary",
)
async def get_reconciliation_summary(
    service: ObservabilityQueryServiceDep,
) -> ReconciliationSummaryResponse:
    """Return aggregate counts of canonical products and candidate states."""
    summary = await service.get_reconciliation_summary()
    return ReconciliationSummaryResponse(
        total_source_products=summary.total_source_products,
        total_canonical_products=summary.total_canonical_products,
        pending_candidates=summary.pending_candidates,
        accepted_candidates=summary.accepted_candidates,
        rejected_candidates=summary.rejected_candidates,
        superseded_candidates=summary.superseded_candidates,
    )
