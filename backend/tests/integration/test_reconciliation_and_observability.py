import uuid
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from product_intelligence.application.product_ingestion import ProductIngestionService
from product_intelligence.application.reconciliation_service import ReconciliationService
from product_intelligence.domain.policies import AnalyticalTimeoutError
from product_intelligence.domain.reconciliation import CandidateFilterQuery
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
from product_intelligence.main import create_app


@pytest.fixture
async def db_manager() -> AsyncIterator[DatabaseManager]:
    manager = DatabaseManager(get_settings().database_url)
    try:
        yield manager
    finally:
        await manager.dispose()


@pytest.fixture
def source_codes() -> tuple[str, str]:
    suffix = uuid.uuid4().hex[:8]
    return f"test_eu_{suffix}", f"test_us_{suffix}"


@pytest.fixture(autouse=True)
async def cleanup_test_sources(
    db_manager: DatabaseManager,
    source_codes: tuple[str, str],
) -> AsyncIterator[None]:
    yield
    async with db_manager.session_factory() as session, session.begin():
        sources = (
            (
                await session.execute(
                    select(SourceSystemModel).where(SourceSystemModel.code.in_(source_codes))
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


@pytest.mark.asyncio
async def test_reconciliation_lifecycle_and_observability_endpoints(
    db_manager: DatabaseManager,
    source_codes: tuple[str, str],
) -> None:
    eu_code, us_code = source_codes
    ingestion_repo = SqlAlchemyProductIngestionRepository(db_manager.session_factory)
    ingestion_service = ProductIngestionService(ingestion_repo)
    reconcile_repo = SqlAlchemyReconciliationRepository(db_manager.session_factory)
    reconcile_service = ReconciliationService(reconcile_repo)

    eu_payload: dict[str, object] = {
        "source": {"code": eu_code, "name": "Test EU Store", "source_type": "woocommerce"},
        "products": [
            {
                "external_id": "eu-1",
                "sku": "EU-SHOE-1",
                "gtin": "4006381333999",
                "mpn": "MPN-999",
                "title": "Alpine Trail Shoe",
                "status": "publish",
                "product_type": "simple",
                "price_amount": "120.00",
                "currency": "EUR",
                "stock_status": "instock",
                "category_name": "Footwear",
            },
            {
                "external_id": "eu-2",
                "sku": "EU-MUG-2",
                "title": "Titanium Trail Mug 450ml",
                "status": "publish",
                "product_type": "simple",
                "price_amount": "28.00",
                "currency": "EUR",
                "stock_status": "instock",
                "category_name": "Camp Kitchen",
            },
        ],
    }
    us_mug: dict[str, object] = {
        "external_id": "us-2",
        "sku": "US-MUG-2",
        "title": "Titanium Trail Mug 450ml",
        "status": "publish",
        "product_type": "simple",
        "price_amount": "32.00",
        "currency": "USD",
        "stock_status": "instock",
        "category_name": "Camp Kitchen",
    }
    us_payload: dict[str, object] = {
        "source": {"code": us_code, "name": "Test US Store", "source_type": "woocommerce"},
        "products": [
            {
                "external_id": "us-1",
                "sku": "US-SHOE-1",
                "gtin": "4006381333999",
                "mpn": "MPN-999",
                "title": "Alpine Trail Running Shoe",
                "status": "publish",
                "product_type": "simple",
                "price_amount": "135.00",
                "currency": "USD",
                "stock_status": "instock",
                "category_name": "Footwear",
            },
            us_mug,
        ],
    }

    await ingestion_service.import_payload(eu_payload, fixture_name="eu_test.json")
    await ingestion_service.import_payload(us_payload, fixture_name="us_test.json")

    # 1. Generate candidates deterministically
    gen1 = await reconcile_service.generate_candidates()
    assert gen1.created_candidates >= 2

    # Regenerating without changes creates 0 duplicates
    gen2 = await reconcile_service.generate_candidates()
    assert gen2.created_candidates == 0

    # Find candidates belonging to our test sources
    snapshots = await reconcile_repo.list_product_snapshots()
    test_snaps = {s.id: s for s in snapshots if s.source_code in source_codes}
    test_ids = set(test_snaps.keys())
    assert len(test_ids) == 4

    async with db_manager.session_factory() as session:
        candidates = (
            (
                await session.execute(
                    select(MatchCandidateModel).where(
                        MatchCandidateModel.left_source_product_id.in_(test_ids)
                        & MatchCandidateModel.right_source_product_id.in_(test_ids)
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(candidates) == 2
    gtin_candidate = next(c for c in candidates if c.rule_name == "exact_gtin")
    title_candidate = next(c for c in candidates if c.rule_name == "normalized_title_and_category")

    # 2. Accept GTIN candidate -> both share canonical_product_id
    accept_out = await reconcile_service.accept_candidate(
        gtin_candidate.id,
        decided_by="test_suite",
        reason="Verified GTIN match",
    )
    assert accept_out.decision == "accepted"

    async with db_manager.session_factory() as session:
        left_sp = (
            await session.execute(
                select(SourceProductModel).where(
                    SourceProductModel.id == gtin_candidate.left_source_product_id
                )
            )
        ).scalar_one()
        right_sp = (
            await session.execute(
                select(SourceProductModel).where(
                    SourceProductModel.id == gtin_candidate.right_source_product_id
                )
            )
        ).scalar_one()
        assert left_sp.canonical_product_id == right_sp.canonical_product_id
        merged_canonical_id = left_sp.canonical_product_id

        canonical_row = (
            await session.execute(
                select(CanonicalProductModel).where(CanonicalProductModel.id == merged_canonical_id)
            )
        ).scalar_one()
        original_canonical_title = canonical_row.title

    # 3. Reimporting US product with changed title & price preserves merged canonical link & title
    us_updated: dict[str, object] = {
        "source": {"code": us_code, "name": "Test US Store", "source_type": "woocommerce"},
        "products": [
            {
                "external_id": "us-1",
                "sku": "US-SHOE-1",
                "gtin": "4006381333999",
                "mpn": "MPN-999",
                "title": "Alpine Trail Running Shoe v2",
                "status": "publish",
                "product_type": "simple",
                "price_amount": "140.00",
                "currency": "USD",
                "stock_status": "instock",
                "category_name": "Footwear",
            },
            us_mug,
        ],
    }
    await ingestion_service.import_payload(us_updated, fixture_name="us_test_v2.json")

    async with db_manager.session_factory() as session:
        refreshed_right = (
            await session.execute(
                select(SourceProductModel).where(
                    SourceProductModel.id == gtin_candidate.right_source_product_id
                )
            )
        ).scalar_one()
        refreshed_canonical = (
            await session.execute(
                select(CanonicalProductModel).where(CanonicalProductModel.id == merged_canonical_id)
            )
        ).scalar_one()
        assert refreshed_right.canonical_product_id == merged_canonical_id
        assert refreshed_canonical.title == original_canonical_title

    # 4. Reject title candidate -> preserved on subsequent generation
    reject_out = await reconcile_service.reject_candidate(
        title_candidate.id,
        decided_by="test_suite",
        reason="Different regional packaging",
    )
    assert reject_out.decision == "rejected"

    gen3 = await reconcile_service.generate_candidates()
    assert gen3.preserved_decisions >= 2

    async with db_manager.session_factory() as session:
        rej_row = (
            await session.execute(
                select(MatchCandidateModel).where(MatchCandidateModel.id == title_candidate.id)
            )
        ).scalar_one()
        assert rej_row.status == "rejected"

    # 5. Split merged product -> detaches onto new canonical_product_id + records audit log
    split_out = await reconcile_service.split_product(
        gtin_candidate.right_source_product_id,
        decided_by="test_suite",
        reason="Manual split verification",
    )
    assert split_out.previous_canonical_product_id == merged_canonical_id
    assert split_out.target_canonical_product_id != merged_canonical_id

    async with db_manager.session_factory() as session:
        decisions = (
            (
                await session.execute(
                    select(ReconciliationDecisionModel).where(
                        ReconciliationDecisionModel.source_product_id.in_(test_ids)
                    )
                )
            )
            .scalars()
            .all()
        )
        decision_types = {d.decision for d in decisions}
        assert {"accepted", "rejected", "reassigned"}.issubset(decision_types)

    # 6. Verify read-only observability REST endpoints
    app = create_app()
    app.state.db_manager = db_manager
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        runs_resp = await client.get("/api/v1/ingestion/runs", params={"limit": 10})
        assert runs_resp.status_code == 200
        runs_body = runs_resp.json()
        assert any(item["source_code"] == eu_code for item in runs_body)

        sources_resp = await client.get("/api/v1/ingestion/sources")
        assert sources_resp.status_code == 200
        sources_body = sources_resp.json()
        assert any(s["code"] == us_code and s["product_count"] == 2 for s in sources_body)

        summary_resp = await client.get("/api/v1/reconciliation/summary")
        assert summary_resp.status_code == 200
        summary_body = summary_resp.json()
        assert summary_body["total_source_products"] >= 4

        cand_resp = await client.get(
            "/api/v1/reconciliation/candidates", params={"status": "rejected"}
        )
        assert cand_resp.status_code == 200
        cand_body = cand_resp.json()
        assert any(c["id"] == title_candidate.id for c in cand_body)
        assert int(cand_resp.headers["X-Total-Count"]) >= 1

        # Verify SQL-pushdown filters and paginated endpoint
        page_resp = await client.get(
            "/api/v1/reconciliation/candidates/page",
            params={
                "status": "rejected",
                "source_pair": f"{eu_code}:{us_code}",
                "rule_name": "normalized_title_and_category",
                "q": "Titanium",
                "limit": 10,
                "offset": 0,
            },
        )
        assert page_resp.status_code == 200
        page_body = page_resp.json()
        assert page_body["total"] == 1
        assert page_body["has_more"] is False
        assert page_body["items"][0]["id"] == title_candidate.id

        # Non-matching search term filters to empty page cleanly
        empty_page_resp = await client.get(
            "/api/v1/reconciliation/candidates/page",
            params={"status": "rejected", "q": "NoSuchCeramicKeyword"},
        )
        assert empty_page_resp.status_code == 200
        assert empty_page_resp.json()["total"] == 0

        bad_pair_resp = await client.get(
            "/api/v1/reconciliation/candidates/page",
            params={"source_pair": "only_one_source"},
        )
        assert bad_pair_resp.status_code == 422

    # 7. Dry-run and transactional candidate refresh supersede obsolete pending rows cleanly
    eu_placeholder: dict[str, object] = {
        "source": {"code": eu_code, "name": "Test EU Store", "source_type": "woocommerce"},
        "products": [
            {
                "external_id": "eu-1",
                "sku": "EU-SHOE-1",
                "gtin": "4006381333999",
                "mpn": "?",
                "title": "Alpine Trail Shoe Updated",
                "status": "publish",
                "product_type": "simple",
                "price_amount": "120.00",
                "currency": "EUR",
                "stock_status": "instock",
                "category_name": "Footwear",
            },
        ],
    }
    await ingestion_service.import_payload(eu_placeholder, fixture_name="eu_placeholder.json")
    dry_report = await reconcile_service.generate_candidates(dry_run=True)
    assert dry_report.evaluated_pairs >= 0

    # Insert an obsolete pending placeholder candidate and confirm dry-run and real run handle it.
    async with db_manager.session_factory() as session, session.begin():
        stale_cand = MatchCandidateModel(
            left_source_product_id=min(test_ids),
            right_source_product_id=max(test_ids),
            rule_name="exact_mpn_and_variant",
            confidence_score=Decimal("0.930"),
            evidence={"matched_on": ["mpn"], "mpn": "?"},
            status="pending",
        )
        session.add(stale_cand)
        await session.flush()
        stale_id = stale_cand.id

    dry_prune = await reconcile_service.generate_candidates(dry_run=True)
    assert dry_prune.superseded_candidates >= 1

    # Confirm dry-run did NOT mutate DB state
    async with db_manager.session_factory() as session:
        still_pending = await session.get(MatchCandidateModel, stale_id)
        assert still_pending is not None
        assert still_pending.status == "pending"

    real_prune = await reconcile_service.generate_candidates(dry_run=False)
    assert real_prune.superseded_candidates >= 1
    assert real_prune.preserved_decisions >= 2

    async with db_manager.session_factory() as session:
        superseded_row = await session.get(MatchCandidateModel, stale_id)
        assert superseded_row is not None
        assert superseded_row.status == "superseded"
        preserved_rej = await session.get(MatchCandidateModel, title_candidate.id)
        assert preserved_rej is not None
        assert preserved_rej.status == "rejected"


async def test_observability_repository_enforces_readonly_transaction_and_timeout(
    db_manager: DatabaseManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Confirm SqlAlchemyObservabilityQueryRepository uses open_readonly_session and timeout."""
    from product_intelligence.infrastructure.db import reconciliation_repository as recon_repo_mod

    observed_readonly: list[str] = []
    real_open = recon_repo_mod.open_readonly_session

    @asynccontextmanager
    async def spy_readonly_session(
        session_factory: async_sessionmaker[AsyncSession],
        *,
        statement_timeout_ms: int | None = None,
    ) -> AsyncGenerator[AsyncSession]:
        async with real_open(session_factory, statement_timeout_ms=statement_timeout_ms) as sess:
            flag = str(
                (await sess.execute(recon_repo_mod.text("SHOW transaction_read_only"))).scalar_one()
            )
            observed_readonly.append(flag)
            yield sess

    monkeypatch.setattr(recon_repo_mod, "open_readonly_session", spy_readonly_session)
    repo = SqlAlchemyObservabilityQueryRepository(
        db_manager.session_factory, statement_timeout_ms=5000
    )

    await repo.list_ingestion_runs(limit=5)
    await repo.list_sources_overview()
    await repo.list_candidates_page(CandidateFilterQuery(limit=5, offset=0))
    await repo.get_reconciliation_summary()
    assert observed_readonly == ["on", "on", "on", "on"]

    # Confirm PostgreSQL statement timeout triggers AnalyticalTimeoutError cleanly
    timeout_repo = SqlAlchemyObservabilityQueryRepository(
        db_manager.session_factory,
        statement_timeout_ms=5,
    )

    @asynccontextmanager
    async def force_timeout_session(
        session_factory: async_sessionmaker[AsyncSession],
        *,
        statement_timeout_ms: int | None = None,
    ) -> AsyncGenerator[AsyncSession]:
        async with real_open(session_factory, statement_timeout_ms=statement_timeout_ms) as sess:
            await sess.execute(recon_repo_mod.text("SELECT pg_sleep(0.05)"))
            yield sess

    monkeypatch.setattr(recon_repo_mod, "open_readonly_session", force_timeout_session)
    with pytest.raises((AnalyticalTimeoutError, DBAPIError)) as exc_info:
        await timeout_repo.list_ingestion_runs(limit=1)
    assert isinstance(exc_info.value, AnalyticalTimeoutError)
