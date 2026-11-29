import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from sqlalchemy import delete, select

from product_intelligence.application.analytics_ingestion import AnalyticsIngestionService
from product_intelligence.application.analytics_queries import AnalyticsQueryService
from product_intelligence.application.ga4_sync import Ga4ReportSyncService
from product_intelligence.application.product_ingestion import ProductIngestionService
from product_intelligence.application.reconciliation_service import ReconciliationService
from product_intelligence.domain.analytics import (
    AnalyticsPropertyConfig,
    AnalyticsValidationError,
    compute_ga4_fact_content_hash,
)
from product_intelligence.domain.ga4_connector import (
    Ga4AccessTokenProvider,
    Ga4ConnectorConfig,
)
from product_intelligence.infrastructure.config import get_settings
from product_intelligence.infrastructure.db.analytics_repository import (
    SqlAlchemyAnalyticsIngestionRepository,
    SqlAlchemyAnalyticsQueryRepository,
)
from product_intelligence.infrastructure.db.models import (
    AnalyticsImportRunModel,
    AnalyticsPropertyModel,
    CanonicalProductModel,
    Ga4ItemDailyFactModel,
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
    SqlAlchemyReconciliationRepository,
)
from product_intelligence.infrastructure.db.session import DatabaseManager
from product_intelligence.infrastructure.ga4.client import HttpxGa4DataApiClient
from product_intelligence.main import create_app


@pytest.fixture
async def db_manager() -> AsyncIterator[DatabaseManager]:
    manager = DatabaseManager(get_settings().database_url)
    try:
        yield manager
    finally:
        await manager.dispose()


@pytest.fixture
def test_codes() -> dict[str, str]:
    suffix = uuid.uuid4().hex[:8]
    return {
        "eu_src": f"test_ga4_eu_src_{suffix}",
        "us_src": f"test_ga4_us_src_{suffix}",
        "eu_prop": f"test_ga4_eu_prop_{suffix}",
        "us_prop": f"test_ga4_us_prop_{suffix}",
        "multi_prop": f"test_ga4_multi_prop_{suffix}",
    }


@pytest.fixture(autouse=True)
async def cleanup_test_analytics(
    db_manager: DatabaseManager,
    test_codes: dict[str, str],
) -> AsyncIterator[None]:
    yield
    prop_codes = [test_codes["eu_prop"], test_codes["us_prop"], test_codes["multi_prop"]]
    src_codes = [test_codes["eu_src"], test_codes["us_src"]]
    async with db_manager.session_factory() as session, session.begin():
        prop_ids = list(
            (
                await session.scalars(
                    select(AnalyticsPropertyModel.id).where(
                        AnalyticsPropertyModel.property_code.in_(prop_codes)
                    )
                )
            ).all()
        )
        if prop_ids:
            await session.execute(
                delete(Ga4ItemDailyFactModel).where(Ga4ItemDailyFactModel.property_id.in_(prop_ids))
            )
            await session.execute(
                delete(AnalyticsImportRunModel).where(
                    AnalyticsImportRunModel.property_id.in_(prop_ids)
                )
            )
            await session.execute(
                delete(AnalyticsPropertyModel).where(AnalyticsPropertyModel.id.in_(prop_ids))
            )

        src_ids = list(
            (
                await session.scalars(
                    select(SourceSystemModel.id).where(SourceSystemModel.code.in_(src_codes))
                )
            ).all()
        )
        if src_ids:
            sp_ids = list(
                (
                    await session.scalars(
                        select(SourceProductModel.id).where(
                            SourceProductModel.source_system_id.in_(src_ids)
                        )
                    )
                ).all()
            )
            canon_ids = list(
                (
                    await session.scalars(
                        select(SourceProductModel.canonical_product_id).where(
                            SourceProductModel.source_system_id.in_(src_ids)
                        )
                    )
                ).all()
            )
            if sp_ids:
                await session.execute(
                    delete(MatchCandidateModel).where(
                        MatchCandidateModel.left_source_product_id.in_(sp_ids)
                        | MatchCandidateModel.right_source_product_id.in_(sp_ids)
                    )
                )
                await session.execute(
                    delete(ReconciliationDecisionModel).where(
                        ReconciliationDecisionModel.source_product_id.in_(sp_ids)
                    )
                )
                await session.execute(
                    delete(SourceProductModel).where(SourceProductModel.id.in_(sp_ids))
                )
            if canon_ids:
                await session.execute(
                    delete(CanonicalProductModel).where(CanonicalProductModel.id.in_(canon_ids))
                )
            await session.execute(
                delete(IngestionRunModel).where(IngestionRunModel.source_system_id.in_(src_ids))
            )
            await session.execute(
                delete(SourceSystemModel).where(SourceSystemModel.id.in_(src_ids))
            )


def _make_catalog_payload(source_code: str, products: list[dict[str, object]]) -> dict[str, object]:
    return {
        "schema_version": 1,
        "source": {
            "code": source_code,
            "name": f"Test {source_code}",
            "source_type": "woocommerce",
        },
        "products": products,
    }


def _make_ga4_payload(
    *,
    property_code: str,
    currency_code: str,
    time_zone: str,
    rows: list[dict[str, object]],
    date_start: str = "2026-10-01",
    date_end: str = "2026-10-02",
    pagination_complete: bool = True,
    row_count: int | None = None,
    quality: dict[str, object] | None = None,
) -> dict[str, object]:
    return {
        "schema_version": 1,
        "report_definition": "daily_item_performance_v1",
        "property_code": property_code,
        "currency_code": currency_code,
        "time_zone": time_zone,
        "date_start": date_start,
        "date_end": date_end,
        "pagination_complete": pagination_complete,
        "row_count": len(rows) if row_count is None else row_count,
        "response_quality": quality
        or {
            "dataLossFromOtherRow": False,
            "subjectToThresholding": False,
            "samplingMetadatas": [],
            "dataTruncationReasons": [],
        },
        "rows": rows,
    }


@pytest.mark.asyncio
async def test_ga4_snapshot_idempotency_restatement_removal_and_failures(
    db_manager: DatabaseManager,
    test_codes: dict[str, str],
    tmp_path: Path,
) -> None:
    repo = SqlAlchemyAnalyticsIngestionRepository(db_manager.session_factory)
    service = AnalyticsIngestionService(repo)

    props_file = tmp_path / "props.json"
    props_file.write_text(
        json.dumps(
            [
                {
                    "property_code": test_codes["eu_prop"],
                    "display_name": "Test EU",
                    "time_zone": "Europe/Madrid",
                    "currency_code": "EUR",
                    "eligible_source_codes": [test_codes["eu_src"]],
                    "item_id_strategy": "external_id",
                    "config_version": 1,
                }
            ]
        ),
        encoding="utf-8",
    )
    seeded = await service.seed_properties_file(props_file)
    assert len(seeded) == 1

    # 1. Initial import
    initial_rows: list[dict[str, object]] = [
        {
            "date": "2026-10-01",
            "itemId": "1004",
            "itemVariant": None,
            "itemsViewed": 50,
            "itemsAddedToCart": 8,
            "itemsPurchased": 2,
            "itemRevenue": "298.00",
        },
        {
            "date": "2026-10-02",
            "itemId": "1005",
            "itemVariant": None,
            "itemsViewed": 40,
            "itemsAddedToCart": 6,
            "itemsPurchased": 1,
            "itemRevenue": "119.00",
        },
    ]
    s1 = await service.import_report_payload(
        _make_ga4_payload(
            property_code=test_codes["eu_prop"],
            currency_code="EUR",
            time_zone="Europe/Madrid",
            rows=initial_rows,
        ),
        fixture_name="initial.json",
    )
    assert s1.records_created == 2
    assert s1.records_updated == 0
    assert s1.records_unchanged == 0
    assert s1.records_removed == 0

    # 2. Idempotent reimport
    s2 = await service.import_report_payload(
        _make_ga4_payload(
            property_code=test_codes["eu_prop"],
            currency_code="EUR",
            time_zone="Europe/Madrid",
            rows=initial_rows,
        ),
        fixture_name="reimport.json",
    )
    assert s2.records_created == 0
    assert s2.records_updated == 0
    assert s2.records_unchanged == 2
    assert s2.records_removed == 0

    # 3. Historical restatement + snapshot removal (1004 restated, 1005 removed, 1006 added)
    restated_rows: list[dict[str, object]] = [
        {
            "date": "2026-10-01",
            "itemId": "1004",
            "itemVariant": None,
            "itemsViewed": 52,
            "itemsAddedToCart": 8,
            "itemsPurchased": 1,
            "itemRevenue": "-149.00",
        },
        {
            "date": "2026-10-02",
            "itemId": "1006",
            "itemVariant": "22mm",
            "itemsViewed": 20,
            "itemsAddedToCart": 3,
            "itemsPurchased": 1,
            "itemRevenue": "29.00",
        },
    ]
    s3 = await service.import_report_payload(
        _make_ga4_payload(
            property_code=test_codes["eu_prop"],
            currency_code="EUR",
            time_zone="Europe/Madrid",
            rows=restated_rows,
        ),
        fixture_name="restated.json",
    )
    assert s3.records_created == 1
    assert s3.records_updated == 1
    assert s3.records_unchanged == 0
    assert s3.records_removed == 1

    # 4. Reject incomplete pagination, duplicate normalized key, currency mismatch, negative view
    invalid_cases = [
        _make_ga4_payload(
            property_code=test_codes["eu_prop"],
            currency_code="EUR",
            time_zone="Europe/Madrid",
            rows=restated_rows,
            pagination_complete=False,
        ),
        _make_ga4_payload(
            property_code=test_codes["eu_prop"],
            currency_code="EUR",
            time_zone="Europe/Madrid",
            rows=[
                {
                    "date": "2026-10-01",
                    "itemId": "1004",
                    "itemVariant": None,
                    "itemsViewed": 10,
                    "itemsAddedToCart": 1,
                    "itemsPurchased": 0,
                    "itemRevenue": "0.00",
                },
                {
                    "date": "2026-10-01",
                    "itemId": "1004",
                    "itemVariant": "  ",
                    "itemsViewed": 5,
                    "itemsAddedToCart": 0,
                    "itemsPurchased": 0,
                    "itemRevenue": "0.00",
                },
            ],
        ),
        _make_ga4_payload(
            property_code=test_codes["eu_prop"],
            currency_code="USD",
            time_zone="Europe/Madrid",
            rows=restated_rows,
        ),
        _make_ga4_payload(
            property_code=test_codes["eu_prop"],
            currency_code="EUR",
            time_zone="Europe/Madrid",
            rows=[
                {
                    "date": "2026-10-01",
                    "itemId": "1004",
                    "itemVariant": None,
                    "itemsViewed": -1,
                    "itemsAddedToCart": 0,
                    "itemsPurchased": 0,
                    "itemRevenue": "0.00",
                }
            ],
        ),
    ]
    for bad_payload in invalid_cases:
        with pytest.raises(AnalyticsValidationError):
            await service.import_report_payload(bad_payload, fixture_name="bad.json")

    async with db_manager.session_factory() as session:
        prop = await session.scalar(
            select(AnalyticsPropertyModel).where(
                AnalyticsPropertyModel.property_code == test_codes["eu_prop"]
            )
        )
        assert prop is not None
        facts = (
            await session.scalars(
                select(Ga4ItemDailyFactModel).where(Ga4ItemDailyFactModel.property_id == prop.id)
            )
        ).all()
        assert len(facts) == 2
        runs = (
            await session.scalars(
                select(AnalyticsImportRunModel).where(
                    AnalyticsImportRunModel.property_id == prop.id
                )
            )
        ).all()
        failed_runs = [r for r in runs if r.status == "failed"]
        assert len(failed_runs) >= 3


@pytest.mark.asyncio
async def test_ga4_attribution_merge_split_and_api_endpoints(
    db_manager: DatabaseManager,
    test_codes: dict[str, str],
    tmp_path: Path,
) -> None:
    cat_repo = SqlAlchemyProductIngestionRepository(db_manager.session_factory)
    cat_service = ProductIngestionService(cat_repo)
    await cat_service.import_payload(
        _make_catalog_payload(
            test_codes["eu_src"],
            [
                {
                    "external_id": "1004",
                    "sku": "SHARED-DAC-02",
                    "gtin": "4001112223334",
                    "title": "Lumen Reference DAC",
                    "status": "publish",
                    "product_type": "simple",
                    "price_amount": "149.00",
                    "currency": "EUR",
                    "stock_status": "instock",
                },
                {
                    "external_id": "1009",
                    "sku": "SHARED-AMBIG-1",
                    "title": "Volt 65W Charger",
                    "status": "publish",
                    "product_type": "simple",
                    "price_amount": "49.00",
                    "currency": "EUR",
                    "stock_status": "instock",
                },
            ],
        )
    )
    await cat_service.import_payload(
        _make_catalog_payload(
            test_codes["us_src"],
            [
                {
                    "external_id": "us-204",
                    "sku": "SHARED-DAC-02",
                    "gtin": "4001112223334",
                    "title": "Lumen Reference DAC (US)",
                    "status": "publish",
                    "product_type": "simple",
                    "price_amount": "159.00",
                    "currency": "USD",
                    "stock_status": "instock",
                },
                {
                    "external_id": "us-209",
                    "sku": "SHARED-AMBIG-1",
                    "title": "Volt Magnetic Car Mount",
                    "status": "publish",
                    "product_type": "simple",
                    "price_amount": "29.00",
                    "currency": "USD",
                    "stock_status": "instock",
                },
            ],
        )
    )

    analytics_repo = SqlAlchemyAnalyticsIngestionRepository(db_manager.session_factory)
    analytics_service = AnalyticsIngestionService(analytics_repo)
    props_path = tmp_path / "multi_props.json"
    props_path.write_text(
        json.dumps(
            [
                {
                    "property_code": test_codes["eu_prop"],
                    "display_name": "EU Test Store",
                    "time_zone": "Europe/Madrid",
                    "currency_code": "EUR",
                    "eligible_source_codes": [test_codes["eu_src"]],
                    "item_id_strategy": "external_id",
                },
                {
                    "property_code": test_codes["us_prop"],
                    "display_name": "US Test Store",
                    "time_zone": "America/New_York",
                    "currency_code": "USD",
                    "eligible_source_codes": [test_codes["us_src"]],
                    "item_id_strategy": "sku",
                },
                {
                    "property_code": test_codes["multi_prop"],
                    "display_name": "Multi-Source SKU Test",
                    "time_zone": "UTC",
                    "currency_code": "EUR",
                    "eligible_source_codes": [test_codes["eu_src"], test_codes["us_src"]],
                    "item_id_strategy": "sku",
                },
            ]
        ),
        encoding="utf-8",
    )
    await analytics_service.seed_properties_file(props_path)

    await analytics_service.import_report_payload(
        _make_ga4_payload(
            property_code=test_codes["eu_prop"],
            currency_code="EUR",
            time_zone="Europe/Madrid",
            quality={
                "dataLossFromOtherRow": True,
                "subjectToThresholding": False,
                "samplingMetadatas": [],
                "dataTruncationReasons": ["HIGH_CARDINALITY"],
            },
            rows=[
                {
                    "date": "2026-10-01",
                    "itemId": "1004",
                    "itemVariant": None,
                    "itemsViewed": 100,
                    "itemsAddedToCart": 10,
                    "itemsPurchased": 2,
                    "itemRevenue": "298.00",
                },
                {
                    "date": "2026-10-01",
                    "itemId": "9999",
                    "itemVariant": None,
                    "itemsViewed": 20,
                    "itemsAddedToCart": 1,
                    "itemsPurchased": 0,
                    "itemRevenue": "0.00",
                },
                {
                    "date": "2026-10-01",
                    "itemId": "(not set)",
                    "itemVariant": None,
                    "itemsViewed": 10,
                    "itemsAddedToCart": 0,
                    "itemsPurchased": 0,
                    "itemRevenue": "0.00",
                },
            ],
        ),
        fixture_name="eu.json",
    )

    await analytics_service.import_report_payload(
        _make_ga4_payload(
            property_code=test_codes["us_prop"],
            currency_code="USD",
            time_zone="America/New_York",
            rows=[
                {
                    "date": "2026-10-01",
                    "itemId": "SHARED-DAC-02",
                    "itemVariant": None,
                    "itemsViewed": 60,
                    "itemsAddedToCart": 8,
                    "itemsPurchased": 1,
                    "itemRevenue": "159.00",
                }
            ],
        ),
        fixture_name="us.json",
    )

    await analytics_service.import_report_payload(
        _make_ga4_payload(
            property_code=test_codes["multi_prop"],
            currency_code="EUR",
            time_zone="UTC",
            rows=[
                {
                    "date": "2026-10-01",
                    "itemId": "SHARED-AMBIG-1",
                    "itemVariant": None,
                    "itemsViewed": 30,
                    "itemsAddedToCart": 2,
                    "itemsPurchased": 0,
                    "itemRevenue": "0.00",
                }
            ],
        ),
        fixture_name="multi.json",
    )

    app = create_app()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Summary endpoint + quality warnings + currency isolation
            sum_res = await client.get(
                "/api/v1/analytics/summary",
                params={
                    "property_code": test_codes["eu_prop"],
                    "date_from": "2026-10-01",
                    "date_to": "2026-10-02",
                },
            )
            assert sum_res.status_code == 200
            sum_body = sum_res.json()
            assert sum_body["currency_code"] == "EUR"
            assert sum_body["reported_totals"]["items_viewed"] == 130
            assert sum_body["attributed_totals"]["items_viewed"] == 100
            assert Decimal(sum_body["attributed_totals"]["item_revenue"]) == Decimal("298.00")
            assert sum_body["matched_fact_rows"] == 1
            assert sum_body["unmatched_fact_rows"] == 1
            assert sum_body["invalid_fact_rows"] == 1
            assert sum_body["quality_warnings"]["data_loss_from_other_row"] is True

            # Ambiguous item in multi-source SKU property
            amb_res = await client.get(
                "/api/v1/analytics/items",
                params={
                    "property_code": test_codes["multi_prop"],
                    "date_from": "2026-10-01",
                    "date_to": "2026-10-02",
                    "status": "ambiguous",
                },
            )
            assert amb_res.status_code == 200
            assert amb_res.json()["total"] == 1

            # Check canonical product ID before merge
            prod_before = await client.get(
                "/api/v1/analytics/products",
                params={
                    "property_code": test_codes["us_prop"],
                    "date_from": "2026-10-01",
                    "date_to": "2026-10-02",
                },
            )
            assert prod_before.status_code == 200
            us_cid_before = prod_before.json()["items"][0]["canonical_product_id"]

            # Merge EU 1004 and US us-204 via reconciliation; verify US product aggregation shifts
            # to the merged canonical product without rewriting GA4 facts!
            rec_repo = SqlAlchemyReconciliationRepository(db_manager.session_factory)
            rec_service = ReconciliationService(rec_repo)
            await rec_service.generate_candidates()
            async with db_manager.session_factory() as session:
                eu_sp = await session.scalar(
                    select(SourceProductModel).where(
                        SourceProductModel.external_id == "1004",
                        SourceProductModel.source_system_id.in_(
                            select(SourceSystemModel.id).where(
                                SourceSystemModel.code == test_codes["eu_src"]
                            )
                        ),
                    )
                )
                us_sp = await session.scalar(
                    select(SourceProductModel).where(
                        SourceProductModel.external_id == "us-204",
                        SourceProductModel.source_system_id.in_(
                            select(SourceSystemModel.id).where(
                                SourceSystemModel.code == test_codes["us_src"]
                            )
                        ),
                    )
                )
                assert eu_sp is not None and us_sp is not None
                cand = await session.scalar(
                    select(MatchCandidateModel).where(
                        (
                            (MatchCandidateModel.left_source_product_id == eu_sp.id)
                            & (MatchCandidateModel.right_source_product_id == us_sp.id)
                        )
                        | (
                            (MatchCandidateModel.left_source_product_id == us_sp.id)
                            & (MatchCandidateModel.right_source_product_id == eu_sp.id)
                        )
                    )
                )
                assert cand is not None
                cand_id = cand.id
                us_sp_id = us_sp.id
                eu_cid = eu_sp.canonical_product_id

            await rec_service.accept_candidate(cand_id, reason="Test GA4 merge")
            prod_after_merge = await client.get(
                "/api/v1/analytics/products",
                params={
                    "property_code": test_codes["us_prop"],
                    "date_from": "2026-10-01",
                    "date_to": "2026-10-02",
                },
            )
            assert prod_after_merge.status_code == 200
            assert prod_after_merge.json()["items"][0]["canonical_product_id"] == eu_cid
            assert us_cid_before != eu_cid

            # Split US product and confirm attribution updates dynamically again
            await rec_service.split_product(us_sp_id, reason="Test GA4 split")
            prod_after_split = await client.get(
                "/api/v1/analytics/products",
                params={
                    "property_code": test_codes["us_prop"],
                    "date_from": "2026-10-01",
                    "date_to": "2026-10-02",
                },
            )
            assert prod_after_split.status_code == 200
            assert prod_after_split.json()["items"][0]["canonical_product_id"] != eu_cid

            # Daily trend, properties, imports, 404 & 422
            daily_res = await client.get(
                "/api/v1/analytics/daily",
                params={
                    "property_code": test_codes["eu_prop"],
                    "date_from": date(2026, 10, 1).isoformat(),
                    "date_to": date(2026, 10, 2).isoformat(),
                },
            )
            assert daily_res.status_code == 200
            assert len(daily_res.json()["points"]) == 1

            props_res = await client.get("/api/v1/analytics/properties")
            assert props_res.status_code == 200

            imp_res = await client.get(
                "/api/v1/analytics/imports",
                params={"property_code": test_codes["eu_prop"]},
            )
            assert imp_res.status_code == 200
            assert imp_res.json()["total"] >= 1

            not_found = await client.get(
                "/api/v1/analytics/summary",
                params={
                    "property_code": "does_not_exist_xyz",
                    "date_from": "2026-10-01",
                    "date_to": "2026-10-02",
                },
            )
            assert not_found.status_code == 404

            bad_range = await client.get(
                "/api/v1/analytics/summary",
                params={
                    "property_code": test_codes["eu_prop"],
                    "date_from": "2026-10-10",
                    "date_to": "2026-10-01",
                },
            )
            assert bad_range.status_code == 422


@pytest.mark.asyncio
async def test_ga4_currency_and_report_definition_isolation(
    db_manager: DatabaseManager,
    test_codes: dict[str, str],
) -> None:
    repo = SqlAlchemyAnalyticsIngestionRepository(db_manager.session_factory)
    service = AnalyticsIngestionService(repo)

    await repo.upsert_property(
        AnalyticsPropertyConfig(
            property_code=test_codes["eu_prop"],
            display_name="Isolation Test EU",
            time_zone="Europe/Madrid",
            currency_code="EUR",
            eligible_source_codes=(test_codes["eu_src"],),
            item_id_strategy="external_id",
        )
    )

    # Import active v1 EUR fact
    await service.import_report_payload(
        _make_ga4_payload(
            property_code=test_codes["eu_prop"],
            currency_code="EUR",
            time_zone="Europe/Madrid",
            rows=[
                {
                    "date": "2026-10-01",
                    "itemId": "1004",
                    "itemVariant": None,
                    "itemsViewed": 50,
                    "itemsAddedToCart": 5,
                    "itemsPurchased": 1,
                    "itemRevenue": "149.00",
                }
            ],
        ),
        fixture_name="v1_eur.json",
    )

    # Changing property currency once historical facts exist must be rejected
    with pytest.raises(AnalyticsValidationError, match="Cannot change currency_code"):
        await repo.upsert_property(
            AnalyticsPropertyConfig(
                property_code=test_codes["eu_prop"],
                display_name="Isolation Test EU",
                time_zone="Europe/Madrid",
                currency_code="USD",
                eligible_source_codes=(test_codes["eu_src"],),
                item_id_strategy="external_id",
            )
        )

    # Import a second report_definition (v2) on the same property
    v2_payload = _make_ga4_payload(
        property_code=test_codes["eu_prop"],
        currency_code="EUR",
        time_zone="Europe/Madrid",
        rows=[
            {
                "date": "2026-10-01",
                "itemId": "1004",
                "itemVariant": None,
                "itemsViewed": 999,
                "itemsAddedToCart": 99,
                "itemsPurchased": 9,
                "itemRevenue": "999.00",
            }
        ],
    )
    v2_payload["report_definition"] = "daily_item_performance_v2"
    await service.import_report_payload(v2_payload, fixture_name="v2_eur.json")

    # Simulate an orphan historical USD row in DB under the same property
    async with db_manager.session_factory() as session, session.begin():
        prop = await session.scalar(
            select(AnalyticsPropertyModel).where(
                AnalyticsPropertyModel.property_code == test_codes["eu_prop"]
            )
        )
        assert prop is not None
        session.add(
            Ga4ItemDailyFactModel(
                property_id=prop.id,
                last_import_run_id=None,
                report_definition="daily_item_performance_v1",
                report_date=date(2026, 10, 1),
                item_id="1004",
                item_variant=None,
                normalized_item_variant="",
                currency_code="USD",
                items_viewed=333,
                items_added_to_cart=33,
                items_purchased=3,
                item_revenue=Decimal("333.00"),
                content_hash=compute_ga4_fact_content_hash(
                    report_date=date(2026, 10, 1),
                    item_id="1004",
                    normalized_item_variant="",
                    currency_code="USD",
                    items_viewed=333,
                    items_added_to_cart=33,
                    items_purchased=3,
                    item_revenue=Decimal("333.00"),
                ),
                imported_at=datetime.now(UTC),
            )
        )

    app = create_app()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            params = {
                "property_code": test_codes["eu_prop"],
                "date_from": "2026-10-01",
                "date_to": "2026-10-02",
            }
            summary = (await client.get("/api/v1/analytics/summary", params=params)).json()
            assert summary["reported_totals"]["items_viewed"] == 50
            assert Decimal(summary["reported_totals"]["item_revenue"]) == Decimal("149.00")

            daily = (await client.get("/api/v1/analytics/daily", params=params)).json()
            assert len(daily["points"]) == 1
            assert daily["points"][0]["reported"]["items_viewed"] == 50

            items = (await client.get("/api/v1/analytics/items", params=params)).json()
            assert items["total"] == 1
            assert items["items"][0]["currency_code"] == "EUR"

            props = (await client.get("/api/v1/analytics/properties")).json()
            prop_view = next(p for p in props if p["property_code"] == test_codes["eu_prop"])
            assert prop_view["total_fact_rows"] == 1


@pytest.mark.asyncio
async def test_ga4_overlapping_snapshot_replacement_preserves_out_of_window_facts(
    db_manager: DatabaseManager,
    test_codes: dict[str, str],
) -> None:
    repo = SqlAlchemyAnalyticsIngestionRepository(db_manager.session_factory)
    service = AnalyticsIngestionService(repo)
    await repo.upsert_property(
        AnalyticsPropertyConfig(
            property_code=test_codes["eu_prop"],
            display_name="Overlap Test",
            time_zone="Europe/Madrid",
            currency_code="EUR",
            eligible_source_codes=(test_codes["eu_src"],),
            item_id_strategy="external_id",
        )
    )

    # 1. Initial 14-day snapshot (2026-10-01 .. 2026-10-14)
    initial_rows: list[dict[str, object]] = [
        {
            "date": f"2026-10-{day:02d}",
            "itemId": "1004",
            "itemVariant": None,
            "itemsViewed": 10,
            "itemsAddedToCart": 1,
            "itemsPurchased": 1,
            "itemRevenue": "100.00",
        }
        for day in range(1, 15)
    ]
    # Add extra row inside the sub-window that will be removed by replacement
    initial_rows.append(
        {
            "date": "2026-10-07",
            "itemId": "1005",
            "itemVariant": None,
            "itemsViewed": 99,
            "itemsAddedToCart": 9,
            "itemsPurchased": 2,
            "itemRevenue": "200.00",
        }
    )
    s1 = await service.import_report_payload(
        _make_ga4_payload(
            property_code=test_codes["eu_prop"],
            currency_code="EUR",
            time_zone="Europe/Madrid",
            date_start="2026-10-01",
            date_end="2026-10-14",
            rows=initial_rows,
        ),
        fixture_name="14day.json",
    )
    assert s1.records_created == 15

    # 2. Overlapping subset replacement (2026-10-05 .. 2026-10-10):
    # - 1004 updated on days 5..10 (viewed 20, revenue 150.00)
    # - 1005 on day 7 removed
    # - 1006 added on day 6 (viewed 5, revenue 25.00)
    # - Days 1..4 and 11..14 remain untouched!
    subset_rows: list[dict[str, object]] = [
        {
            "date": f"2026-10-{day:02d}",
            "itemId": "1004",
            "itemVariant": None,
            "itemsViewed": 20,
            "itemsAddedToCart": 2,
            "itemsPurchased": 1,
            "itemRevenue": "150.00",
        }
        for day in range(5, 11)
    ]
    subset_rows.append(
        {
            "date": "2026-10-06",
            "itemId": "1006",
            "itemVariant": "22mm",
            "itemsViewed": 5,
            "itemsAddedToCart": 1,
            "itemsPurchased": 1,
            "itemRevenue": "25.00",
        }
    )
    s2 = await service.import_report_payload(
        _make_ga4_payload(
            property_code=test_codes["eu_prop"],
            currency_code="EUR",
            time_zone="Europe/Madrid",
            date_start="2026-10-05",
            date_end="2026-10-10",
            rows=subset_rows,
        ),
        fixture_name="subset.json",
    )
    assert s2.records_created == 1
    assert s2.records_updated == 6
    assert s2.records_removed == 1

    # Final totals: 8 untouched (80, 800.00) + 6 updated (120, 900.00) + 1 added (5, 25.00)
    app = create_app()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            summary = (
                await client.get(
                    "/api/v1/analytics/summary",
                    params={
                        "property_code": test_codes["eu_prop"],
                        "date_from": "2026-10-01",
                        "date_to": "2026-10-14",
                    },
                )
            ).json()
            assert summary["total_fact_rows"] == 15
            assert summary["reported_totals"]["items_viewed"] == 205
            assert Decimal(summary["reported_totals"]["item_revenue"]) == Decimal("1725.00")


@pytest.mark.asyncio
async def test_ga4_concurrent_imports_serialize_via_advisory_lock(
    db_manager: DatabaseManager,
    test_codes: dict[str, str],
) -> None:
    repo = SqlAlchemyAnalyticsIngestionRepository(db_manager.session_factory)
    await repo.upsert_property(
        AnalyticsPropertyConfig(
            property_code=test_codes["eu_prop"],
            display_name="Concurrency Test",
            time_zone="Europe/Madrid",
            currency_code="EUR",
            eligible_source_codes=(test_codes["eu_src"],),
            item_id_strategy="external_id",
        )
    )

    mgr1 = DatabaseManager(get_settings().database_url)
    mgr2 = DatabaseManager(get_settings().database_url)
    try:
        svc1 = AnalyticsIngestionService(
            SqlAlchemyAnalyticsIngestionRepository(mgr1.session_factory)
        )
        svc2 = AnalyticsIngestionService(
            SqlAlchemyAnalyticsIngestionRepository(mgr2.session_factory)
        )

        payload_a = _make_ga4_payload(
            property_code=test_codes["eu_prop"],
            currency_code="EUR",
            time_zone="Europe/Madrid",
            date_start="2026-10-01",
            date_end="2026-10-04",
            rows=[
                {
                    "date": f"2026-10-{d:02d}",
                    "itemId": "1004",
                    "itemVariant": None,
                    "itemsViewed": 100,
                    "itemsAddedToCart": 10,
                    "itemsPurchased": 1,
                    "itemRevenue": "100.00",
                }
                for d in range(1, 5)
            ],
        )
        payload_b = _make_ga4_payload(
            property_code=test_codes["eu_prop"],
            currency_code="EUR",
            time_zone="Europe/Madrid",
            date_start="2026-10-03",
            date_end="2026-10-06",
            rows=[
                {
                    "date": f"2026-10-{d:02d}",
                    "itemId": "1004",
                    "itemVariant": None,
                    "itemsViewed": 200,
                    "itemsAddedToCart": 20,
                    "itemsPurchased": 2,
                    "itemRevenue": "200.00",
                }
                for d in range(3, 7)
            ],
        )

        r1, r2 = await asyncio.gather(
            svc1.import_report_payload(payload_a, fixture_name="concurrent_a.json"),
            svc2.import_report_payload(payload_b, fixture_name="concurrent_b.json"),
        )
        assert r1.status == "succeeded"
        assert r2.status == "succeeded"

        async with db_manager.session_factory() as session:
            prop = await session.scalar(
                select(AnalyticsPropertyModel).where(
                    AnalyticsPropertyModel.property_code == test_codes["eu_prop"]
                )
            )
            assert prop is not None
            facts = (
                await session.scalars(
                    select(Ga4ItemDailyFactModel)
                    .where(Ga4ItemDailyFactModel.property_id == prop.id)
                    .order_by(Ga4ItemDailyFactModel.report_date.asc())
                )
            ).all()
            # Union of 2026-10-01..04 and 2026-10-03..06 is 6 distinct dates
            assert len(facts) == 6
            # Overlapping days 3 and 4 must both have the same winner's metrics (100 or 200)
            overlap_views = {
                f.items_viewed
                for f in facts
                if f.report_date in (date(2026, 10, 3), date(2026, 10, 4))
            }
            assert overlap_views in ({100}, {200})

            runs = (
                await session.scalars(
                    select(AnalyticsImportRunModel).where(
                        AnalyticsImportRunModel.property_id == prop.id,
                        AnalyticsImportRunModel.status == "succeeded",
                    )
                )
            ).all()
            assert len(runs) == 2
    finally:
        await mgr1.dispose()
        await mgr2.dispose()


class _TestTokenProvider(Ga4AccessTokenProvider):
    def get_access_token(self) -> str:
        return "ya29.integration-test-token"


@pytest.mark.asyncio
async def test_ga4_live_sync_sku_then_external_id_and_incomplete_snapshot_protection(
    db_manager: DatabaseManager,
    test_codes: dict[str, str],
) -> None:
    prod_repo = SqlAlchemyProductIngestionRepository(db_manager.session_factory)
    prod_service = ProductIngestionService(prod_repo)
    await prod_service.import_payload(
        {
            "source": {
                "code": test_codes["eu_src"],
                "name": "Zoca Woo ES",
                "source_type": "woocommerce",
            },
            "products": [
                {
                    "external_id": "4410",
                    "sku": "01001",
                    "title": "Zoca Product SKU",
                    "product_type": "simple",
                    "status": "publish",
                    "currency_code": "EUR",
                    "price_amount": "19.90",
                    "is_active": True,
                },
                {
                    "external_id": "4411",
                    "sku": None,
                    "title": "Zoca Product No SKU",
                    "product_type": "simple",
                    "status": "publish",
                    "currency_code": "EUR",
                    "price_amount": "29.90",
                    "is_active": True,
                },
                {
                    "external_id": "4412",
                    "sku": "HIST-01",
                    "title": "Zoca Historical Product",
                    "product_type": "simple",
                    "status": "draft",
                    "currency_code": "EUR",
                    "price_amount": "15.00",
                    "is_active": False,
                },
                {
                    "external_id": "4413",
                    "sku": "DUP-SKU",
                    "title": "Zoca Dup A",
                    "product_type": "simple",
                    "status": "publish",
                    "currency_code": "EUR",
                    "price_amount": "10.00",
                    "is_active": True,
                },
                {
                    "external_id": "4414",
                    "sku": "DUP-SKU",
                    "title": "Zoca Dup B",
                    "product_type": "simple",
                    "status": "publish",
                    "currency_code": "EUR",
                    "price_amount": "12.00",
                    "is_active": True,
                },
            ],
        },
        fixture_name="zoca_catalog.json",
    )

    api_rows = [
        ("20261001", "01001", "", "100", "12", "3", "59.70"),
        ("20261001", "4411", "", "50", "5", "1", "29.90"),
        ("20261001", "HIST-01", "", "30", "2", "1", "15.00"),
        ("20261002", "DUP-SKU", "", "20", "1", "0", "0.00"),
        ("20261002", "999999", "", "10", "0", "0", "0.00"),
    ]

    def _mock_ga4_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(":checkCompatibility"):
            return httpx.Response(
                200,
                json={
                    "dimensionCompatibilities": [
                        {"compatibility": "COMPATIBLE", "dimensionMetadata": {"apiName": "date"}},
                        {"compatibility": "COMPATIBLE", "dimensionMetadata": {"apiName": "itemId"}},
                        {
                            "compatibility": "COMPATIBLE",
                            "dimensionMetadata": {"apiName": "itemVariant"},
                        },
                    ],
                    "metricCompatibilities": [
                        {
                            "compatibility": "COMPATIBLE",
                            "metricMetadata": {"apiName": "itemsViewed"},
                        },
                        {
                            "compatibility": "COMPATIBLE",
                            "metricMetadata": {"apiName": "itemsAddedToCart"},
                        },
                        {
                            "compatibility": "COMPATIBLE",
                            "metricMetadata": {"apiName": "itemsPurchased"},
                        },
                        {
                            "compatibility": "COMPATIBLE",
                            "metricMetadata": {"apiName": "itemRevenue"},
                        },
                    ],
                },
            )
        body = json.loads(request.content.decode("utf-8"))
        offset = int(body["offset"])
        limit = int(body["limit"])
        slice_rows = api_rows[offset : offset + limit]
        return httpx.Response(
            200,
            json={
                "dimensionHeaders": [{"name": "date"}, {"name": "itemId"}, {"name": "itemVariant"}],
                "metricHeaders": [
                    {"name": "itemsViewed"},
                    {"name": "itemsAddedToCart"},
                    {"name": "itemsPurchased"},
                    {"name": "itemRevenue"},
                ],
                "rows": [
                    {
                        "dimensionValues": [{"value": d}, {"value": iid}, {"value": var}],
                        "metricValues": [
                            {"value": v},
                            {"value": atc},
                            {"value": pur},
                            {"value": rev},
                        ],
                    }
                    for d, iid, var, v, atc, pur, rev in slice_rows
                ],
                "rowCount": len(api_rows),
                "metadata": {"currencyCode": "EUR", "timeZone": "Europe/Madrid"},
            },
        )

    ing_repo = SqlAlchemyAnalyticsIngestionRepository(db_manager.session_factory)
    ing_service = AnalyticsIngestionService(ing_repo)
    query_repo = SqlAlchemyAnalyticsQueryRepository(db_manager.session_factory)
    from product_intelligence.domain.auth import PrincipalContext

    query_service = AnalyticsQueryService(
        query_repo,
        default_principal=PrincipalContext.full_readonly_for_tests(),
    )

    client = HttpxGa4DataApiClient(
        token_provider=_TestTokenProvider(),
        transport=httpx.MockTransport(_mock_ga4_handler),
    )
    sync_service = Ga4ReportSyncService(
        client=client,
        ingestion_service=ing_service,
        ingestion_repository=ing_repo,
    )
    cfg = Ga4ConnectorConfig(
        property_code=test_codes["eu_prop"],
        ga4_property_id="987654321",
        display_name="Zoca GA4 Live",
        time_zone="Europe/Madrid",
        currency_code="EUR",
        eligible_source_codes=(test_codes["eu_src"],),
        item_id_strategy="sku_then_external_id",
        page_limit=2,
    )
    result = await sync_service.sync_report(
        cfg,
        date_start=date(2026, 10, 1),
        date_end=date(2026, 10, 2),
    )
    assert result.rows_fetched == 5
    assert result.total_row_count == 5

    props = await query_service.list_properties()
    matching_prop = next(p for p in props if p.property_code == test_codes["eu_prop"])
    assert matching_prop.source_kind == "ga4_data_api"
    assert matching_prop.item_id_strategy == "sku_then_external_id"
    assert matching_prop.total_fact_rows == 5

    summary = await query_service.get_summary(
        property_code=test_codes["eu_prop"],
        date_from=date(2026, 10, 1),
        date_to=date(2026, 10, 2),
    )
    # Source-vs-DB total reconciliation
    assert summary.reported_totals.items_viewed == 210
    assert summary.reported_totals.items_purchased == 5
    assert summary.reported_totals.item_revenue == Decimal("104.60")
    assert summary.attributed_totals.items_viewed == 180
    assert summary.attributed_totals.items_purchased == 5
    assert summary.attributed_totals.item_revenue == Decimal("104.60")
    assert summary.matched_fact_rows == 3
    assert summary.ambiguous_fact_rows == 1
    assert summary.unmatched_fact_rows == 1

    # Now simulate an incomplete retrieval on the same window; existing 5 rows must survive
    def _incomplete_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(":checkCompatibility"):
            return _mock_ga4_handler(request)
        return httpx.Response(
            200,
            json={
                "dimensionHeaders": [{"name": "date"}, {"name": "itemId"}, {"name": "itemVariant"}],
                "metricHeaders": [
                    {"name": "itemsViewed"},
                    {"name": "itemsAddedToCart"},
                    {"name": "itemsPurchased"},
                    {"name": "itemRevenue"},
                ],
                "rows": [],
                "rowCount": 5,
                "metadata": {"currencyCode": "EUR", "timeZone": "Europe/Madrid"},
            },
        )

    incomplete_client = HttpxGa4DataApiClient(
        token_provider=_TestTokenProvider(),
        transport=httpx.MockTransport(_incomplete_handler),
    )
    incomplete_sync = Ga4ReportSyncService(
        client=incomplete_client,
        ingestion_service=ing_service,
        ingestion_repository=ing_repo,
    )
    with pytest.raises(AnalyticsValidationError, match="Incomplete GA4 report retrieval"):
        await incomplete_sync.sync_report(
            cfg,
            date_start=date(2026, 10, 1),
            date_end=date(2026, 10, 2),
        )

    summary_after = await query_service.get_summary(
        property_code=test_codes["eu_prop"],
        date_from=date(2026, 10, 1),
        date_to=date(2026, 10, 2),
    )
    assert summary_after.total_fact_rows == 5
    assert summary_after.reported_totals.item_revenue == Decimal("104.60")
