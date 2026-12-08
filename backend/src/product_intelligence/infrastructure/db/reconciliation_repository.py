import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import cast

from sqlalchemy import ColumnElement, and_, false, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from product_intelligence.domain.policies import DEFAULT_ANALYTICAL_STATEMENT_TIMEOUT_MS
from product_intelligence.domain.products import IngestionStatus, ProductType
from product_intelligence.domain.reconciliation import (
    CandidateFilterQuery,
    CandidateGenerationReport,
    CandidateProposal,
    CandidateStatus,
    DecisionOutcome,
    DecisionType,
    IngestionRunView,
    MatchCandidatePage,
    MatchCandidateView,
    ObservabilityQueryRepository,
    ProductMatchSnapshot,
    ReconciliationConflictError,
    ReconciliationDecisionFilterQuery,
    ReconciliationDecisionPage,
    ReconciliationDecisionView,
    ReconciliationNotFoundError,
    ReconciliationRepository,
    ReconciliationSummary,
    SourceOverviewView,
    evaluate_product_pair,
    normalize_valid_mpn,
    parse_source_pair,
    validate_canonical_group_merge,
)
from product_intelligence.infrastructure.db.models import (
    CanonicalProductModel,
    IngestionRunModel,
    MatchCandidateModel,
    ReconciliationDecisionModel,
    SourceProductModel,
    SourceSystemModel,
)
from product_intelligence.infrastructure.db.session import open_readonly_session


def _utc_now() -> datetime:
    return datetime.now(UTC)


async def _acquire_reconciliation_lock(session: AsyncSession) -> None:
    """Acquire transaction-scoped advisory lock in dedicated namespace (classid=2)."""
    await session.execute(text("SELECT pg_advisory_xact_lock(2, 1)"))


class SqlAlchemyReconciliationRepository(ReconciliationRepository):
    """SQLAlchemy adapter for deterministic candidate persistence and decisions."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def list_product_snapshots(self) -> Sequence[ProductMatchSnapshot]:
        """Load all source products with source codes ordered by id."""
        async with self._session_factory() as session:
            stmt = (
                select(SourceProductModel, SourceSystemModel.code.label("source_code"))
                .join(
                    SourceSystemModel,
                    SourceProductModel.source_system_id == SourceSystemModel.id,
                )
                .order_by(SourceProductModel.id.asc())
            )
            rows = (await session.execute(stmt)).all()
            return [
                ProductMatchSnapshot(
                    id=row.SourceProductModel.id,
                    source_system_id=row.SourceProductModel.source_system_id,
                    source_code=row.source_code,
                    canonical_product_id=row.SourceProductModel.canonical_product_id,
                    external_id=row.SourceProductModel.external_id,
                    sku=row.SourceProductModel.sku,
                    gtin=row.SourceProductModel.gtin,
                    mpn=row.SourceProductModel.mpn,
                    product_type=cast(ProductType, row.SourceProductModel.product_type),
                    variant_attributes=row.SourceProductModel.variant_attributes,
                    title=row.SourceProductModel.title,
                    category_name=row.SourceProductModel.category_name,
                )
                for row in rows
            ]

    async def upsert_candidates(
        self,
        proposals: Sequence[CandidateProposal],
        *,
        dry_run: bool = False,
    ) -> CandidateGenerationReport:
        """Persist new pending candidates while preserving decisions and retiring stale ones."""
        now = _utc_now()
        created = 0
        updated = 0
        preserved = 0
        superseded = 0

        if dry_run:
            async with self._session_factory() as session:
                existing_rows = (await session.execute(select(MatchCandidateModel))).scalars().all()
                by_pair = {
                    (row.left_source_product_id, row.right_source_product_id): row
                    for row in existing_rows
                }
                proposed_keys: set[tuple[int, int]] = set()
                for proposal in proposals:
                    left_id = min(proposal.left_source_product_id, proposal.right_source_product_id)
                    right_id = max(
                        proposal.left_source_product_id, proposal.right_source_product_id
                    )
                    proposed_keys.add((left_id, right_id))
                    existing = by_pair.get((left_id, right_id))
                    if existing is None:
                        created += 1
                    elif existing.status in ("accepted", "rejected", "superseded"):
                        preserved += 1
                    else:
                        updated += 1
                for row in existing_rows:
                    pair_key = (row.left_source_product_id, row.right_source_product_id)
                    if row.status == "pending" and pair_key not in proposed_keys:
                        superseded += 1
            return CandidateGenerationReport(
                evaluated_pairs=len(proposals),
                created_candidates=created,
                updated_candidates=updated,
                preserved_decisions=preserved,
                superseded_candidates=superseded,
            )

        async with self._session_factory() as session, session.begin():
            await _acquire_reconciliation_lock(session)
            existing_rows = (
                (await session.execute(select(MatchCandidateModel).with_for_update()))
                .scalars()
                .all()
            )
            by_pair: dict[tuple[int, int], MatchCandidateModel] = {
                (row.left_source_product_id, row.right_source_product_id): row
                for row in existing_rows
            }
            proposed_keys: set[tuple[int, int]] = set()

            for proposal in proposals:
                left_id = min(proposal.left_source_product_id, proposal.right_source_product_id)
                right_id = max(proposal.left_source_product_id, proposal.right_source_product_id)
                proposed_keys.add((left_id, right_id))
                existing = by_pair.get((left_id, right_id))
                if existing is None:
                    session.add(
                        MatchCandidateModel(
                            left_source_product_id=left_id,
                            right_source_product_id=right_id,
                            rule_name=proposal.evaluation.rule_name,
                            confidence_score=proposal.evaluation.confidence_score,
                            evidence=dict(proposal.evaluation.evidence),
                            status="pending",
                            created_at=now,
                            updated_at=now,
                        )
                    )
                    created += 1
                    continue

                if existing.status in ("accepted", "rejected", "superseded"):
                    preserved += 1
                    continue

                existing.rule_name = proposal.evaluation.rule_name
                existing.confidence_score = proposal.evaluation.confidence_score
                existing.evidence = dict(proposal.evaluation.evidence)
                existing.status = "pending"
                existing.updated_at = now
                updated += 1

            for row in existing_rows:
                pair_key = (row.left_source_product_id, row.right_source_product_id)
                if row.status == "pending" and pair_key not in proposed_keys:
                    row.status = "superseded"
                    row.updated_at = now
                    superseded += 1

        return CandidateGenerationReport(
            evaluated_pairs=len(proposals),
            created_candidates=created,
            updated_candidates=updated,
            preserved_decisions=preserved,
            superseded_candidates=superseded,
        )

    async def accept_candidate(
        self,
        candidate_id: int,
        *,
        decided_by: str,
        reason: str | None = None,
    ) -> DecisionOutcome:
        """Accept a candidate and atomically merge complete canonical groups."""
        now = _utc_now()
        async with self._session_factory() as session, session.begin():
            await _acquire_reconciliation_lock(session)
            candidate = (
                await session.execute(
                    select(MatchCandidateModel)
                    .where(MatchCandidateModel.id == candidate_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if candidate is None:
                raise ReconciliationNotFoundError(f"Candidate #{candidate_id} not found.")
            if candidate.status == "rejected":
                raise ReconciliationConflictError(
                    f"Candidate #{candidate_id} was rejected and cannot be accepted directly."
                )
            if candidate.status == "superseded":
                raise ReconciliationConflictError(
                    f"Candidate #{candidate_id} is superseded and cannot be accepted."
                )

            ordered_ids = sorted(
                (candidate.left_source_product_id, candidate.right_source_product_id)
            )
            endpoint_rows = (
                (
                    await session.execute(
                        select(SourceProductModel)
                        .where(SourceProductModel.id.in_(ordered_ids))
                        .order_by(SourceProductModel.id.asc())
                        .with_for_update()
                    )
                )
                .scalars()
                .all()
            )
            by_sp_id = {row.id: row for row in endpoint_rows}
            left = by_sp_id.get(candidate.left_source_product_id)
            right = by_sp_id.get(candidate.right_source_product_id)
            if left is None or right is None:
                raise ReconciliationNotFoundError("Candidate references missing source product.")

            if candidate.status == "accepted":
                if left.canonical_product_id == right.canonical_product_id:
                    return DecisionOutcome(
                        decision="accepted",
                        candidate_id=candidate.id,
                        source_product_id=right.id,
                        target_canonical_product_id=left.canonical_product_id,
                        previous_canonical_product_id=left.canonical_product_id,
                    )
                raise ReconciliationConflictError(
                    f"Candidate #{candidate_id} is accepted but products were subsequently split."
                )

            # Re-evaluate candidate freshness against current locked product attributes
            left_snap = ProductMatchSnapshot(
                id=left.id,
                source_system_id=left.source_system_id,
                source_code=str(left.source_system_id),
                canonical_product_id=left.canonical_product_id,
                external_id=left.external_id,
                sku=left.sku,
                gtin=left.gtin,
                mpn=left.mpn,
                product_type=cast(ProductType, left.product_type),
                variant_attributes=left.variant_attributes,
                title=left.title,
                category_name=left.category_name,
            )
            right_snap = ProductMatchSnapshot(
                id=right.id,
                source_system_id=right.source_system_id,
                source_code=str(right.source_system_id),
                canonical_product_id=right.canonical_product_id,
                external_id=right.external_id,
                sku=right.sku,
                gtin=right.gtin,
                mpn=right.mpn,
                product_type=cast(ProductType, right.product_type),
                variant_attributes=right.variant_attributes,
                title=right.title,
                category_name=right.category_name,
            )
            left_valid_mpn = normalize_valid_mpn(left.mpn)
            right_valid_mpn = normalize_valid_mpn(right.mpn)
            non_unique_mpn_keys: set[tuple[int, str, tuple[tuple[str, str], ...] | None]] = set()
            if (
                left_valid_mpn
                and right_valid_mpn
                and left_valid_mpn.lower() == right_valid_mpn.lower()
                and left.variant_attributes == right.variant_attributes
            ):
                mpn_siblings = (
                    await session.execute(
                        select(
                            SourceProductModel.source_system_id,
                            SourceProductModel.variant_attributes,
                        ).where(
                            SourceProductModel.source_system_id.in_(
                                [left.source_system_id, right.source_system_id]
                            ),
                            func.lower(func.trim(SourceProductModel.mpn)) == left_valid_mpn.lower(),
                        )
                    )
                ).all()
                counts: dict[tuple[int, str, tuple[tuple[str, str], ...] | None], int] = {}
                for src_id, vattrs in mpn_siblings:
                    vkey = tuple(sorted(vattrs.items())) if vattrs is not None else None
                    mkey = (int(src_id), left_valid_mpn.lower(), vkey)
                    counts[mkey] = counts.get(mkey, 0) + 1
                non_unique_mpn_keys = {k for k, cnt in counts.items() if cnt > 1}

            current_eval = evaluate_product_pair(
                left_snap,
                right_snap,
                non_unique_mpn_keys=frozenset(non_unique_mpn_keys),
            )
            if current_eval is None:
                raise ReconciliationConflictError(
                    f"Candidate #{candidate_id} matching evidence is stale against current "
                    "product attributes; run reconcile-candidates to refresh."
                )
            candidate.rule_name = current_eval.rule_name
            candidate.confidence_score = current_eval.confidence_score
            candidate.evidence = dict(current_eval.evidence)

            if left.canonical_product_id == right.canonical_product_id:
                target_canonical_id = left.canonical_product_id
                previous_canonical_id = left.canonical_product_id
                losing_primary_id = right.id
            else:
                target_canonical_id = min(left.canonical_product_id, right.canonical_product_id)
                previous_canonical_id = max(left.canonical_product_id, right.canonical_product_id)
                losing_primary_id = (
                    left.id if left.canonical_product_id == previous_canonical_id else right.id
                )

                group_rows = (
                    await session.execute(
                        select(SourceProductModel, SourceSystemModel.code.label("source_code"))
                        .join(
                            SourceSystemModel,
                            SourceProductModel.source_system_id == SourceSystemModel.id,
                        )
                        .where(
                            SourceProductModel.canonical_product_id.in_(
                                [target_canonical_id, previous_canonical_id]
                            )
                        )
                        .order_by(SourceProductModel.id.asc())
                        .with_for_update(of=SourceProductModel)
                    )
                ).all()

                target_group: list[ProductMatchSnapshot] = []
                losing_group: list[ProductMatchSnapshot] = []
                losing_models: list[SourceProductModel] = []
                group_member_ids: list[int] = []

                for row in group_rows:
                    sp = row.SourceProductModel
                    group_member_ids.append(sp.id)
                    snap = ProductMatchSnapshot(
                        id=sp.id,
                        source_system_id=sp.source_system_id,
                        source_code=row.source_code,
                        canonical_product_id=sp.canonical_product_id,
                        external_id=sp.external_id,
                        sku=sp.sku,
                        gtin=sp.gtin,
                        mpn=sp.mpn,
                        product_type=cast(ProductType, sp.product_type),
                        variant_attributes=sp.variant_attributes,
                        title=sp.title,
                        category_name=sp.category_name,
                    )
                    if sp.canonical_product_id == target_canonical_id:
                        target_group.append(snap)
                    else:
                        losing_group.append(snap)
                        losing_models.append(sp)

                rejected_rows = (
                    (
                        await session.execute(
                            select(MatchCandidateModel).where(
                                MatchCandidateModel.status == "rejected",
                                or_(
                                    MatchCandidateModel.left_source_product_id.in_(
                                        group_member_ids
                                    ),
                                    MatchCandidateModel.right_source_product_id.in_(
                                        group_member_ids
                                    ),
                                ),
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                rejected_pairs: set[frozenset[int]] = {
                    frozenset({r.left_source_product_id, r.right_source_product_id})
                    for r in rejected_rows
                }

                conflict = validate_canonical_group_merge(
                    target_group,
                    losing_group,
                    rejected_pairs,
                )
                if conflict is not None:
                    raise ReconciliationConflictError(conflict)

                for losing_sp in losing_models:
                    losing_sp.canonical_product_id = target_canonical_id

            candidate.status = "accepted"
            candidate.updated_at = now

            session.add(
                ReconciliationDecisionModel(
                    candidate_id=candidate.id,
                    source_product_id=losing_primary_id,
                    target_canonical_product_id=target_canonical_id,
                    previous_canonical_product_id=previous_canonical_id,
                    decision="accepted",
                    reason=reason,
                    decided_by=decided_by,
                    decided_at=now,
                )
            )

            return DecisionOutcome(
                decision="accepted",
                candidate_id=candidate.id,
                source_product_id=losing_primary_id,
                target_canonical_product_id=target_canonical_id,
                previous_canonical_product_id=previous_canonical_id,
            )

    async def reject_candidate(
        self,
        candidate_id: int,
        *,
        decided_by: str,
        reason: str | None = None,
    ) -> DecisionOutcome:
        """Reject a candidate and record the decision idempotently."""
        now = _utc_now()
        async with self._session_factory() as session, session.begin():
            await _acquire_reconciliation_lock(session)
            candidate = (
                await session.execute(
                    select(MatchCandidateModel)
                    .where(MatchCandidateModel.id == candidate_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if candidate is None:
                raise ReconciliationNotFoundError(f"Candidate #{candidate_id} not found.")
            if candidate.status == "accepted":
                raise ReconciliationConflictError(
                    f"Candidate #{candidate_id} is already accepted; use split-product to detach."
                )
            if candidate.status == "superseded":
                raise ReconciliationConflictError(
                    f"Candidate #{candidate_id} is superseded and cannot be rejected."
                )
            if candidate.status == "rejected":
                return DecisionOutcome(
                    decision="rejected",
                    candidate_id=candidate.id,
                    source_product_id=candidate.right_source_product_id,
                    target_canonical_product_id=None,
                    previous_canonical_product_id=None,
                )

            candidate.status = "rejected"
            candidate.updated_at = now

            session.add(
                ReconciliationDecisionModel(
                    candidate_id=candidate.id,
                    source_product_id=candidate.right_source_product_id,
                    target_canonical_product_id=None,
                    previous_canonical_product_id=None,
                    decision="rejected",
                    reason=reason,
                    decided_by=decided_by,
                    decided_at=now,
                )
            )

            return DecisionOutcome(
                decision="rejected",
                candidate_id=candidate.id,
                source_product_id=candidate.right_source_product_id,
                target_canonical_product_id=None,
                previous_canonical_product_id=None,
            )

    async def split_product(
        self,
        source_product_id: int,
        *,
        decided_by: str,
        reason: str | None = None,
    ) -> DecisionOutcome:
        """Detach a source product onto a fresh canonical product without deleting it."""
        now = _utc_now()
        async with self._session_factory() as session, session.begin():
            await _acquire_reconciliation_lock(session)
            product = (
                await session.execute(
                    select(SourceProductModel)
                    .where(SourceProductModel.id == source_product_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if product is None:
                raise ReconciliationNotFoundError(f"Source product #{source_product_id} not found.")

            previous_canonical_id = product.canonical_product_id
            new_canonical = CanonicalProductModel(
                canonical_slug=f"cp-{uuid.uuid4().hex[:12]}",
                title=product.title,
                created_at=now,
                updated_at=now,
            )
            session.add(new_canonical)
            await session.flush()

            product.canonical_product_id = new_canonical.id

            accepted_candidates = (
                (
                    await session.execute(
                        select(MatchCandidateModel)
                        .where(
                            MatchCandidateModel.status == "accepted",
                            or_(
                                MatchCandidateModel.left_source_product_id == source_product_id,
                                MatchCandidateModel.right_source_product_id == source_product_id,
                            ),
                        )
                        .with_for_update()
                    )
                )
                .scalars()
                .all()
            )
            for candidate in accepted_candidates:
                candidate.status = "superseded"
                candidate.updated_at = now

            session.add(
                ReconciliationDecisionModel(
                    candidate_id=None,
                    source_product_id=product.id,
                    target_canonical_product_id=new_canonical.id,
                    previous_canonical_product_id=previous_canonical_id,
                    decision="reassigned",
                    reason=reason,
                    decided_by=decided_by,
                    decided_at=now,
                )
            )

            return DecisionOutcome(
                decision="reassigned",
                candidate_id=None,
                source_product_id=product.id,
                target_canonical_product_id=new_canonical.id,
                previous_canonical_product_id=previous_canonical_id,
            )


class SqlAlchemyObservabilityQueryRepository(ObservabilityQueryRepository):
    """Read-only SQLAlchemy queries for ingestion history, sources, and candidates."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        statement_timeout_ms: int | None = DEFAULT_ANALYTICAL_STATEMENT_TIMEOUT_MS,
    ) -> None:
        self._session_factory = session_factory
        self._statement_timeout_ms = statement_timeout_ms

    async def list_ingestion_runs(
        self,
        *,
        limit: int = 25,
        allowed_source_codes: Sequence[str] | None = None,
    ) -> Sequence[IngestionRunView]:
        if allowed_source_codes is not None and not allowed_source_codes:
            return []
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            stmt = (
                select(
                    IngestionRunModel,
                    SourceSystemModel.code.label("source_code"),
                    SourceSystemModel.name.label("source_name"),
                )
                .join(
                    SourceSystemModel,
                    IngestionRunModel.source_system_id == SourceSystemModel.id,
                )
                .order_by(IngestionRunModel.started_at.desc(), IngestionRunModel.id.desc())
                .limit(limit)
            )
            if allowed_source_codes is not None:
                stmt = stmt.where(SourceSystemModel.code.in_(list(allowed_source_codes)))
            rows = (await session.execute(stmt)).all()
            return [
                IngestionRunView(
                    id=row.IngestionRunModel.id,
                    source_code=row.source_code,
                    source_name=row.source_name,
                    fixture_name=row.IngestionRunModel.fixture_name,
                    status=cast(IngestionStatus, row.IngestionRunModel.status),
                    records_total=row.IngestionRunModel.records_total,
                    records_created=row.IngestionRunModel.records_created,
                    records_updated=row.IngestionRunModel.records_updated,
                    records_unchanged=row.IngestionRunModel.records_unchanged,
                    records_rejected=row.IngestionRunModel.records_rejected,
                    error_summary=row.IngestionRunModel.error_summary,
                    started_at=row.IngestionRunModel.started_at,
                    finished_at=row.IngestionRunModel.finished_at,
                )
                for row in rows
            ]

    async def list_sources_overview(
        self,
        *,
        allowed_source_codes: Sequence[str] | None = None,
    ) -> Sequence[SourceOverviewView]:
        if allowed_source_codes is not None and not allowed_source_codes:
            return []
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            sources_stmt = select(SourceSystemModel).order_by(SourceSystemModel.name.asc())
            if allowed_source_codes is not None:
                sources_stmt = sources_stmt.where(
                    SourceSystemModel.code.in_(list(allowed_source_codes))
                )
            sources = (await session.execute(sources_stmt)).scalars().all()
            product_counts: dict[int, int] = {
                int(row[0]): int(row[1])
                for row in (
                    await session.execute(
                        select(
                            SourceProductModel.source_system_id,
                            func.count(SourceProductModel.id),
                        ).group_by(SourceProductModel.source_system_id)
                    )
                ).all()
            }
            run_counts: dict[int, int] = {
                int(row[0]): int(row[1])
                for row in (
                    await session.execute(
                        select(
                            IngestionRunModel.source_system_id,
                            func.count(IngestionRunModel.id),
                        ).group_by(IngestionRunModel.source_system_id)
                    )
                ).all()
            }
            latest_runs = (
                (
                    await session.execute(
                        select(IngestionRunModel)
                        .distinct(IngestionRunModel.source_system_id)
                        .order_by(
                            IngestionRunModel.source_system_id.asc(),
                            IngestionRunModel.started_at.desc(),
                            IngestionRunModel.id.desc(),
                        )
                    )
                )
                .scalars()
                .all()
            )
            latest_run_by_source: dict[int, IngestionRunModel] = {
                r.source_system_id: r for r in latest_runs
            }

            result: list[SourceOverviewView] = []
            for src in sources:
                last_run = latest_run_by_source.get(src.id)
                result.append(
                    SourceOverviewView(
                        code=src.code,
                        name=src.name,
                        source_type=src.source_type,
                        product_count=int(product_counts.get(src.id, 0)),
                        run_count=int(run_counts.get(src.id, 0)),
                        last_run_status=(
                            cast(IngestionStatus, last_run.status) if last_run else None
                        ),
                        last_run_at=last_run.started_at if last_run else None,
                    )
                )
            return result

    async def list_candidates(
        self,
        *,
        status: CandidateStatus | None = None,
        limit: int = 50,
    ) -> Sequence[MatchCandidateView]:
        page = await self.list_candidates_page(
            CandidateFilterQuery(status=status, limit=limit, offset=0)
        )
        return page.items

    async def list_candidates_page(
        self,
        query: CandidateFilterQuery,
    ) -> MatchCandidatePage:
        """Query filtered, paginated candidates directly in PostgreSQL."""
        if query.allowed_source_codes is not None and not query.allowed_source_codes:
            return MatchCandidatePage(
                items=(),
                total=0,
                limit=query.limit,
                offset=query.offset,
            )
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            left_prod = aliased(SourceProductModel)
            right_prod = aliased(SourceProductModel)
            left_src = aliased(SourceSystemModel)
            right_src = aliased(SourceSystemModel)

            filters: list[ColumnElement[bool]] = []
            if query.allowed_source_codes is not None:
                allowed_list = list(query.allowed_source_codes)
                filters.append(left_src.code.in_(allowed_list))
                filters.append(right_src.code.in_(allowed_list))
            if query.status is not None:
                filters.append(MatchCandidateModel.status == query.status)
            if query.left_source_code is not None:
                filters.append(left_src.code == query.left_source_code)
            if query.right_source_code is not None:
                filters.append(right_src.code == query.right_source_code)
            if query.source_pair is not None:
                pair_parts = parse_source_pair(query.source_pair)
                if pair_parts is None:
                    filters.append(false())
                else:
                    src_a, src_b = pair_parts
                    filters.append(
                        or_(
                            and_(left_src.code == src_a, right_src.code == src_b),
                            and_(left_src.code == src_b, right_src.code == src_a),
                        )
                    )
            if query.rule_name is not None:
                filters.append(MatchCandidateModel.rule_name == query.rule_name)
            if query.min_confidence is not None:
                filters.append(MatchCandidateModel.confidence_score >= query.min_confidence)
            if query.max_confidence is not None:
                filters.append(MatchCandidateModel.confidence_score <= query.max_confidence)
            if query.search_query is not None and query.search_query.strip():
                term = query.search_query.strip()
                escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                pattern = f"%{escaped}%"
                filters.append(
                    or_(
                        left_prod.sku.ilike(pattern, escape="\\"),
                        right_prod.sku.ilike(pattern, escape="\\"),
                        left_prod.mpn.ilike(pattern, escape="\\"),
                        right_prod.mpn.ilike(pattern, escape="\\"),
                        left_prod.title.ilike(pattern, escape="\\"),
                        right_prod.title.ilike(pattern, escape="\\"),
                        left_prod.external_id.ilike(pattern, escape="\\"),
                        right_prod.external_id.ilike(pattern, escape="\\"),
                    )
                )

            base_from = (
                select(MatchCandidateModel.id)
                .select_from(MatchCandidateModel)
                .join(
                    left_prod,
                    MatchCandidateModel.left_source_product_id == left_prod.id,
                )
                .join(
                    right_prod,
                    MatchCandidateModel.right_source_product_id == right_prod.id,
                )
                .join(left_src, left_prod.source_system_id == left_src.id)
                .join(right_src, right_prod.source_system_id == right_src.id)
            )
            if filters:
                base_from = base_from.where(*filters)

            total = int(
                (
                    await session.execute(select(func.count()).select_from(base_from.subquery()))
                ).scalar_one()
            )

            items_stmt = (
                select(
                    MatchCandidateModel,
                    left_prod,
                    right_prod,
                    left_src.code.label("left_source_code"),
                    right_src.code.label("right_source_code"),
                )
                .join(
                    left_prod,
                    MatchCandidateModel.left_source_product_id == left_prod.id,
                )
                .join(
                    right_prod,
                    MatchCandidateModel.right_source_product_id == right_prod.id,
                )
                .join(left_src, left_prod.source_system_id == left_src.id)
                .join(right_src, right_prod.source_system_id == right_src.id)
            )
            if filters:
                items_stmt = items_stmt.where(*filters)

            items_stmt = (
                items_stmt.order_by(
                    MatchCandidateModel.confidence_score.desc(),
                    MatchCandidateModel.id.asc(),
                )
                .limit(query.limit)
                .offset(query.offset)
            )

            rows = (await session.execute(items_stmt)).all()
            items = tuple(
                MatchCandidateView(
                    id=row[0].id,
                    status=cast(CandidateStatus, row[0].status),
                    rule_name=row[0].rule_name,
                    confidence_score=row[0].confidence_score,
                    evidence=dict(row[0].evidence),
                    left_id=row[1].id,
                    left_source_code=row.left_source_code,
                    left_external_id=row[1].external_id,
                    left_sku=row[1].sku,
                    left_title=row[1].title,
                    left_canonical_id=row[1].canonical_product_id,
                    right_id=row[2].id,
                    right_source_code=row.right_source_code,
                    right_external_id=row[2].external_id,
                    right_sku=row[2].sku,
                    right_title=row[2].title,
                    right_canonical_id=row[2].canonical_product_id,
                    updated_at=row[0].updated_at,
                    left_primary_thumbnail_url=row[1].primary_thumbnail_url,
                    right_primary_thumbnail_url=row[2].primary_thumbnail_url,
                )
                for row in rows
            )
            return MatchCandidatePage(
                items=items,
                total=total,
                limit=query.limit,
                offset=query.offset,
            )

    async def get_reconciliation_summary(
        self,
        *,
        allowed_source_codes: Sequence[str] | None = None,
    ) -> ReconciliationSummary:
        if allowed_source_codes is not None and not allowed_source_codes:
            return ReconciliationSummary(
                total_source_products=0,
                total_canonical_products=0,
                pending_candidates=0,
                accepted_candidates=0,
                rejected_candidates=0,
                superseded_candidates=0,
            )
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            sp_stmt = select(func.count(SourceProductModel.id))
            cp_stmt = select(func.count(func.distinct(SourceProductModel.canonical_product_id)))
            left_prod = aliased(SourceProductModel)
            right_prod = aliased(SourceProductModel)
            left_src = aliased(SourceSystemModel)
            right_src = aliased(SourceSystemModel)
            mc_stmt = select(
                MatchCandidateModel.status,
                func.count(MatchCandidateModel.id),
            ).group_by(MatchCandidateModel.status)

            if allowed_source_codes is not None:
                allowed_list = list(allowed_source_codes)
                sp_stmt = sp_stmt.join(
                    SourceSystemModel,
                    SourceProductModel.source_system_id == SourceSystemModel.id,
                ).where(SourceSystemModel.code.in_(allowed_list))
                cp_stmt = cp_stmt.join(
                    SourceSystemModel,
                    SourceProductModel.source_system_id == SourceSystemModel.id,
                ).where(SourceSystemModel.code.in_(allowed_list))
                mc_stmt = (
                    mc_stmt.join(
                        left_prod,
                        MatchCandidateModel.left_source_product_id == left_prod.id,
                    )
                    .join(
                        right_prod,
                        MatchCandidateModel.right_source_product_id == right_prod.id,
                    )
                    .join(left_src, left_prod.source_system_id == left_src.id)
                    .join(right_src, right_prod.source_system_id == right_src.id)
                    .where(left_src.code.in_(allowed_list), right_src.code.in_(allowed_list))
                )

            total_source = int((await session.execute(sp_stmt)).scalar_one())
            total_canonical = int((await session.execute(cp_stmt)).scalar_one())
            status_counts: dict[str, int] = {
                str(row[0]): int(row[1]) for row in (await session.execute(mc_stmt)).all()
            }
            return ReconciliationSummary(
                total_source_products=total_source,
                total_canonical_products=total_canonical,
                pending_candidates=int(status_counts.get("pending", 0)),
                accepted_candidates=int(status_counts.get("accepted", 0)),
                rejected_candidates=int(status_counts.get("rejected", 0)),
                superseded_candidates=int(status_counts.get("superseded", 0)),
            )

    async def list_decisions_page(
        self,
        query: ReconciliationDecisionFilterQuery,
    ) -> ReconciliationDecisionPage:
        """Return paginated reconciliation decisions enforcing all-affected-source scope."""
        if query.allowed_source_codes is not None and not query.allowed_source_codes:
            return ReconciliationDecisionPage(
                items=(),
                total=0,
                limit=query.limit,
                offset=query.offset,
            )
        async with open_readonly_session(
            self._session_factory,
            statement_timeout_ms=self._statement_timeout_ms,
        ) as session:
            direct_prod = aliased(SourceProductModel)
            direct_src = aliased(SourceSystemModel)
            left_prod = aliased(SourceProductModel)
            right_prod = aliased(SourceProductModel)
            left_src = aliased(SourceSystemModel)
            right_src = aliased(SourceSystemModel)

            stmt = (
                select(
                    ReconciliationDecisionModel,
                    MatchCandidateModel.rule_name.label("candidate_rule_name"),
                    MatchCandidateModel.status.label("candidate_status"),
                    direct_prod.external_id.label("direct_external_id"),
                    direct_prod.sku.label("direct_sku"),
                    direct_prod.title.label("direct_title"),
                    direct_src.code.label("direct_source_code"),
                    left_src.code.label("left_source_code"),
                    right_src.code.label("right_source_code"),
                )
                .outerjoin(
                    MatchCandidateModel,
                    ReconciliationDecisionModel.candidate_id == MatchCandidateModel.id,
                )
                .outerjoin(
                    left_prod,
                    MatchCandidateModel.left_source_product_id == left_prod.id,
                )
                .outerjoin(left_src, left_prod.source_system_id == left_src.id)
                .outerjoin(
                    right_prod,
                    MatchCandidateModel.right_source_product_id == right_prod.id,
                )
                .outerjoin(right_src, right_prod.source_system_id == right_src.id)
                .outerjoin(
                    direct_prod,
                    ReconciliationDecisionModel.source_product_id == direct_prod.id,
                )
                .outerjoin(direct_src, direct_prod.source_system_id == direct_src.id)
                .order_by(
                    ReconciliationDecisionModel.decided_at.desc(),
                    ReconciliationDecisionModel.id.desc(),
                )
            )
            if query.decision is not None:
                stmt = stmt.where(ReconciliationDecisionModel.decision == query.decision)

            rows = (await session.execute(stmt)).all()
            if not rows:
                return ReconciliationDecisionPage(
                    items=(),
                    total=0,
                    limit=query.limit,
                    offset=query.offset,
                )

            canonical_ids: set[int] = set()
            for row in rows:
                dec = row[0]
                if dec.target_canonical_product_id is not None:
                    canonical_ids.add(int(dec.target_canonical_product_id))
                if dec.previous_canonical_product_id is not None:
                    canonical_ids.add(int(dec.previous_canonical_product_id))

            sources_by_canonical: dict[int, set[str]] = {}
            if canonical_ids:
                cp_rows = (
                    await session.execute(
                        select(
                            SourceProductModel.canonical_product_id,
                            SourceSystemModel.code,
                        )
                        .join(
                            SourceSystemModel,
                            SourceProductModel.source_system_id == SourceSystemModel.id,
                        )
                        .where(SourceProductModel.canonical_product_id.in_(list(canonical_ids)))
                    )
                ).all()
                for cid, scode in cp_rows:
                    sources_by_canonical.setdefault(int(cid), set()).add(str(scode))

            allowed_set = (
                frozenset(query.allowed_source_codes)
                if query.allowed_source_codes is not None
                else None
            )

            authorized_views: list[ReconciliationDecisionView] = []
            for row in rows:
                dec = row[0]
                affected: set[str] = set()
                if row.direct_source_code:
                    affected.add(str(row.direct_source_code))
                if row.left_source_code:
                    affected.add(str(row.left_source_code))
                if row.right_source_code:
                    affected.add(str(row.right_source_code))
                if dec.target_canonical_product_id is not None:
                    affected.update(
                        sources_by_canonical.get(int(dec.target_canonical_product_id), ())
                    )
                if dec.previous_canonical_product_id is not None:
                    affected.update(
                        sources_by_canonical.get(int(dec.previous_canonical_product_id), ())
                    )

                if allowed_set is not None and (not affected or not affected.issubset(allowed_set)):
                    continue
                if query.source_code is not None and query.source_code not in affected:
                    continue

                authorized_views.append(
                    ReconciliationDecisionView(
                        id=dec.id,
                        decision=cast(DecisionType, dec.decision),
                        decided_by=dec.decided_by,
                        decided_at=dec.decided_at,
                        reason=dec.reason,
                        candidate_id=dec.candidate_id,
                        candidate_rule_name=(
                            str(row.candidate_rule_name)
                            if row.candidate_rule_name is not None
                            else None
                        ),
                        candidate_status=(
                            cast(CandidateStatus, row.candidate_status)
                            if row.candidate_status is not None
                            else None
                        ),
                        source_product_id=dec.source_product_id,
                        source_code=(
                            str(row.direct_source_code)
                            if row.direct_source_code is not None
                            else None
                        ),
                        source_external_id=(
                            str(row.direct_external_id)
                            if row.direct_external_id is not None
                            else None
                        ),
                        source_sku=(str(row.direct_sku) if row.direct_sku is not None else None),
                        source_title=(
                            str(row.direct_title) if row.direct_title is not None else None
                        ),
                        affected_source_codes=tuple(sorted(affected)),
                        target_canonical_product_id=dec.target_canonical_product_id,
                        previous_canonical_product_id=dec.previous_canonical_product_id,
                    )
                )

            total = len(authorized_views)
            sliced = tuple(authorized_views[query.offset : query.offset + query.limit])
            return ReconciliationDecisionPage(
                items=sliced,
                total=total,
                limit=query.limit,
                offset=query.offset,
            )
