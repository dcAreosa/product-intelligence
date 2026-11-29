import asyncio
import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from product_intelligence.application.product_ingestion import ProductIngestionService
from product_intelligence.application.reconciliation_service import (
    ObservabilityQueryService,
    ReconciliationService,
)
from product_intelligence.cli import main as cli_main
from product_intelligence.domain.auth import PrincipalContext
from product_intelligence.domain.reconciliation import (
    ReconciliationConflictError,
)
from product_intelligence.infrastructure.config import get_settings
from product_intelligence.infrastructure.db.models import (
    CanonicalProductModel,
    IngestionRunModel,
    MatchCandidateModel,
    ReconciliationDecisionModel,
    SourceProductModel,
    SourceSystemModel,
)
from product_intelligence.infrastructure.db.product_repository import (
    SqlAlchemyProductIngestionRepository,
)
from product_intelligence.infrastructure.db.reconciliation_repository import (
    SqlAlchemyObservabilityQueryRepository,
    SqlAlchemyReconciliationRepository,
)
from product_intelligence.infrastructure.db.session import DatabaseManager


@pytest.fixture
async def db_manager() -> AsyncIterator[DatabaseManager]:
    manager = DatabaseManager(get_settings().database_url)
    try:
        yield manager
    finally:
        await manager.dispose()


@pytest.fixture
def three_sources() -> tuple[str, str, str]:
    suffix = uuid.uuid4().hex[:8]
    return f"test_s1_{suffix}", f"test_s2_{suffix}", f"test_s3_{suffix}"


@pytest.fixture(autouse=True)
async def cleanup_sources(
    db_manager: DatabaseManager,
    three_sources: tuple[str, str, str],
) -> AsyncIterator[None]:
    yield
    async with db_manager.session_factory() as session, session.begin():
        sources = (
            (
                await session.execute(
                    select(SourceSystemModel).where(SourceSystemModel.code.in_(three_sources))
                )
            )
            .scalars()
            .all()
        )
        if sources:
            source_ids = [s.id for s in sources]
            product_ids = (
                (
                    await session.execute(
                        select(SourceProductModel.id).where(
                            SourceProductModel.source_system_id.in_(source_ids)
                        )
                    )
                )
                .scalars()
                .all()
            )
            canonical_ids = (
                (
                    await session.execute(
                        select(SourceProductModel.canonical_product_id).where(
                            SourceProductModel.source_system_id.in_(source_ids)
                        )
                    )
                )
                .scalars()
                .all()
            )
            if product_ids:
                await session.execute(
                    delete(ReconciliationDecisionModel).where(
                        ReconciliationDecisionModel.source_product_id.in_(product_ids)
                    )
                )
                await session.execute(
                    delete(MatchCandidateModel).where(
                        MatchCandidateModel.left_source_product_id.in_(product_ids)
                        | MatchCandidateModel.right_source_product_id.in_(product_ids)
                    )
                )
            await session.execute(
                delete(SourceProductModel).where(
                    SourceProductModel.source_system_id.in_(source_ids)
                )
            )
            if canonical_ids:
                await session.execute(
                    delete(CanonicalProductModel).where(CanonicalProductModel.id.in_(canonical_ids))
                )
            await session.execute(
                delete(IngestionRunModel).where(IngestionRunModel.source_system_id.in_(source_ids))
            )
            await session.execute(
                delete(SourceSystemModel).where(SourceSystemModel.id.in_(source_ids))
            )


async def _import_one(
    ingestion: ProductIngestionService,
    *,
    source_code: str,
    external_id: str,
    title: str,
    sku: str | None = None,
    gtin: str | None = None,
    mpn: str | None = None,
    product_type: str = "simple",
    variant_attributes: dict[str, str] | None = None,
    category_name: str | None = "Audio",
    fixture_name: str = "test.json",
) -> None:
    await ingestion.import_payload(
        {
            "source": {"code": source_code, "name": f"Store {source_code}", "source_type": "woo"},
            "products": [
                {
                    "external_id": external_id,
                    "sku": sku,
                    "gtin": gtin,
                    "mpn": mpn,
                    "title": title,
                    "status": "publish",
                    "product_type": product_type,
                    "variant_attributes": variant_attributes,
                    "price_amount": "99.00",
                    "currency": "EUR",
                    "stock_status": "instock",
                    "category_name": category_name,
                }
            ],
        },
        fixture_name=fixture_name,
    )


async def _get_sp(
    db_manager: DatabaseManager,
    source_code: str,
    external_id: str,
) -> SourceProductModel:
    async with db_manager.session_factory() as session:
        return (
            await session.execute(
                select(SourceProductModel)
                .join(SourceSystemModel)
                .where(
                    SourceSystemModel.code == source_code,
                    SourceProductModel.external_id == external_id,
                )
            )
        ).scalar_one()


async def _get_candidate(
    db_manager: DatabaseManager,
    id_a: int,
    id_b: int,
) -> MatchCandidateModel:
    left_id, right_id = min(id_a, id_b), max(id_a, id_b)
    async with db_manager.session_factory() as session:
        return (
            await session.execute(
                select(MatchCandidateModel).where(
                    MatchCandidateModel.left_source_product_id == left_id,
                    MatchCandidateModel.right_source_product_id == right_id,
                )
            )
        ).scalar_one()


@pytest.mark.asyncio
async def test_transitive_merge_and_idempotent_state_transitions(
    db_manager: DatabaseManager,
    three_sources: tuple[str, str, str],
) -> None:
    s1, s2, s3 = three_sources
    ingestion = ProductIngestionService(
        SqlAlchemyProductIngestionRepository(db_manager.session_factory)
    )
    recon = ReconciliationService(SqlAlchemyReconciliationRepository(db_manager.session_factory))

    # A (s1) + B (s2) + C (s3) all represent the same product
    await _import_one(
        ingestion,
        source_code=s1,
        external_id="a1",
        title="Studio Monitor Headphone",
        gtin="4006381333111",
    )
    await _import_one(
        ingestion,
        source_code=s2,
        external_id="b1",
        title="Studio Monitor Headphone",
        gtin="4006381333111",
    )
    await _import_one(
        ingestion,
        source_code=s3,
        external_id="c1",
        title="Studio Monitor Headphone",
        gtin="4006381333111",
    )

    await recon.generate_candidates()
    sp_a = await _get_sp(db_manager, s1, "a1")
    sp_b = await _get_sp(db_manager, s2, "b1")
    sp_c = await _get_sp(db_manager, s3, "c1")

    cand_ab = await _get_candidate(db_manager, sp_a.id, sp_b.id)
    cand_bc = await _get_candidate(db_manager, sp_b.id, sp_c.id)

    # Merge A+B, then accept B+C (where A+B already share canonical_id)
    await recon.accept_candidate(cand_ab.id, decided_by="test", reason="First merge")
    # Repeated accept is idempotent and does not duplicate audit log
    await recon.accept_candidate(cand_ab.id, decided_by="test", reason="Repeated accept")

    await recon.accept_candidate(cand_bc.id, decided_by="test", reason="Transitive merge")

    sp_a_after = await _get_sp(db_manager, s1, "a1")
    sp_b_after = await _get_sp(db_manager, s2, "b1")
    sp_c_after = await _get_sp(db_manager, s3, "c1")
    assert (
        sp_a_after.canonical_product_id
        == sp_b_after.canonical_product_id
        == sp_c_after.canonical_product_id
    )

    async with db_manager.session_factory() as session:
        decisions_ab = (
            (
                await session.execute(
                    select(ReconciliationDecisionModel).where(
                        ReconciliationDecisionModel.candidate_id == cand_ab.id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(decisions_ab) == 1

    # Split C away -> candidate becomes superseded and stays superseded across regeneration/reimport
    await recon.split_product(sp_c.id, decided_by="test", reason="Detach C")
    await recon.generate_candidates()

    cand_bc_after = await _get_candidate(db_manager, sp_b.id, sp_c.id)
    assert cand_bc_after.status == "superseded"

    # Superseded candidate cannot be accepted or rejected
    with pytest.raises(ReconciliationConflictError):
        await recon.accept_candidate(cand_bc_after.id, decided_by="test")
    with pytest.raises(ReconciliationConflictError):
        await recon.reject_candidate(cand_bc_after.id, decided_by="test")

    # Reimport C -> preserves detached canonical_product_id
    sp_c_split = await _get_sp(db_manager, s3, "c1")
    await _import_one(
        ingestion,
        source_code=s3,
        external_id="c1",
        title="Studio Monitor Headphone v2",
        gtin="4006381333111",
        fixture_name="reimport.json",
    )
    sp_c_reimported = await _get_sp(db_manager, s3, "c1")
    assert sp_c_reimported.canonical_product_id == sp_c_split.canonical_product_id
    assert sp_c_reimported.canonical_product_id != sp_a_after.canonical_product_id


@pytest.mark.asyncio
async def test_cluster_conflicts_block_transitive_merges_and_rollback(
    db_manager: DatabaseManager,
    three_sources: tuple[str, str, str],
) -> None:
    s1, s2, s3 = three_sources
    ingestion = ProductIngestionService(
        SqlAlchemyProductIngestionRepository(db_manager.session_factory)
    )
    recon = ReconciliationService(SqlAlchemyReconciliationRepository(db_manager.session_factory))

    # 1. GTIN conflict across transitive merge: A(gtin1) <-> B(no gtin, same MPN) <-> C(gtin2)
    await _import_one(
        ingestion,
        source_code=s1,
        external_id="gtin_a",
        title="DAC Reference",
        gtin="4006381333222",
        mpn="MPN-DAC-1",
    )
    await _import_one(
        ingestion,
        source_code=s2,
        external_id="gtin_b",
        title="DAC Reference",
        gtin=None,
        mpn="MPN-DAC-1",
    )
    await _import_one(
        ingestion,
        source_code=s3,
        external_id="gtin_c",
        title="DAC Reference",
        gtin="4006381333999",
        mpn="MPN-DAC-1",
    )

    # 2. Rejected pair blocking indirect transitive merge (R1<->R3 rejected)
    await _import_one(
        ingestion,
        source_code=s1,
        external_id="r1",
        title="Portable SSD 1TB",
        mpn="SSD-1TB",
    )
    await _import_one(
        ingestion,
        source_code=s2,
        external_id="r2",
        title="Portable SSD 1TB",
        mpn="SSD-1TB",
    )
    await _import_one(
        ingestion,
        source_code=s3,
        external_id="r3",
        title="Portable SSD 1TB",
        mpn="SSD-1TB",
    )

    await recon.generate_candidates()
    sp_ga = await _get_sp(db_manager, s1, "gtin_a")
    sp_gb = await _get_sp(db_manager, s2, "gtin_b")
    sp_gc = await _get_sp(db_manager, s3, "gtin_c")

    await recon.accept_candidate(
        (await _get_candidate(db_manager, sp_ga.id, sp_gb.id)).id,
        decided_by="test",
    )
    cand_bc = await _get_candidate(db_manager, sp_gb.id, sp_gc.id)
    with pytest.raises(ReconciliationConflictError, match="GTIN"):
        await recon.accept_candidate(cand_bc.id, decided_by="test")

    # Verify rollback: cand_bc stays pending and C keeps its own canonical ID
    assert (await _get_candidate(db_manager, sp_gb.id, sp_gc.id)).status == "pending"
    sp_gc_after = await _get_sp(db_manager, s3, "gtin_c")
    assert sp_gc_after.canonical_product_id == sp_gc.canonical_product_id

    # Rejected pair blocks indirect merge
    sp_r1 = await _get_sp(db_manager, s1, "r1")
    sp_r2 = await _get_sp(db_manager, s2, "r2")
    sp_r3 = await _get_sp(db_manager, s3, "r3")

    cand_r1_r3 = await _get_candidate(db_manager, sp_r1.id, sp_r3.id)
    await recon.reject_candidate(cand_r1_r3.id, decided_by="test", reason="Explicitly distinct")
    # Repeated reject is idempotent
    await recon.reject_candidate(cand_r1_r3.id, decided_by="test", reason="Repeated reject")

    await recon.accept_candidate(
        (await _get_candidate(db_manager, sp_r1.id, sp_r2.id)).id,
        decided_by="test",
    )
    with pytest.raises(ReconciliationConflictError, match="rejected"):
        await recon.accept_candidate(
            (await _get_candidate(db_manager, sp_r2.id, sp_r3.id)).id,
            decided_by="test",
        )


@pytest.mark.asyncio
async def test_stale_pending_retirement_concurrency_constraints_and_overview(
    db_manager: DatabaseManager,
    three_sources: tuple[str, str, str],
) -> None:
    s1, s2, _ = three_sources
    ingestion = ProductIngestionService(
        SqlAlchemyProductIngestionRepository(db_manager.session_factory)
    )
    recon = ReconciliationService(SqlAlchemyReconciliationRepository(db_manager.session_factory))
    obs = ObservabilityQueryService(
        SqlAlchemyObservabilityQueryRepository(db_manager.session_factory),
        default_principal=PrincipalContext.full_readonly_for_tests(),
    )

    # Multiple historical runs for s1 -> list_sources_overview returns latest run cleanly
    await _import_one(
        ingestion,
        source_code=s1,
        external_id="p1",
        title="Travel Mug 450ml",
        category_name="Kitchen",
        fixture_name="run_1.json",
    )
    await _import_one(
        ingestion,
        source_code=s1,
        external_id="p1",
        title="Travel Mug 450ml",
        category_name="Kitchen",
        fixture_name="run_2.json",
    )
    await _import_one(
        ingestion,
        source_code=s2,
        external_id="p2",
        title="Travel Mug 450ml",
        category_name="Kitchen",
        fixture_name="run_us.json",
    )

    overview = await obs.list_sources_overview()
    s1_overview = next(item for item in overview if item.code == s1)
    assert s1_overview.run_count == 2
    assert s1_overview.product_count == 1
    assert s1_overview.last_run_status == "succeeded"

    await recon.generate_candidates()
    sp1 = await _get_sp(db_manager, s1, "p1")
    sp2 = await _get_sp(db_manager, s2, "p2")
    cand = await _get_candidate(db_manager, sp1.id, sp2.id)
    assert cand.status == "pending"

    # Update p2 so it no longer matches p1 -> stale pending candidate retires to superseded
    await _import_one(
        ingestion,
        source_code=s2,
        external_id="p2",
        title="Completely Different Product",
        category_name="Electronics",
        fixture_name="run_us_changed.json",
    )
    await recon.generate_candidates()
    retired = await _get_candidate(db_manager, sp1.id, sp2.id)
    assert retired.status == "superseded"

    # Concurrent reconciliation + ingestion + accept/reject race
    await _import_one(
        ingestion,
        source_code=s2,
        external_id="p3",
        title="Travel Mug 450ml",
        category_name="Kitchen",
        fixture_name="run_us_p3.json",
    )
    await asyncio.gather(
        recon.generate_candidates(),
        recon.generate_candidates(),
        _import_one(
            ingestion,
            source_code=s1,
            external_id="p1",
            title="Travel Mug 450ml",
            category_name="Kitchen",
            fixture_name="run_concurrent.json",
        ),
    )
    sp3 = await _get_sp(db_manager, s2, "p3")
    race_cand = await _get_candidate(db_manager, sp1.id, sp3.id)

    results = await asyncio.gather(
        recon.accept_candidate(race_cand.id, decided_by="worker_1"),
        recon.reject_candidate(race_cand.id, decided_by="worker_2"),
        return_exceptions=True,
    )
    assert sum(1 for r in results if isinstance(r, ReconciliationConflictError)) == 1

    # DB CHECK constraint blocks invalid status at PostgreSQL level
    async with db_manager.session_factory() as session:
        with pytest.raises(IntegrityError):
            async with session.begin():
                session.add(
                    MatchCandidateModel(
                        left_source_product_id=min(sp1.id, sp2.id),
                        right_source_product_id=max(sp1.id, sp2.id),
                        rule_name="test",
                        confidence_score=0.5,
                        evidence={},
                        status="invalid_status",
                    )
                )


def test_cli_error_exit_code_on_missing_candidate() -> None:
    assert cli_main(["accept-candidate", "99999999"]) == 1
    assert cli_main(["reject-candidate", "99999999"]) == 1
    assert cli_main(["split-product", "99999999"]) == 1


@pytest.mark.asyncio
async def test_stale_candidate_acceptance_blocked_after_attribute_change_and_concurrent_ingest(
    db_manager: DatabaseManager,
    three_sources: tuple[str, str, str],
) -> None:
    s1, s2, _ = three_sources
    ingestion = ProductIngestionService(
        SqlAlchemyProductIngestionRepository(db_manager.session_factory)
    )
    recon = ReconciliationService(SqlAlchemyReconciliationRepository(db_manager.session_factory))

    await _import_one(
        ingestion,
        source_code=s1,
        external_id="f1",
        title="Ultralight Carbon Tripod",
        category_name="Photo",
        fixture_name="fresh_1.json",
    )
    await _import_one(
        ingestion,
        source_code=s2,
        external_id="f2",
        title="Ultralight Carbon Tripod",
        category_name="Photo",
        fixture_name="fresh_2.json",
    )
    await recon.generate_candidates()
    sp1 = await _get_sp(db_manager, s1, "f1")
    sp2 = await _get_sp(db_manager, s2, "f2")
    cand = await _get_candidate(db_manager, sp1.id, sp2.id)
    assert cand.status == "pending"

    # Source s2 updates f2 so matching evidence is now stale (without regenerating candidates)
    await _import_one(
        ingestion,
        source_code=s2,
        external_id="f2",
        title="Completely Unrelated Backpack",
        category_name="Luggage",
        fixture_name="stale_2.json",
    )

    with pytest.raises(ReconciliationConflictError, match="stale"):
        await recon.accept_candidate(cand.id, decided_by="test")

    sp1_after = await _get_sp(db_manager, s1, "f1")
    sp2_after = await _get_sp(db_manager, s2, "f2")
    assert sp1_after.canonical_product_id != sp2_after.canonical_product_id

    async with db_manager.session_factory() as session:
        decisions = (
            (
                await session.execute(
                    select(ReconciliationDecisionModel).where(
                        ReconciliationDecisionModel.candidate_id == cand.id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(decisions) == 0

    # Concurrent ingestion + accept_candidate on a fresh matching pair
    await _import_one(
        ingestion,
        source_code=s2,
        external_id="f3",
        title="Ultralight Carbon Tripod",
        category_name="Photo",
        fixture_name="fresh_3.json",
    )
    await recon.generate_candidates()
    sp3 = await _get_sp(db_manager, s2, "f3")
    cand2 = await _get_candidate(db_manager, sp1.id, sp3.id)

    outcomes = await asyncio.gather(
        _import_one(
            ingestion,
            source_code=s2,
            external_id="f3",
            title="Completely Unrelated Tent",
            category_name="Camping",
            fixture_name="concurrent_stale.json",
        ),
        recon.accept_candidate(cand2.id, decided_by="concurrent_worker"),
        return_exceptions=True,
    )
    accept_result = outcomes[1]
    if isinstance(accept_result, ReconciliationConflictError):
        # Ingestion committed first -> accept_candidate rejected stale evidence
        sp3_final = await _get_sp(db_manager, s2, "f3")
        assert sp3_final.canonical_product_id != sp1.canonical_product_id
    else:
        # accept_candidate committed first while evidence was still valid
        sp3_final = await _get_sp(db_manager, s2, "f3")
        assert sp3_final.canonical_product_id == sp1.canonical_product_id
