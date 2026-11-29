"""PostgreSQL and FastAPI HTTP integration tests for the Local AI Analyst foundation."""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from product_intelligence.domain.ads import (
    ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
    compute_ads_product_content_hash,
)
from product_intelligence.domain.ai_analyst import (
    AiChatMessage,
    AiToolDefinition,
    LlmCompletionResponse,
    LlmProposedToolCall,
    LlmProviderCapabilities,
    LocalLlmClient,
    LocalLlmTimeoutError,
)
from product_intelligence.domain.analytics import (
    ACTIVE_GA4_REPORT_DEFINITION,
    compute_ga4_fact_content_hash,
)
from product_intelligence.domain.gsc import (
    ACTIVE_GSC_REPORT_DEFINITION,
    compute_gsc_fact_content_hash,
)
from product_intelligence.infrastructure.config import get_settings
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
    SourceCategoryModel,
    SourceProductCategoryModel,
    SourceProductIdentifierHistoryModel,
    SourceProductModel,
    SourceProductUrlAliasModel,
    SourceSystemModel,
)
from product_intelligence.infrastructure.db.session import DatabaseManager
from product_intelligence.infrastructure.llm import (
    LlamaCppClientConfig,
    LlamaCppHttpClient,
    OpenAiResponsesClientConfig,
    OpenAiResponsesHttpClient,
)
from product_intelligence.main import create_app


class _SequenceFakeLlm(LocalLlmClient):
    def __init__(self, turns: Sequence[LlmCompletionResponse]) -> None:
        self._turns = list(turns)
        self._idx = 0

    @property
    def provider_name(self) -> str:
        return "integration_fake_llm"

    @property
    def capabilities(self) -> LlmProviderCapabilities:
        return LlmProviderCapabilities(
            provider_kind="local_llama_cpp",
            supports_tool_calling=True,
            max_context_tokens=8192,
            is_remote=False,
        )

    async def chat_completion(
        self,
        *,
        messages: Sequence[AiChatMessage],
        tools: Sequence[AiToolDefinition],
        max_tokens: int,
        temperature: float = 0.0,
        timeout_seconds: float = 30.0,
    ) -> LlmCompletionResponse:
        if self._idx >= len(self._turns):
            return LlmCompletionResponse(content="Complete.", model_id="fake-q4")
        out = self._turns[self._idx]
        self._idx += 1
        return out


async def _seed_ai_integration_fixture(db: DatabaseManager) -> dict[str, int]:
    now = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)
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
            MatchCandidateModel,
            LocalizationSyncRunModel,
            SourceProductUrlAliasModel,
            SourceProductIdentifierHistoryModel,
            SourceProductCategoryModel,
            SourceCategoryModel,
            SourceProductModel,
            CanonicalProductModel,
            IngestionRunModel,
            SourceSystemModel,
        ):
            await session.execute(delete(model))

        zoca = SourceSystemModel(
            code="zoca_woocommerce",
            name="Zoca WooCommerce (B2C)",
            source_type="woocommerce_rest",
            canonical_hosts=["zoca.es", "www.zoca.es"],
            local_hosts=["zoca-local.ddev.site"],
        )
        digalco = SourceSystemModel(
            code="digalco_woocommerce",
            name="Digalco WooCommerce (B2B)",
            source_type="woocommerce_rest",
            canonical_hosts=["digalco.com"],
            local_hosts=["digalco-local.ddev.site"],
        )
        session.add_all([zoca, digalco])
        await session.flush()

        run_z = IngestionRunModel(
            source_system_id=zoca.id,
            fixture_name="zoca.json",
            status="succeeded",
            records_total=3,
            started_at=now,
            finished_at=now,
        )
        run_d = IngestionRunModel(
            source_system_id=digalco.id,
            fixture_name="digalco.json",
            status="succeeded",
            records_total=1,
            started_at=now,
            finished_at=now,
        )
        session.add_all([run_z, run_d])
        await session.flush()

        cp_fuji = CanonicalProductModel(canonical_slug="fuji-esprimo", title="Fujitsu Esprimo P920")
        cp_ssd_a = CanonicalProductModel(canonical_slug="ssd-976", title="SSD 480GB SATA A")
        cp_ssd_b = CanonicalProductModel(canonical_slug="ssd-977", title="SSD 480GB SATA B")
        cp_dig = CanonicalProductModel(canonical_slug="dig-hd320", title="Digalco HDD 320GB")
        session.add_all([cp_fuji, cp_ssd_a, cp_ssd_b, cp_dig])
        await session.flush()

        sp_fuji = SourceProductModel(
            source_system_id=zoca.id,
            canonical_product_id=cp_fuji.id,
            external_id="4824",
            sku="FUJI00302",
            title="Fujitsu Esprimo P920",
            status="publish",
            product_type="simple",
            price_amount=Decimal("189.00"),
            currency="EUR",
            stock_status="instock",
            category_name="Ordenadores",
            permalink="https://zoca.es/producto/fuji-esprimo/",
            content_hash="h_fuji",
            first_seen_at=now,
            last_seen_at=now,
            last_imported_run_id=run_z.id,
            language_code="es",
            is_active=True,
            raw_payload={},
        )
        sp_ssd_a = SourceProductModel(
            source_system_id=zoca.id,
            canonical_product_id=cp_ssd_a.id,
            external_id="976",
            sku="SSD480SATA25",
            title="SSD 480GB SATA A",
            status="publish",
            product_type="simple",
            price_amount=Decimal("55.00"),
            currency="EUR",
            stock_status="outofstock",
            category_name="Discos",
            permalink="https://zoca.es/producto/ssd-976/",
            content_hash="h_ssd_a",
            first_seen_at=now,
            last_seen_at=now,
            last_imported_run_id=run_z.id,
            language_code="es",
            is_active=True,
            raw_payload={},
        )
        sp_ssd_b = SourceProductModel(
            source_system_id=zoca.id,
            canonical_product_id=cp_ssd_b.id,
            external_id="977",
            sku="SSD480SATA25",
            title="SSD 480GB SATA B",
            status="publish",
            product_type="simple",
            price_amount=Decimal("64.00"),
            currency="EUR",
            stock_status="instock",
            category_name="Discos",
            permalink="https://zoca.es/producto/ssd-977/",
            content_hash="h_ssd_b",
            first_seen_at=now,
            last_seen_at=now,
            last_imported_run_id=run_z.id,
            language_code="es",
            is_active=True,
            raw_payload={},
        )
        sp_dig = SourceProductModel(
            source_system_id=digalco.id,
            canonical_product_id=cp_dig.id,
            external_id="5952",
            sku="HD320STA-72",
            title="Digalco HDD 320GB",
            status="publish",
            product_type="simple",
            price_amount=Decimal("22.00"),
            currency="EUR",
            stock_status="instock",
            category_name="Discos",
            permalink="https://digalco.com/tienda/hd320/",
            content_hash="h_dig",
            first_seen_at=now,
            last_seen_at=now,
            last_imported_run_id=run_d.id,
            language_code="es",
            is_active=True,
            raw_payload={},
        )
        session.add_all([sp_fuji, sp_ssd_a, sp_ssd_b, sp_dig])
        await session.flush()

        gsc_prop = GscPropertyModel(
            property_code="zoca-gsc",
            site_url="https://zoca.es/",
            display_name="Zoca GSC",
            search_type="web",
            source_kind="gsc_api",
            eligible_source_codes=["zoca_woocommerce"],
            canonical_hosts=["zoca.es", "www.zoca.es"],
            snapshot_hosts=["zoca-local.ddev.site"],
        )
        session.add(gsc_prop)
        await session.flush()
        gsc_run = GscImportRunModel(
            gsc_property_id=gsc_prop.id,
            report_definition=ACTIVE_GSC_REPORT_DEFINITION,
            fixture_name="gsc_api:https://zoca.es/",
            date_start=date(2026, 11, 10),
            date_end=date(2026, 11, 15),
            search_type="web",
            data_state="final",
            status="succeeded",
            records_total=1,
            started_at=now,
            finished_at=now,
        )
        session.add(gsc_run)
        await session.flush()
        session.add(
            GscPageDailyFactModel(
                gsc_property_id=gsc_prop.id,
                last_import_run_id=gsc_run.id,
                report_definition=ACTIVE_GSC_REPORT_DEFINITION,
                report_date=date(2026, 11, 15),
                search_type="web",
                raw_page_url="https://zoca.es/producto/fuji-esprimo/",
                normalized_path="/producto/fuji-esprimo/",
                clicks=19,
                impressions=410,
                reported_position=Decimal("8.2000"),
                position_impressions_sum=Decimal("155.8000"),
                content_hash=compute_gsc_fact_content_hash(
                    report_date=date(2026, 11, 15),
                    search_type="web",
                    raw_page_url="https://zoca.es/producto/fuji-esprimo/",
                    clicks=19,
                    impressions=410,
                    reported_position=Decimal("8.2000"),
                ),
            )
        )

        ga4_prop = AnalyticsPropertyModel(
            property_code="zoca-ga4",
            ga4_property_id="100000010",
            display_name="Zoca GA4",
            time_zone="Europe/Madrid",
            currency_code="EUR",
            eligible_source_codes=["zoca_woocommerce"],
            item_id_strategy="sku",
            source_kind="ga4_data_api",
            lifecycle_status="active",
            is_preferred=True,
        )
        session.add(ga4_prop)
        await session.flush()
        ga4_run = AnalyticsImportRunModel(
            property_id=ga4_prop.id,
            report_definition=ACTIVE_GA4_REPORT_DEFINITION,
            fixture_name="ga4_live",
            currency_code="EUR",
            date_start=date(2026, 11, 10),
            date_end=date(2026, 11, 22),
            status="succeeded",
            records_total=1,
            quality_metadata={},
            started_at=now,
            finished_at=now,
        )
        session.add(ga4_run)
        await session.flush()
        session.add_all(
            [
                Ga4ItemDailyFactModel(
                    property_id=ga4_prop.id,
                    last_import_run_id=ga4_run.id,
                    report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                    report_date=date(2026, 11, 22),
                    item_id="FUJI00302",
                    item_variant=None,
                    normalized_item_variant="",
                    currency_code="EUR",
                    items_viewed=62,
                    items_added_to_cart=3,
                    items_purchased=2,
                    item_revenue=Decimal("378.00"),
                    content_hash=compute_ga4_fact_content_hash(
                        report_date=date(2026, 11, 22),
                        item_id="FUJI00302",
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=62,
                        items_added_to_cart=3,
                        items_purchased=2,
                        item_revenue=Decimal("378.00"),
                    ),
                ),
                Ga4ItemDailyFactModel(
                    property_id=ga4_prop.id,
                    last_import_run_id=ga4_run.id,
                    report_definition=ACTIVE_GA4_REPORT_DEFINITION,
                    report_date=date(2026, 11, 22),
                    item_id="SSD480SATA25",
                    item_variant=None,
                    normalized_item_variant="",
                    currency_code="EUR",
                    items_viewed=15,
                    items_added_to_cart=1,
                    items_purchased=0,
                    item_revenue=Decimal("0.00"),
                    content_hash=compute_ga4_fact_content_hash(
                        report_date=date(2026, 11, 22),
                        item_id="SSD480SATA25",
                        normalized_item_variant="",
                        currency_code="EUR",
                        items_viewed=15,
                        items_added_to_cart=1,
                        items_purchased=0,
                        item_revenue=Decimal("0.00"),
                    ),
                ),
            ]
        )

        ads_acc = AdsAccountModel(
            account_code="zoca-ads",
            customer_id="1234567890",
            display_name="Zoca Google Ads",
            currency_code="EUR",
            time_zone="Europe/Madrid",
            eligible_source_codes=["zoca_woocommerce"],
            merchant_ids=["100000001"],
            item_id_strategy="sku",
            source_kind="google_ads_api",
            lifecycle_status="active",
            is_preferred=True,
        )
        session.add(ads_acc)
        await session.flush()
        ads_run = AdsImportRunModel(
            account_id=ads_acc.id,
            report_type="product",
            report_definition=ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
            date_start=date(2026, 11, 10),
            date_end=date(2026, 11, 22),
            currency_code="EUR",
            status="succeeded",
            records_total=1,
            quality_metadata={},
            started_at=now,
            finished_at=now,
        )
        session.add(ads_run)
        await session.flush()
        session.add_all(
            [
                AdsProductDailyFactModel(
                    account_id=ads_acc.id,
                    last_import_run_id=ads_run.id,
                    report_definition=ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
                    report_date=date(2026, 11, 22),
                    campaign_id="camp-1",
                    campaign_name="Shopping ES",
                    advertising_channel_type="PERFORMANCE_MAX",
                    merchant_id="100000001",
                    product_language="es",
                    product_feed_label="ES",
                    product_item_id="FUJI00302",
                    normalized_sku="FUJI00302",
                    currency_code="EUR",
                    impressions=1200,
                    clicks=231,
                    cost_micros=184_500_000,
                    conversions=Decimal("2.000000"),
                    conversions_value=Decimal("750.000000"),
                    content_hash=compute_ads_product_content_hash(
                        report_date=date(2026, 11, 22),
                        campaign_id="camp-1",
                        campaign_name="Shopping ES",
                        advertising_channel_type="PERFORMANCE_MAX",
                        merchant_id="100000001",
                        product_item_id="FUJI00302",
                        product_language="es",
                        product_feed_label="ES",
                        currency_code="EUR",
                        impressions=1200,
                        clicks=231,
                        cost_micros=184_500_000,
                        conversions=Decimal("2.000000"),
                        conversions_value=Decimal("750.000000"),
                    ),
                ),
                AdsProductDailyFactModel(
                    account_id=ads_acc.id,
                    last_import_run_id=ads_run.id,
                    report_definition=ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
                    report_date=date(2026, 11, 22),
                    campaign_id="camp-1",
                    campaign_name="Shopping ES",
                    advertising_channel_type="PERFORMANCE_MAX",
                    merchant_id="100000001",
                    product_language="es",
                    product_feed_label="ES",
                    product_item_id="SSD480SATA25",
                    normalized_sku="SSD480SATA25",
                    currency_code="EUR",
                    impressions=300,
                    clicks=12,
                    cost_micros=9_000_000,
                    conversions=Decimal("0.000000"),
                    conversions_value=Decimal("0.000000"),
                    content_hash=compute_ads_product_content_hash(
                        report_date=date(2026, 11, 22),
                        campaign_id="camp-1",
                        campaign_name="Shopping ES",
                        advertising_channel_type="PERFORMANCE_MAX",
                        merchant_id="100000001",
                        product_item_id="SSD480SATA25",
                        product_language="es",
                        product_feed_label="ES",
                        currency_code="EUR",
                        impressions=300,
                        clicks=12,
                        cost_micros=9_000_000,
                        conversions=Decimal("0.000000"),
                        conversions_value=Decimal("0.000000"),
                    ),
                ),
            ]
        )
    return {"fuji_cid": cp_fuji.id, "ssd_a_cid": cp_ssd_a.id, "dig_cid": cp_dig.id}


@pytest.fixture
async def ai_db() -> AsyncIterator[tuple[DatabaseManager, dict[str, int]]]:
    settings = get_settings()
    db_manager = DatabaseManager(settings.database_url)
    ids = await _seed_ai_integration_fixture(db_manager)
    try:
        yield db_manager, ids
    finally:
        await db_manager.dispose()


@pytest.mark.asyncio
async def test_ai_analyst_http_executes_real_postgres_tools_with_partial_gsc_and_ambiguous_sku(
    ai_db: tuple[DatabaseManager, dict[str, int]],
) -> None:
    db_manager, ids = ai_db
    app = create_app()
    app.state.db_manager = db_manager
    app.state.ai_llm_client = _SequenceFakeLlm(
        [
            LlmCompletionResponse(
                content=None,
                tool_calls=(
                    LlmProposedToolCall(
                        call_id="t1",
                        tool_name="get_product_performance",
                        arguments={
                            "canonical_product_id": ids["fuji_cid"],
                            "source_code": "zoca_woocommerce",
                            "gsc_property_code": "zoca-gsc",
                            "ga4_property_code": "zoca-ga4",
                            "ads_account_code": "zoca-ads",
                            "date_from": "2026-11-10",
                            "date_to": "2026-11-22",
                            "include_daily_trends": False,
                        },
                    ),
                ),
                model_id="fake-q4",
            ),
            LlmCompletionResponse(
                content=(
                    "FUJI00302 had 19 organic clicks in GSC (partial: 2026-11-10..2026-11-15; "
                    "2026-11-16..2026-11-22 outside coverage), 62 GA4 views / 2 purchases, "
                    "and 184.50 EUR Google Ads spend."
                ),
                model_id="fake-q4",
            ),
        ]
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/intelligence/analyst/query",
            headers={"X-Request-ID": "ai-integ-01"},
            json={
                "question": "Inspect FUJI00302 across GSC, GA4, and Google Ads.",
                "source_code": "zoca_woocommerce",
                "canonical_product_id": ids["fuji_cid"],
                "date_from": "2026-11-10",
                "date_to": "2026-11-22",
            },
        )
    assert resp.status_code == 200
    assert resp.headers["X-Request-ID"] == "ai-integ-01"
    body = resp.json()
    assert body["execution_status"] == "completed"
    assert len(body["executed_tools"]) == 1
    assert body["executed_tools"][0]["status"] == "ok"
    assert body["executed_tools"][0]["payload_bytes"] <= 8192
    cov_by_sys = {p["source_system"]: p for p in body["periods_analyzed"]}
    assert cov_by_sys["gsc"]["status"] == "partial"
    assert cov_by_sys["ga4"]["status"] == "complete"
    assert cov_by_sys["google_ads"]["status"] == "complete"

    # Duplicate-SKU SSD480SATA25 returns ambiguous_identity without converting missing metrics to 0
    app.state.ai_llm_client = _SequenceFakeLlm(
        [
            LlmCompletionResponse(
                content=None,
                tool_calls=(
                    LlmProposedToolCall(
                        call_id="t_amb",
                        tool_name="search_unified_products",
                        arguments={
                            "source_code": "zoca_woocommerce",
                            "q": "SSD480SATA25",
                            "date_from": "2026-11-10",
                            "date_to": "2026-11-22",
                            "page_size": 10,
                        },
                    ),
                ),
            ),
            LlmCompletionResponse(
                content="SSD480SATA25 matches two distinct products; GA4/Ads metrics are withheld."
            ),
        ]
    )
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        amb_resp = await client.post(
            "/api/v1/intelligence/analyst/query",
            json={
                "question": "Show SSD480SATA25 metrics in Zoca",
                "source_code": "zoca_woocommerce",
            },
        )
    assert amb_resp.status_code == 200
    amb_body = amb_resp.json()
    withheld_metrics = [
        m
        for m in amb_body["supporting_metrics"]
        if m["metric_id"] in ("ads_cost", "ga4_items_viewed")
    ]
    assert withheld_metrics
    assert all(m["status"] == "ambiguous_identity" and m["value"] is None for m in withheld_metrics)


@pytest.mark.asyncio
async def test_ai_analyst_auth_and_error_contracts(
    ai_db: tuple[DatabaseManager, dict[str, int]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_manager, ids = ai_db
    tokens = json.dumps(
        [
            {
                "token": "digalco-secret-token",
                "principal_id": "digalco-user",
                "role": "scoped_analyst",
                "allowed_source_codes": ["digalco_woocommerce"],
            },
            {
                "token": "zoca-secret-token",
                "principal_id": "zoca-user",
                "role": "scoped_analyst",
                "allowed_source_codes": ["zoca_woocommerce"],
                "allowed_gsc_properties": ["zoca-gsc"],
                "allowed_ga4_properties": ["zoca-ga4"],
                "allowed_ads_accounts": ["zoca-ads"],
            },
        ]
    )
    monkeypatch.setenv("AUTH_MODE", "token")
    monkeypatch.setenv("API_AUTH_TOKENS_JSON", tokens)
    get_settings.cache_clear()
    try:
        app = create_app()
        app.state.db_manager = db_manager
        app.state.ai_llm_client = _SequenceFakeLlm(
            [LlmCompletionResponse(content="Digalco overview.")]
        )
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # Missing bearer -> 401
            unauth = await client.post(
                "/api/v1/intelligence/analyst/query",
                json={"question": "Inspect Zoca"},
            )
            assert unauth.status_code == 401
            assert unauth.json()["code"] == "authentication_required"

            # Digalco user trying to query Zoca -> 403
            forbidden = await client.post(
                "/api/v1/intelligence/analyst/query",
                headers={"Authorization": "Bearer digalco-secret-token"},
                json={"question": "Inspect Zoca", "source_code": "zoca_woocommerce"},
            )
            assert forbidden.status_code == 403
            assert forbidden.json()["code"] == "authorization_forbidden"

            # Inverted dates -> 422 validation_error
            invalid = await client.post(
                "/api/v1/intelligence/analyst/query",
                headers={"Authorization": "Bearer zoca-secret-token"},
                json={
                    "question": "Check FUJI00302",
                    "source_code": "zoca_woocommerce",
                    "date_from": "2026-11-22",
                    "date_to": "2026-11-10",
                },
            )
            assert invalid.status_code == 422
            assert invalid.json()["code"] == "validation_error"

            # Unreachable local LLM server -> 503 service_unavailable
            app.state.ai_llm_client = LlamaCppHttpClient(
                LlamaCppClientConfig(base_url="http://127.0.0.1:8081"),
                transport=httpx.MockTransport(
                    lambda req: (_ for _ in ()).throw(httpx.ConnectError("down", request=req))
                ),
            )
            unavail = await client.post(
                "/api/v1/intelligence/analyst/query",
                headers={"Authorization": "Bearer zoca-secret-token"},
                json={"question": "Check FUJI00302", "source_code": "zoca_woocommerce"},
            )
            assert unavail.status_code == 503
            assert unavail.json()["code"] == "service_unavailable"

            # Zero-tool timeout -> 504 query_timeout
            class _TimeoutClient(LocalLlmClient):
                @property
                def provider_name(self) -> str:
                    return "timeout_fake"

                @property
                def capabilities(self) -> LlmProviderCapabilities:
                    return LlmProviderCapabilities(
                        provider_kind="local_llama_cpp",
                        supports_tool_calling=True,
                        max_context_tokens=8192,
                        is_remote=False,
                    )

                async def chat_completion(self, **kwargs: object) -> LlmCompletionResponse:
                    raise LocalLlmTimeoutError("timeout")

            app.state.ai_llm_client = _TimeoutClient()
            timed = await client.post(
                "/api/v1/intelligence/analyst/query",
                headers={"Authorization": "Bearer zoca-secret-token"},
                json={
                    "question": "Check FUJI00302",
                    "source_code": "zoca_woocommerce",
                    "canonical_product_id": ids["fuji_cid"],
                },
            )
            assert timed.status_code == 504
            assert timed.json()["code"] == "query_timeout"
    finally:
        os.environ.pop("AUTH_MODE", None)
        os.environ.pop("API_AUTH_TOKENS_JSON", None)
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_ai_analyst_remote_commercial_data_privacy_gates(
    ai_db: tuple[DatabaseManager, dict[str, int]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_manager, ids = ai_db
    tokens = json.dumps(
        [
            {
                "token": "zoca-secret-token",
                "principal_id": "zoca-user",
                "role": "scoped_analyst",
                "allowed_source_codes": ["zoca_woocommerce"],
                "allowed_gsc_properties": ["zoca-gsc"],
                "allowed_ga4_properties": ["zoca-ga4"],
                "allowed_ads_accounts": ["zoca-ads"],
            },
            {
                "token": "digalco-secret-token",
                "principal_id": "digalco-user",
                "role": "scoped_analyst",
                "allowed_source_codes": ["digalco_woocommerce"],
            },
        ]
    )
    monkeypatch.setenv("AUTH_MODE", "token")
    monkeypatch.setenv("API_AUTH_TOKENS_JSON", tokens)
    monkeypatch.setenv("AI_ANALYST_PROVIDER", "remote_api")
    monkeypatch.setenv("AI_ANALYST_ALLOW_REMOTE", "true")
    monkeypatch.setenv("AI_ANALYST_ALLOW_REAL_DATA_REMOTE", "false")
    monkeypatch.setenv("AI_ANALYST_REMOTE_API_KEY", "sk-integ-test-key")
    monkeypatch.setenv("AI_ANALYST_REMOTE_MODEL_ID", "gpt-5-mini")
    monkeypatch.setenv("AI_ANALYST_REMOTE_MAX_CONTEXT_TOKENS", "128000")
    get_settings.cache_clear()

    outbound_calls = 0

    def _remote_handler(request: httpx.Request) -> httpx.Response:
        nonlocal outbound_calls
        outbound_calls += 1
        if outbound_calls == 1:
            return httpx.Response(
                200,
                json={
                    "id": "resp_integ_1",
                    "model": "gpt-5-mini",
                    "status": "completed",
                    "output": [
                        {
                            "type": "function_call",
                            "call_id": "call_integ_1",
                            "name": "get_product_performance",
                            "arguments": json.dumps(
                                {
                                    "canonical_product_id": ids["fuji_cid"],
                                    "source_code": "zoca_woocommerce",
                                    "gsc_property_code": "zoca-gsc",
                                    "ga4_property_code": "zoca-ga4",
                                    "ads_account_code": "zoca-ads",
                                    "date_from": "2026-11-10",
                                    "date_to": "2026-11-22",
                                    "include_daily_trends": False,
                                }
                            ),
                        }
                    ],
                    "usage": {
                        "input_tokens": 520,
                        "input_tokens_details": {"cached_tokens": 0},
                        "output_tokens": 45,
                        "output_tokens_details": {"reasoning_tokens": 10},
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "resp_integ_2",
                "model": "gpt-5-mini",
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "content": [
                            {
                                "type": "output_text",
                                "text": (
                                    "FUJI00302 had 19 GSC clicks (partial), 62 GA4 views / 2 "
                                    "purchases, and 184.50 EUR Ads spend."
                                ),
                            }
                        ],
                    }
                ],
                "usage": {
                    "input_tokens": 820,
                    "input_tokens_details": {"cached_tokens": 300},
                    "output_tokens": 65,
                    "output_tokens_details": {"reasoning_tokens": 20},
                },
            },
        )

    mocked_remote = OpenAiResponsesHttpClient(
        OpenAiResponsesClientConfig(
            api_key="sk-integ-test-key",
            model_id="gpt-5-mini",
            max_context_tokens=128_000,
        ),
        transport=httpx.MockTransport(_remote_handler),
    )

    try:
        app = create_app()
        app.state.db_manager = db_manager
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 1) Dependency-level block when AI_ANALYST_ALLOW_REAL_DATA_REMOTE=false
            blocked = await client.post(
                "/api/v1/intelligence/analyst/query",
                headers={"Authorization": "Bearer zoca-secret-token"},
                json={"question": "Inspect FUJI00302", "source_code": "zoca_woocommerce"},
            )
            assert blocked.status_code == 403
            assert blocked.json()["code"] == "authorization_forbidden"
            assert outbound_calls == 0

            # 2) Even with mocked app.state.ai_llm_client, AiAnalystService blocks real-data remote
            app.state.ai_llm_client = mocked_remote
            blocked_override = await client.post(
                "/api/v1/intelligence/analyst/query",
                headers={"Authorization": "Bearer zoca-secret-token"},
                json={"question": "Inspect FUJI00302", "source_code": "zoca_woocommerce"},
            )
            assert blocked_override.status_code == 403
            assert blocked_override.json()["code"] == "authorization_forbidden"
            assert outbound_calls == 0

            # 3) Client-supplied bypass overrides are rejected (422) with zero outbound calls
            for bad_payload in (
                {"question": "Inspect FUJI00302", "data_origin": "synthetic_eval_fixtures"},
                {"question": "Inspect FUJI00302", "allow_real_data_remote": True},
                {"question": "Inspect FUJI00302", "provider": "local_llama_cpp"},
            ):
                bad_resp = await client.post(
                    "/api/v1/intelligence/analyst/query",
                    headers={
                        "Authorization": "Bearer zoca-secret-token",
                        "X-AI-Data-Origin": "synthetic_eval_fixtures",
                        "X-AI-Allow-Real-Data-Remote": "true",
                    },
                    json=bad_payload,
                )
                assert bad_resp.status_code == 422
                assert bad_resp.json()["code"] == "validation_error"
            assert outbound_calls == 0

            # 4) Remote disabled in Settings -> Settings fails closed, and even an injected remote
            # client on app.state is rejected with 403 and zero outbound calls.
            monkeypatch.setenv("AI_ANALYST_PROVIDER", "local_llama_cpp")
            monkeypatch.setenv("AI_ANALYST_ALLOW_REMOTE", "false")
            monkeypatch.setenv("AI_ANALYST_ALLOW_REAL_DATA_REMOTE", "false")
            get_settings.cache_clear()
            app.state.ai_llm_client = mocked_remote
            disabled_resp = await client.post(
                "/api/v1/intelligence/analyst/query",
                headers={"Authorization": "Bearer zoca-secret-token"},
                json={"question": "Inspect FUJI00302", "source_code": "zoca_woocommerce"},
            )
            assert disabled_resp.status_code == 403
            assert disabled_resp.json()["code"] == "authorization_forbidden"
            assert outbound_calls == 0

            # 5) Both AI_ANALYST_ALLOW_REMOTE=true and AI_ANALYST_ALLOW_REAL_DATA_REMOTE=true:
            # PrincipalContext still blocks unauthorized store BEFORE touching remote transport.
            monkeypatch.setenv("AI_ANALYST_PROVIDER", "remote_api")
            monkeypatch.setenv("AI_ANALYST_ALLOW_REMOTE", "true")
            monkeypatch.setenv("AI_ANALYST_ALLOW_REAL_DATA_REMOTE", "true")
            get_settings.cache_clear()
            app.state.ai_llm_client = mocked_remote

            unauth_store = await client.post(
                "/api/v1/intelligence/analyst/query",
                headers={"Authorization": "Bearer digalco-secret-token"},
                json={"question": "Inspect FUJI00302", "source_code": "zoca_woocommerce"},
            )
            assert unauth_store.status_code == 403
            assert unauth_store.json()["code"] == "authorization_forbidden"
            assert outbound_calls == 0

            allowed_resp = await client.post(
                "/api/v1/intelligence/analyst/query",
                headers={"Authorization": "Bearer zoca-secret-token"},
                json={
                    "question": "Inspect FUJI00302",
                    "source_code": "zoca_woocommerce",
                    "canonical_product_id": ids["fuji_cid"],
                    "date_from": "2026-11-10",
                    "date_to": "2026-11-22",
                },
            )
            assert allowed_resp.status_code == 200
            body = allowed_resp.json()
            assert body["execution_status"] == "completed"
            assert body["provider_name"] == "openai_responses_http"
            assert body["budget"]["provider_prompt_tokens"] == 1340
            assert body["budget"]["provider_cached_prompt_tokens"] == 300
            assert body["budget"]["provider_reasoning_tokens"] == 30
            assert outbound_calls == 2
    finally:
        get_settings.cache_clear()
