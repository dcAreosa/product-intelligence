"""PostgreSQL integration tests verifying PIP MCP analytical parity and privacy fences."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import pytest
from mcp import types
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.server.lowlevel import Server
from mcp.shared.memory import create_client_server_memory_streams
from sqlalchemy import delete, select

from product_intelligence.application.ads_queries import AdsQueryService
from product_intelligence.application.ai_evidence_normalizer import AiEvidenceNormalizer
from product_intelligence.application.ai_tool_registry import AiToolRegistry, ToolExecutionSuccess
from product_intelligence.application.analytics_queries import AnalyticsQueryService
from product_intelligence.application.gsc_queries import GscQueryService
from product_intelligence.application.intelligence_service import UnifiedIntelligenceService
from product_intelligence.domain.ads import (
    ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
    compute_ads_product_content_hash,
)
from product_intelligence.domain.ai_analyst import ALLOWED_AI_TOOLS
from product_intelligence.domain.analytics import (
    ACTIVE_GA4_REPORT_DEFINITION,
    compute_ga4_fact_content_hash,
)
from product_intelligence.domain.gsc import (
    ACTIVE_GSC_REPORT_DEFINITION,
    compute_gsc_fact_content_hash,
)
from product_intelligence.infrastructure.config import Settings, validate_test_database_name
from product_intelligence.infrastructure.db.ads_repository import SqlAlchemyAdsQueryRepository
from product_intelligence.infrastructure.db.analytics_repository import (
    SqlAlchemyAnalyticsQueryRepository,
)
from product_intelligence.infrastructure.db.demo_seeder import (
    DEMO_ADS_CODES,
    DEMO_GA4_CODES,
    DEMO_GSC_CODES,
    DEMO_STORE_EU_CODE,
    DEMO_STORE_US_CODE,
    DEMO_WINDOW_END,
    DEMO_WINDOW_START,
    seed_offline_demo_dataset,
)
from product_intelligence.infrastructure.db.gsc_repository import SqlAlchemyGscQueryRepository
from product_intelligence.infrastructure.db.intelligence.ads_reader import (
    SqlAlchemyAdsIntelligenceReader,
)
from product_intelligence.infrastructure.db.intelligence.catalog_reader import (
    SqlAlchemyCatalogIntelligenceReader,
)
from product_intelligence.infrastructure.db.intelligence.ga4_reader import (
    SqlAlchemyGa4IntelligenceReader,
)
from product_intelligence.infrastructure.db.intelligence.gsc_reader import (
    SqlAlchemyGscIntelligenceReader,
)
from product_intelligence.infrastructure.db.intelligence.read_session import (
    SqlAlchemyAnalyticalReadScope,
)
from product_intelligence.infrastructure.db.models import (
    AdsAccountModel,
    AdsCampaignDailyFactModel,
    AdsImportRunModel,
    AdsProductDailyFactModel,
    AnalyticsImportRunModel,
    AnalyticsPropertyModel,
    CanonicalProductModel,
    Ga4ItemDailyFactModel,
    GscImportRunModel,
    GscPageDailyFactModel,
    GscPropertyModel,
    IngestionRunModel,
    LocalizationSyncRunModel,
    MatchCandidateModel,
    ReconciliationDecisionModel,
    SourceCategoryModel,
    SourceProductCategoryModel,
    SourceProductIdentifierHistoryModel,
    SourceProductModel,
    SourceProductUrlAliasModel,
    SourceSystemModel,
)
from product_intelligence.infrastructure.db.session import DatabaseManager
from product_intelligence.infrastructure.mcp.server import McpServerRuntime, build_mcp_server

_TS = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)
_BACKEND_DIR = Path(__file__).resolve().parents[2]


async def _reset_all_tables(db: DatabaseManager) -> None:
    async with db.session_factory() as session, session.begin():
        for model in (
            AdsProductDailyFactModel,
            AdsCampaignDailyFactModel,
            AdsImportRunModel,
            AdsAccountModel,
            Ga4ItemDailyFactModel,
            AnalyticsImportRunModel,
            AnalyticsPropertyModel,
            GscPageDailyFactModel,
            GscImportRunModel,
            GscPropertyModel,
            ReconciliationDecisionModel,
            MatchCandidateModel,
            SourceProductCategoryModel,
            SourceProductUrlAliasModel,
            SourceProductIdentifierHistoryModel,
            SourceProductModel,
            SourceCategoryModel,
            LocalizationSyncRunModel,
            IngestionRunModel,
            CanonicalProductModel,
            SourceSystemModel,
        ):
            await session.execute(delete(model))


async def _seed_demo_and_commercial_zoca_store(db: DatabaseManager) -> dict[str, int]:
    """Seed both synthetic demo data and a commercial Zoca fixture to verify isolation."""
    await _reset_all_tables(db)
    await seed_offline_demo_dataset(db.session_factory)

    fact_date = date(2026, 11, 10)
    zoca_cid = 0

    async with db.session_factory() as session, session.begin():
        zoca_source = SourceSystemModel(
            code="zoca_woocommerce",
            name="Zoca Commercial Test Fixture",
            source_type="woocommerce",
            canonical_hosts=["zoca.es"],
            local_hosts=[],
        )
        zoca_canonical = CanonicalProductModel(
            canonical_slug="zoca-commercial-workstation",
            title="Zoca Commercial Workstation",
        )
        session.add_all([zoca_source, zoca_canonical])
        await session.flush()
        assert zoca_canonical.id is not None
        zoca_cid = zoca_canonical.id

        zoca_product = SourceProductModel(
            source_system_id=zoca_source.id,
            external_id="4824",
            canonical_product_id=zoca_canonical.id,
            sku="FUJI00302",
            title="Zoca Commercial Workstation",
            product_type="simple",
            status="publish",
            stock_status="instock",
            stock_quantity=7,
            price_amount=Decimal("299.00"),
            regular_price_amount=Decimal("299.00"),
            currency="EUR",
            language_code="es",
            category_name="Workstations",
            permalink="https://zoca.es/producto/zoca-commercial-workstation/",
            is_active=True,
            content_hash="zoca-test-4824",
            raw_payload={},
            first_seen_at=_TS,
            last_seen_at=_TS,
            source_modified_at=_TS,
        )
        session.add(zoca_product)
        await session.flush()

        session.add(
            SourceProductUrlAliasModel(
                source_system_id=zoca_source.id,
                source_product_id=zoca_product.id,
                language_code="es",
                normalized_path="/producto/zoca-commercial-workstation/",
                reference_url="https://zoca.es/producto/zoca-commercial-workstation/",
                alias_type="canonical_alias",
                verification_method="test_seed",
                provenance="zoca_woocommerce#4824",
                is_active=True,
            )
        )

        gsc_prop = GscPropertyModel(
            property_code="zoca-gsc",
            display_name="Zoca GSC Commercial",
            site_url="https://zoca.es/",
            canonical_hosts=["zoca.es"],
            snapshot_hosts=[],
            eligible_source_codes=["zoca_woocommerce"],
            search_type="web",
            source_kind="gsc_api",
        )
        session.add(gsc_prop)
        await session.flush()
        gsc_run = GscImportRunModel(
            gsc_property_id=gsc_prop.id,
            report_definition=ACTIVE_GSC_REPORT_DEFINITION,
            fixture_name="zoca_test",
            date_start=DEMO_WINDOW_START,
            date_end=DEMO_WINDOW_END,
            search_type="web",
            data_state="final",
            status="succeeded",
            records_total=1,
            records_created=1,
            finished_at=_TS,
        )
        session.add(gsc_run)
        await session.flush()
        reported_pos = Decimal("4.500")
        session.add(
            GscPageDailyFactModel(
                gsc_property_id=gsc_prop.id,
                last_import_run_id=gsc_run.id,
                report_definition=ACTIVE_GSC_REPORT_DEFINITION,
                report_date=fact_date,
                search_type="web",
                raw_page_url="https://zoca.es/producto/zoca-commercial-workstation/",
                normalized_path="/producto/zoca-commercial-workstation/",
                clicks=42,
                impressions=840,
                reported_position=reported_pos,
                position_impressions_sum=reported_pos * Decimal("840"),
                content_hash=compute_gsc_fact_content_hash(
                    report_date=fact_date,
                    search_type="web",
                    raw_page_url="https://zoca.es/producto/zoca-commercial-workstation/",
                    clicks=42,
                    impressions=840,
                    reported_position=reported_pos,
                ),
            )
        )

        ga4_prop = AnalyticsPropertyModel(
            property_code="zoca-ga4",
            ga4_property_id="100000010",
            display_name="Zoca GA4 Commercial",
            time_zone="Europe/Madrid",
            currency_code="EUR",
            eligible_source_codes=["zoca_woocommerce"],
            item_id_strategy="sku",
            source_kind="ga4_data_api",
            lifecycle_status="active",
            is_preferred=True,
            config_version=1,
        )
        session.add(ga4_prop)
        await session.flush()
        ga4_run = AnalyticsImportRunModel(
            property_id=ga4_prop.id,
            report_definition=ACTIVE_GA4_REPORT_DEFINITION,
            fixture_name="zoca_test",
            currency_code="EUR",
            date_start=DEMO_WINDOW_START,
            date_end=DEMO_WINDOW_END,
            status="succeeded",
            records_total=1,
            records_created=1,
            finished_at=_TS,
        )
        session.add(ga4_run)
        await session.flush()
        session.add(
            Ga4ItemDailyFactModel(
                property_id=ga4_prop.id,
                last_import_run_id=ga4_run.id,
                report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                report_date=fact_date,
                item_id="FUJI00302",
                item_variant="fuji00302",
                normalized_item_variant="fuji00302",
                currency_code="EUR",
                items_viewed=100,
                items_added_to_cart=15,
                items_purchased=5,
                item_revenue=Decimal("1495.00"),
                content_hash=compute_ga4_fact_content_hash(
                    report_date=fact_date,
                    item_id="FUJI00302",
                    normalized_item_variant="fuji00302",
                    currency_code="EUR",
                    items_viewed=100,
                    items_added_to_cart=15,
                    items_purchased=5,
                    item_revenue=Decimal("1495.00"),
                ),
            )
        )

        ads_acct = AdsAccountModel(
            account_code="zoca-ads",
            customer_id="1234567890",
            display_name="Zoca Ads Commercial",
            currency_code="EUR",
            time_zone="Europe/Madrid",
            eligible_source_codes=["zoca_woocommerce"],
            merchant_ids=["100000001"],
            item_id_strategy="sku",
            source_kind="google_ads_api",
            lifecycle_status="active",
            is_preferred=True,
            config_version=1,
        )
        session.add(ads_acct)
        await session.flush()
        ads_run = AdsImportRunModel(
            account_id=ads_acct.id,
            report_type="product",
            report_definition=ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
            date_start=DEMO_WINDOW_START,
            date_end=DEMO_WINDOW_END,
            currency_code="EUR",
            status="succeeded",
            records_total=1,
            records_created=1,
            finished_at=_TS,
        )
        session.add(ads_run)
        await session.flush()
        session.add(
            AdsProductDailyFactModel(
                account_id=ads_acct.id,
                last_import_run_id=ads_run.id,
                report_definition=ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
                report_date=fact_date,
                campaign_id="camp-1",
                campaign_name="Zoca Shopping",
                advertising_channel_type="SHOPPING",
                merchant_id="100000001",
                product_item_id="FUJI00302",
                raw_product_item_id="FUJI00302",
                normalized_sku="fuji00302",
                product_language="es",
                raw_product_language="es",
                product_feed_label="es",
                raw_feed_label="es",
                currency_code="EUR",
                impressions=300,
                clicks=20,
                cost_micros=30_000_000,
                conversions=Decimal("2.000000"),
                conversions_value=Decimal("598.000000"),
                content_hash=compute_ads_product_content_hash(
                    report_date=fact_date,
                    campaign_id="camp-1",
                    campaign_name="Zoca Shopping",
                    advertising_channel_type="SHOPPING",
                    merchant_id="100000001",
                    product_item_id="FUJI00302",
                    product_language="es",
                    product_feed_label="es",
                    currency_code="EUR",
                    impressions=300,
                    clicks=20,
                    cost_micros=30_000_000,
                    conversions=Decimal("2.000000"),
                    conversions_value=Decimal("598.000000"),
                ),
            )
        )

    async with db.session_factory() as session:
        products = {
            row.external_id: row
            for row in (await session.scalars(select(SourceProductModel))).all()
        }
        assert products["9001"].canonical_product_id is not None
        assert products["9002"].canonical_product_id is not None
        assert products["9003"].canonical_product_id is not None
        assert products["9005"].canonical_product_id is not None
        assert products["9008"].canonical_product_id is not None
        assert products["9501"].canonical_product_id is not None
        return {
            "pro1_eu": products["9001"].canonical_product_id,
            "pro2_eu": products["9002"].canonical_product_id,
            "zero_eu": products["9003"].canonical_product_id,
            "ssd_eu": products["9005"].canonical_product_id,
            "legacy_usd_eu": products["9008"].canonical_product_id,
            "pro1_us": products["9501"].canonical_product_id,
            "zoca_cid": zoca_cid,
        }


def _direct_registry(settings: Settings, db: DatabaseManager) -> AiToolRegistry:
    wp = settings.analytical_window_policy()
    to_ms = settings.analytical_statement_timeout_ms
    return AiToolRegistry(
        intelligence_service=UnifiedIntelligenceService.from_readers(
            read_scope=SqlAlchemyAnalyticalReadScope(
                db.session_factory, statement_timeout_ms=to_ms
            ),
            catalog_reader=SqlAlchemyCatalogIntelligenceReader(),
            gsc_reader=SqlAlchemyGscIntelligenceReader(),
            ga4_reader=SqlAlchemyGa4IntelligenceReader(),
            ads_reader=SqlAlchemyAdsIntelligenceReader(),
            window_policy=wp,
        ),
        gsc_service=GscQueryService(
            repository=SqlAlchemyGscQueryRepository(db.session_factory, statement_timeout_ms=to_ms),
            window_policy=wp,
        ),
        analytics_service=AnalyticsQueryService(
            repository=SqlAlchemyAnalyticsQueryRepository(
                db.session_factory, statement_timeout_ms=to_ms
            ),
            window_policy=wp,
        ),
        ads_service=AdsQueryService(
            repository=SqlAlchemyAdsQueryRepository(db.session_factory, statement_timeout_ms=to_ms),
            window_policy=wp,
        ),
        normalizer=AiEvidenceNormalizer(
            max_payload_bytes=settings.ai_analyst_max_evidence_payload_bytes
        ),
        window_policy=wp,
    )


async def _with_mcp_session(settings: Settings, fn: Any) -> None:
    server: Server[McpServerRuntime] = build_mcp_server(settings=settings)
    async with create_client_server_memory_streams() as (
        (client_read, client_write),
        (server_read, server_write),
    ):
        server_task = asyncio.create_task(
            server.run(server_read, server_write, server.create_initialization_options())
        )
        try:
            async with ClientSession(client_read, client_write) as session:
                await session.initialize()
                await fn(session)
        finally:
            await client_write.aclose()
            await asyncio.wait_for(server_task, timeout=10.0)


@pytest.mark.asyncio
async def test_mcp_postgres_synthetic_demo_analytical_parity_and_commercial_fence() -> None:
    base_settings = Settings()
    db = DatabaseManager(base_settings.database_url)
    try:
        ids = await _seed_demo_and_commercial_zoca_store(db)
        mcp_settings = Settings(
            postgres_db=base_settings.postgres_db,
            auth_mode="local_dev",
            ai_mcp_allow_real_data=False,
        )
        direct_registry = _direct_registry(mcp_settings, db)
        clamped_principal = mcp_settings.resolve_mcp_principal()

        async def _verify(session: ClientSession) -> None:
            ctx_res = await session.call_tool("get_intelligence_context", {})
            assert ctx_res.is_error is False
            ctx_json = json.loads(cast(types.TextContent, ctx_res.content[0]).text)
            source_codes = {s["code"] for s in ctx_json["data"]["sources"]}
            assert source_codes == {DEMO_STORE_EU_CODE, DEMO_STORE_US_CODE}
            assert "zoca_woocommerce" not in source_codes

            d_from = DEMO_WINDOW_START.isoformat()
            d_to = DEMO_WINDOW_END.isoformat()
            search_args: dict[str, Any] = {
                "source_code": DEMO_STORE_EU_CODE,
                "date_from": d_from,
                "date_to": d_to,
                "page_size": 25,
            }
            search_res = await session.call_tool("search_unified_products", search_args)
            assert search_res.is_error is False
            search_json = json.loads(cast(types.TextContent, search_res.content[0]).text)
            skus = {item["sku"] for item in search_json["data"]["items"]}
            assert "DEMO-PRO-001" in skus
            assert "FUJI00302" not in skus

            direct_search = await direct_registry.execute_tool(
                call_id=search_json["call_id"],
                tool_name="search_unified_products",
                raw_arguments=search_args,
                principal=clamped_principal,
            )
            assert isinstance(direct_search, ToolExecutionSuccess)
            assert search_json == json.loads(direct_search.payload.serialized_json)

            perf_res = await session.call_tool(
                "get_product_performance",
                {
                    "canonical_product_id": ids["pro1_eu"],
                    "source_code": DEMO_STORE_EU_CODE,
                    "date_from": d_from,
                    "date_to": d_to,
                },
            )
            assert perf_res.is_error is False
            perf_json = json.loads(cast(types.TextContent, perf_res.content[0]).text)
            assert perf_json["data"]["gsc"]["metrics"]["gsc_clicks"]["value"] == 90
            assert perf_json["data"]["ga4"]["metrics"]["ga4_items_purchased"]["value"] == 6
            assert perf_json["data"]["ads"]["metrics"]["ads_cost"]["value"] == "45"

            ambig_res = await session.call_tool(
                "get_product_performance",
                {
                    "canonical_product_id": ids["ssd_eu"],
                    "source_code": DEMO_STORE_EU_CODE,
                    "date_from": d_from,
                    "date_to": d_to,
                },
            )
            assert ambig_res.is_error is False
            ambig_json = json.loads(cast(types.TextContent, ambig_res.content[0]).text)
            assert (
                ambig_json["data"]["ga4"]["metrics"]["ga4_items_purchased"]["status"]
                == "ambiguous_identity"
            )
            assert (
                ambig_json["data"]["ads"]["metrics"]["ads_cost"]["status"] == "ambiguous_identity"
            )

            cmp_prod = await session.call_tool(
                "compare_products",
                {
                    "source_code": DEMO_STORE_EU_CODE,
                    "canonical_product_ids": [ids["pro1_eu"], ids["pro2_eu"]],
                    "date_from": d_from,
                    "date_to": d_to,
                },
            )
            assert cmp_prod.is_error is False

            cmp_per = await session.call_tool(
                "compare_periods",
                {
                    "source_code": DEMO_STORE_EU_CODE,
                    "canonical_product_ids": [ids["pro1_eu"]],
                    "date_from": "2026-11-02",
                    "date_to": "2026-11-15",
                },
            )
            assert cmp_per.is_error is False

            cmp_cohort = await session.call_tool(
                "compare_cohort",
                {
                    "source_code": DEMO_STORE_EU_CODE,
                    "target_canonical_product_id": ids["pro1_eu"],
                    "cohort_type": "same_category",
                    "external_category_id": "cat-eu-laptops",
                    "date_from": d_from,
                    "date_to": d_to,
                },
            )
            assert cmp_cohort.is_error is False, cmp_cohort.content

            for channel, prop in (
                ("gsc", DEMO_GSC_CODES[0]),
                ("ga4", DEMO_GA4_CODES[0]),
                ("ads", DEMO_ADS_CODES[0]),
            ):
                ch_res = await session.call_tool(
                    "get_channel_overview",
                    {
                        "channel": channel,
                        "code": prop,
                        "date_from": d_from,
                        "date_to": "2026-11-15" if channel == "gsc" else d_to,
                    },
                )
                assert ch_res.is_error is False, f"{channel}/{prop} failed: {ch_res.content}"

            for bad_tool, bad_args in (
                ("get_intelligence_context", {"source_code": "zoca_woocommerce"}),
                (
                    "get_channel_overview",
                    {
                        "channel": "ga4",
                        "code": "zoca-ga4",
                        "date_from": d_from,
                        "date_to": d_to,
                    },
                ),
                (
                    "get_channel_overview",
                    {
                        "channel": "ads",
                        "code": "zoca-ads",
                        "date_from": d_from,
                        "date_to": d_to,
                    },
                ),
                (
                    "get_product_performance",
                    {
                        "canonical_product_id": ids["zoca_cid"],
                        "source_code": "zoca_woocommerce",
                        "date_from": d_from,
                        "date_to": d_to,
                    },
                ),
            ):
                blocked = await session.call_tool(bad_tool, bad_args)
                assert blocked.is_error is True
                assert (
                    cast(dict[str, Any], blocked.structured_content)["error_category"]
                    == "unauthorized_or_incompatible_scope"
                )

            cross_store = await session.call_tool(
                "get_product_performance",
                {
                    "canonical_product_id": ids["zoca_cid"],
                    "source_code": DEMO_STORE_EU_CODE,
                    "date_from": d_from,
                    "date_to": d_to,
                },
            )
            assert cross_store.is_error is True
            assert (
                cast(dict[str, Any], cross_store.structured_content)["error_category"]
                == "unavailable_observations"
            )

        await _with_mcp_session(mcp_settings, _verify)
    finally:
        await db.dispose()


@pytest.mark.asyncio
async def test_mcp_postgres_token_mode_allows_explicit_commercial_scope_and_isolates_others() -> (
    None
):
    base_settings = Settings()
    db = DatabaseManager(base_settings.database_url)
    try:
        ids = await _seed_demo_and_commercial_zoca_store(db)
        token_settings = Settings(
            postgres_db=base_settings.postgres_db,
            auth_mode="token",
            api_auth_tokens_json=json.dumps(
                [
                    {
                        "token": "zoca-mcp-readonly-token",
                        "principal_id": "zoca-mcp-operator",
                        "role": "scoped_analyst",
                        "allowed_source_codes": ["zoca_woocommerce"],
                        "allowed_gsc_properties": ["zoca-gsc"],
                        "allowed_ga4_properties": ["zoca-ga4"],
                        "allowed_ads_accounts": ["zoca-ads"],
                        "allow_all_scopes": False,
                        "read_only": True,
                    }
                ]
            ),
            ai_mcp_auth_token="zoca-mcp-readonly-token",
            ai_mcp_allow_real_data=True,
        )

        async def _verify(session: ClientSession) -> None:
            res_ok = await session.call_tool(
                "get_product_performance",
                {
                    "canonical_product_id": ids["zoca_cid"],
                    "source_code": "zoca_woocommerce",
                    "date_from": DEMO_WINDOW_START.isoformat(),
                    "date_to": DEMO_WINDOW_END.isoformat(),
                },
            )
            assert res_ok.is_error is False
            perf = json.loads(cast(types.TextContent, res_ok.content[0]).text)
            assert perf["data"]["gsc"]["metrics"]["gsc_clicks"]["value"] == 42

            res_denied = await session.call_tool(
                "get_intelligence_context", {"source_code": DEMO_STORE_US_CODE}
            )
            assert res_denied.is_error is True
            assert (
                cast(dict[str, Any], res_denied.structured_content)["error_category"]
                == "unauthorized_or_incompatible_scope"
            )

        await _with_mcp_session(token_settings, _verify)
    finally:
        await db.dispose()


@pytest.mark.asyncio
async def test_mcp_stdio_subprocess_executes_demo_tools_against_test_postgres(
    tmp_path: Path,
) -> None:
    base_settings = Settings()
    db = DatabaseManager(base_settings.database_url)
    try:
        ids = await _seed_demo_and_commercial_zoca_store(db)
    finally:
        await db.dispose()

    test_db = validate_test_database_name(
        os.environ.get("TEST_POSTGRES_DB", "product_intelligence_test")
    )
    env = dict(os.environ)
    env["POSTGRES_DB"] = test_db
    env["AI_MCP_ALLOW_REAL_DATA"] = "false"

    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "product_intelligence.cli", "serve-mcp"],
        cwd=_BACKEND_DIR,
        env=env,
    )
    stderr_log = tmp_path / "mcp_int_stderr.log"
    with stderr_log.open("w+", encoding="utf-8") as stderr_file:
        async with (
            stdio_client(params, errlog=stderr_file) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()
            listed = await session.list_tools()
            assert tuple(t.name for t in listed.tools) == ALLOWED_AI_TOOLS

            perf = await session.call_tool(
                "get_product_performance",
                {
                    "canonical_product_id": ids["pro1_eu"],
                    "source_code": DEMO_STORE_EU_CODE,
                    "date_from": DEMO_WINDOW_START.isoformat(),
                    "date_to": DEMO_WINDOW_END.isoformat(),
                },
            )
            assert perf.is_error is False
            perf_json = json.loads(cast(types.TextContent, perf.content[0]).text)
            assert perf_json["data"]["ga4"]["metrics"]["ga4_items_purchased"]["value"] == 6
