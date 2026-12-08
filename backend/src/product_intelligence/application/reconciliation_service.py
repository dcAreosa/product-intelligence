from collections.abc import Sequence
from dataclasses import replace

from product_intelligence.domain.auth import AnalyticalAuthorizationError, PrincipalContext
from product_intelligence.domain.reconciliation import (
    CandidateFilterQuery,
    CandidateGenerationReport,
    CandidateStatus,
    DecisionOutcome,
    IngestionRunView,
    MatchCandidatePage,
    MatchCandidateView,
    ObservabilityQueryRepository,
    ReconciliationDecisionFilterQuery,
    ReconciliationDecisionPage,
    ReconciliationRepository,
    ReconciliationSummary,
    SourceOverviewView,
    generate_candidate_proposals,
    parse_source_pair,
)


class ReconciliationService:
    """Application service for deterministic candidate generation and resolution."""

    def __init__(self, repository: ReconciliationRepository) -> None:
        self._repository = repository

    async def generate_candidates(
        self,
        *,
        dry_run: bool = False,
    ) -> CandidateGenerationReport:
        """Evaluate blocked cross-source product pairs and persist candidate matches."""
        snapshots = await self._repository.list_product_snapshots()
        proposals, evaluated_pairs = generate_candidate_proposals(snapshots)

        report = await self._repository.upsert_candidates(proposals, dry_run=dry_run)
        return CandidateGenerationReport(
            evaluated_pairs=evaluated_pairs,
            created_candidates=report.created_candidates,
            updated_candidates=report.updated_candidates,
            preserved_decisions=report.preserved_decisions,
            superseded_candidates=report.superseded_candidates,
        )

    async def accept_candidate(
        self,
        candidate_id: int,
        *,
        decided_by: str = "cli_admin",
        reason: str | None = None,
    ) -> DecisionOutcome:
        """Confirm a candidate match and merge canonical product references."""
        return await self._repository.accept_candidate(
            candidate_id,
            decided_by=decided_by,
            reason=reason,
        )

    async def reject_candidate(
        self,
        candidate_id: int,
        *,
        decided_by: str = "cli_admin",
        reason: str | None = None,
    ) -> DecisionOutcome:
        """Reject a candidate match and preserve rejection history."""
        return await self._repository.reject_candidate(
            candidate_id,
            decided_by=decided_by,
            reason=reason,
        )

    async def split_product(
        self,
        source_product_id: int,
        *,
        decided_by: str = "cli_admin",
        reason: str | None = None,
    ) -> DecisionOutcome:
        """Detach a source product into its own canonical product."""
        return await self._repository.split_product(
            source_product_id,
            decided_by=decided_by,
            reason=reason,
        )


class ObservabilityQueryService:
    """Application service for read-only ingestion and reconciliation inspection."""

    def __init__(
        self,
        repository: ObservabilityQueryRepository,
        default_principal: PrincipalContext | None = None,
    ) -> None:
        self._repository = repository
        self._default_principal = default_principal

    def _require_principal(self, principal: PrincipalContext | None) -> PrincipalContext:
        caller = principal if principal is not None else self._default_principal
        if caller is None:
            raise AnalyticalAuthorizationError("Caller PrincipalContext is required.")
        return caller

    @staticmethod
    def _allowed_sources_tuple(caller: PrincipalContext) -> tuple[str, ...] | None:
        if caller.allow_all_scopes:
            return None
        return tuple(sorted(caller.allowed_source_codes))

    async def list_ingestion_runs(
        self,
        *,
        limit: int = 25,
        principal: PrincipalContext | None = None,
    ) -> Sequence[IngestionRunView]:
        """Return recent ingestion runs within caller source scope."""
        caller = self._require_principal(principal)
        return await self._repository.list_ingestion_runs(
            limit=limit,
            allowed_source_codes=self._allowed_sources_tuple(caller),
        )

    async def list_sources_overview(
        self,
        *,
        principal: PrincipalContext | None = None,
    ) -> Sequence[SourceOverviewView]:
        """Return source-system overview records within caller source scope."""
        caller = self._require_principal(principal)
        return await self._repository.list_sources_overview(
            allowed_source_codes=self._allowed_sources_tuple(caller),
        )

    async def list_candidates(
        self,
        *,
        status: CandidateStatus | None = None,
        limit: int = 50,
        principal: PrincipalContext | None = None,
    ) -> Sequence[MatchCandidateView]:
        """Return match candidates within caller source scope."""
        page = await self.list_candidates_page(
            CandidateFilterQuery(status=status, limit=limit, offset=0),
            principal=principal,
        )
        return page.items

    async def list_candidates_page(
        self,
        query: CandidateFilterQuery,
        *,
        principal: PrincipalContext | None = None,
    ) -> MatchCandidatePage:
        """Return SQL-filtered, paginated match candidates constrained by caller scope."""
        caller = self._require_principal(principal)
        if query.left_source_code is not None:
            caller.require_source(query.left_source_code)
        if query.right_source_code is not None:
            caller.require_source(query.right_source_code)
        if query.source_pair is not None:
            pair = parse_source_pair(query.source_pair)
            if pair is not None:
                caller.require_source(pair[0])
                caller.require_source(pair[1])

        allowed = self._allowed_sources_tuple(caller)
        effective_query = query
        if allowed is not None:
            if query.allowed_source_codes is not None:
                allowed = tuple(c for c in query.allowed_source_codes if c in allowed)
            effective_query = replace(query, allowed_source_codes=allowed)
        return await self._repository.list_candidates_page(effective_query)

    async def get_reconciliation_summary(
        self,
        *,
        principal: PrincipalContext | None = None,
    ) -> ReconciliationSummary:
        """Return aggregate reconciliation counts scoped to caller sources."""
        caller = self._require_principal(principal)
        return await self._repository.get_reconciliation_summary(
            allowed_source_codes=self._allowed_sources_tuple(caller),
        )

    async def list_decisions_page(
        self,
        query: ReconciliationDecisionFilterQuery,
        *,
        principal: PrincipalContext | None = None,
    ) -> ReconciliationDecisionPage:
        """Return paginated decisions where caller is authorized for all affected sources."""
        caller = self._require_principal(principal)
        if query.source_code is not None:
            caller.require_source(query.source_code)
        allowed = self._allowed_sources_tuple(caller)
        effective_query = query
        if allowed is not None:
            if query.allowed_source_codes is not None:
                allowed = tuple(c for c in query.allowed_source_codes if c in allowed)
            effective_query = replace(query, allowed_source_codes=allowed)
        return await self._repository.list_decisions_page(effective_query)
