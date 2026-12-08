"""Unit tests for Google Ads domain logic, OAuth configuration, and REST v26 client."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from product_intelligence.application.ads_sync import AdsSyncService
from product_intelligence.domain.ads import (
    ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION,
    ACTIVE_ADS_PRODUCT_REPORT_DEFINITION,
    AdsAccessTokenProvider,
    AdsAccountConfig,
    AdsAccountDailyRow,
    AdsAccountReportResult,
    AdsCampaignReportResult,
    AdsCampaignReportRow,
    AdsCatalogCandidate,
    AdsConfigurationError,
    AdsConversionActionMetadata,
    AdsCustomerMetadata,
    AdsImportSummary,
    AdsIngestionRepository,
    AdsProductReportResult,
    AdsProductReportRow,
    AdsReportType,
    AdsTransportError,
    AdsValidationError,
    GoogleAdsApiClient,
    NormalizedAdsCampaignFactInput,
    NormalizedAdsProductFactInput,
    build_ads_sku_index,
    micros_to_currency_decimal,
    normalize_ads_feed_label,
    normalize_ads_product_language,
    normalize_customer_id,
    resolve_ads_product_sku,
)
from product_intelligence.infrastructure.ads.client import (
    HttpxGoogleAdsClient,
    ServiceAccountAdsTokenProvider,
)
from product_intelligence.infrastructure.config import Settings


class _StaticAdsTokenProvider(AdsAccessTokenProvider):
    def get_access_token(self) -> str:
        return "ya29.test-ads-readonly-token"


class _MemoryAdsRepo(AdsIngestionRepository):
    def __init__(self, candidates: Sequence[AdsCatalogCandidate] = ()) -> None:
        self.accounts: dict[str, AdsAccountConfig] = {}
        self.failed_runs: list[dict[str, object]] = []
        self.campaign_imports: list[list[NormalizedAdsCampaignFactInput]] = []
        self.product_imports: list[list[NormalizedAdsProductFactInput]] = []
        self._candidates = list(candidates)

    async def upsert_account(self, config: AdsAccountConfig) -> AdsAccountConfig:
        self.accounts[config.account_code] = config
        return config

    async def get_account(self, account_code: str) -> AdsAccountConfig | None:
        return self.accounts.get(account_code)

    async def list_eligible_catalog_candidates(
        self,
        eligible_source_codes: Sequence[str],
    ) -> Sequence[AdsCatalogCandidate]:
        allowed = set(eligible_source_codes)
        return [c for c in self._candidates if c.source_code in allowed]

    async def preview_campaign_snapshot(
        self,
        *,
        account_code: str,
        report_definition: str,
        date_start: date,
        date_end: date,
        facts: Sequence[NormalizedAdsCampaignFactInput],
    ) -> AdsImportSummary:
        return AdsImportSummary(
            run_id=None,
            account_code=account_code,
            report_type="campaign",
            report_definition=report_definition,
            status="succeeded",
            records_total=len(facts),
            records_created=len(facts),
            records_updated=0,
            records_unchanged=0,
            records_removed=0,
            dry_run=True,
        )

    async def preview_product_snapshot(
        self,
        *,
        account_code: str,
        report_definition: str,
        date_start: date,
        date_end: date,
        facts: Sequence[NormalizedAdsProductFactInput],
    ) -> AdsImportSummary:
        return AdsImportSummary(
            run_id=None,
            account_code=account_code,
            report_type="product",
            report_definition=report_definition,
            status="succeeded",
            records_total=len(facts),
            records_created=len(facts),
            records_updated=0,
            records_unchanged=0,
            records_removed=0,
            dry_run=True,
        )

    async def import_campaign_snapshot(
        self,
        *,
        account_code: str,
        report_definition: str,
        currency_code: str,
        date_start: date,
        date_end: date,
        quality_metadata: dict[str, object],
        facts: Sequence[NormalizedAdsCampaignFactInput],
        fence: object | None = None,
    ) -> AdsImportSummary:
        self.campaign_imports.append(list(facts))
        return AdsImportSummary(
            run_id=len(self.campaign_imports),
            account_code=account_code,
            report_type="campaign",
            report_definition=report_definition,
            status="succeeded",
            records_total=len(facts),
            records_created=len(facts),
            records_updated=0,
            records_unchanged=0,
            records_removed=0,
        )

    async def import_product_snapshot(
        self,
        *,
        account_code: str,
        report_definition: str,
        currency_code: str,
        date_start: date,
        date_end: date,
        quality_metadata: dict[str, object],
        facts: Sequence[NormalizedAdsProductFactInput],
        fence: object | None = None,
    ) -> AdsImportSummary:
        self.product_imports.append(list(facts))
        return AdsImportSummary(
            run_id=len(self.product_imports) + 100,
            account_code=account_code,
            report_type="product",
            report_definition=report_definition,
            status="succeeded",
            records_total=len(facts),
            records_created=len(facts),
            records_updated=0,
            records_unchanged=0,
            records_removed=0,
        )

    async def import_combined_snapshot(
        self,
        *,
        account_code: str,
        campaign_report_definition: str,
        product_report_definition: str,
        currency_code: str,
        date_start: date,
        date_end: date,
        campaign_quality_metadata: dict[str, object],
        product_quality_metadata: dict[str, object],
        campaign_facts: Sequence[NormalizedAdsCampaignFactInput],
        product_facts: Sequence[NormalizedAdsProductFactInput],
        fence: object | None = None,
    ) -> tuple[AdsImportSummary, AdsImportSummary]:
        c_summary = await self.import_campaign_snapshot(
            account_code=account_code,
            report_definition=campaign_report_definition,
            currency_code=currency_code,
            date_start=date_start,
            date_end=date_end,
            quality_metadata=campaign_quality_metadata,
            facts=campaign_facts,
            fence=fence,
        )
        p_summary = await self.import_product_snapshot(
            account_code=account_code,
            report_definition=product_report_definition,
            currency_code=currency_code,
            date_start=date_start,
            date_end=date_end,
            quality_metadata=product_quality_metadata,
            facts=product_facts,
            fence=fence,
        )
        return c_summary, p_summary

    async def record_failed_import(
        self,
        *,
        account_code: str,
        report_type: AdsReportType,
        report_definition: str,
        currency_code: str,
        date_start: date,
        date_end: date,
        total_records: int,
        quality_metadata: dict[str, object],
        error_summary: str,
    ) -> int:
        self.failed_runs.append(
            {
                "account_code": account_code,
                "report_type": report_type,
                "error_summary": error_summary,
                "total_records": total_records,
            }
        )
        return len(self.failed_runs)


class _FakeAdsClient(GoogleAdsApiClient):
    def __init__(
        self,
        *,
        customer: AdsCustomerMetadata,
        conversion_actions: tuple[AdsConversionActionMetadata, ...],
        account_result: AdsAccountReportResult,
        campaign_result: AdsCampaignReportResult,
        product_result: AdsProductReportResult,
    ) -> None:
        self._customer = customer
        self._actions = conversion_actions
        self._acct = account_result
        self._camp = campaign_result
        self._prod = product_result

    async def fetch_customer_metadata(
        self, *, customer_id: str, login_customer_id: str | None = None
    ) -> AdsCustomerMetadata:
        return self._customer

    async def fetch_conversion_actions(
        self, *, customer_id: str, login_customer_id: str | None = None
    ) -> tuple[AdsConversionActionMetadata, ...]:
        return self._actions

    async def fetch_account_daily_totals(
        self,
        *,
        customer_id: str,
        date_start: date,
        date_end: date,
        login_customer_id: str | None = None,
        max_pages: int = 20,
    ) -> AdsAccountReportResult:
        return self._acct

    async def fetch_campaign_daily_report(
        self,
        *,
        customer_id: str,
        date_start: date,
        date_end: date,
        login_customer_id: str | None = None,
        max_pages: int = 50,
    ) -> AdsCampaignReportResult:
        return self._camp

    async def fetch_shopping_product_daily_report(
        self,
        *,
        customer_id: str,
        date_start: date,
        date_end: date,
        login_customer_id: str | None = None,
        max_pages: int = 100,
    ) -> AdsProductReportResult:
        return self._prod


def _sample_account_config() -> AdsAccountConfig:
    return AdsAccountConfig(
        account_code="zoca-ads",
        customer_id="1234567890",
        display_name="Zoca Google Ads",
        currency_code="EUR",
        time_zone="Europe/Madrid",
        eligible_source_codes=("zoca_woocommerce",),
        merchant_ids=("100000001",),
    )


def test_auth_configuration_and_secret_redaction(tmp_path: Path) -> None:
    provider_missing = ServiceAccountAdsTokenProvider()
    with pytest.raises(AdsConfigurationError, match="not configured"):
        provider_missing.get_access_token()

    missing_file = tmp_path / "missing-sa.json"
    with pytest.raises(AdsConfigurationError, match=r"missing-sa\.json"):
        ServiceAccountAdsTokenProvider(credentials_path=str(missing_file)).get_access_token()

    bad_json_provider = ServiceAccountAdsTokenProvider(credentials_json="{not-valid-json")
    with pytest.raises(AdsConfigurationError, match="not valid JSON"):
        bad_json_provider.get_access_token()

    # Settings credentials fallback works without duplicating GA4 credentials path
    s_fallback = Settings(ga4_credentials_path="/tmp/sa.json")
    assert s_fallback.resolve_google_ads_credentials() == ("/tmp/sa.json", None)

    s_explicit = Settings(
        ga4_credentials_path="/tmp/ga4.json",
        google_ads_credentials_path="/tmp/ads.json",
    )
    assert s_explicit.resolve_google_ads_credentials() == ("/tmp/ads.json", None)


def test_language_feed_label_and_monetary_precision_helpers() -> None:
    assert normalize_ads_product_language("languageConstants/1003") == (
        "languageConstants/1003",
        "es",
    )
    assert normalize_ads_product_language("languageConstants/1002") == (
        "languageConstants/1002",
        "fr",
    )
    assert normalize_ads_product_language("languageConstants/1014") == (
        "languageConstants/1014",
        "pt",
    )
    assert normalize_ads_product_language("languageConstants/9999") == (
        "languageConstants/9999",
        "languageConstants/9999",
    )
    assert normalize_ads_product_language("  ") == (None, "")
    assert normalize_ads_feed_label(" ES ") == ("ES", "es")
    assert normalize_ads_feed_label("") == (None, "")

    assert micros_to_currency_decimal(6823076884) == Decimal("6823.076884")
    assert normalize_customer_id("123-456-7890") == "1234567890"
    with pytest.raises(AdsValidationError):
        normalize_customer_id("invalid-cid")


def test_deterministic_sku_resolution_rules() -> None:
    candidates = [
        AdsCatalogCandidate(
            source_product_id=10,
            canonical_product_id=100,
            canonical_title="Fujitsu ESPRIMO",
            source_code="zoca_woocommerce",
            external_id="247421",
            sku="FUJI00302",
            is_active=True,
        ),
        AdsCatalogCandidate(
            source_product_id=11,
            canonical_product_id=976,
            canonical_title="SSD 480 Variant A",
            source_code="zoca_woocommerce",
            external_id="57852",
            sku="SSD480SATA25",
            is_active=True,
        ),
        AdsCatalogCandidate(
            source_product_id=12,
            canonical_product_id=977,
            canonical_title="SSD 480 Variant B",
            source_code="zoca_woocommerce",
            external_id="57856",
            sku="SSD480SATA25",
            is_active=True,
        ),
        AdsCatalogCandidate(
            source_product_id=13,
            canonical_product_id=555,
            canonical_title="Digalco Only Item",
            source_code="digalco_woocommerce",
            external_id="274663",
            sku="SHA00001",
            is_active=True,
        ),
        AdsCatalogCandidate(
            source_product_id=14,
            canonical_product_id=666,
            canonical_title="Blank SKU Product",
            source_code="zoca_woocommerce",
            external_id="999999",
            sku="",
            is_active=True,
        ),
    ]
    index = build_ads_sku_index(candidates, ("zoca_woocommerce",))

    matched = resolve_ads_product_sku("fuji00302", index)
    assert matched.match_status == "matched"
    assert matched.canonical_product_id == 100
    assert matched.identity_provenance == "zoca_woocommerce:sku:247421"

    ambiguous = resolve_ads_product_sku("ssd480sata25", index)
    assert ambiguous.match_status == "ambiguous"
    assert ambiguous.canonical_product_id is None
    assert ambiguous.candidate_canonical_ids == (976, 977)

    cross_source = resolve_ads_product_sku("sha00001", index)
    assert cross_source.match_status == "unmatched"
    assert cross_source.canonical_product_id is None

    blank = resolve_ads_product_sku("", index)
    assert blank.match_status == "blank"
    assert blank.canonical_product_id is None


async def test_httpx_client_pagination_headers_and_gaql_contract() -> None:
    captured_headers: list[dict[str, str]] = []
    captured_queries: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_headers.append(dict(request.headers))
        body = json.loads(request.content.decode("utf-8"))
        query = str(body["query"])
        captured_queries.append(query)
        page_token = body.get("pageToken")

        assert "developer-token" not in {k.lower() for k in request.headers}
        assert "login-customer-id" not in {k.lower() for k in request.headers}

        if "FROM shopping_performance_view" in query:
            if page_token is None:
                return httpx.Response(
                    200,
                    json={
                        "results": [
                            {
                                "segments": {
                                    "date": "2026-10-19",
                                    "productMerchantId": "100000001",
                                    "productItemId": "fuji00302",
                                    "productLanguage": "languageConstants/1003",
                                    "productFeedLabel": "ES",
                                },
                                "campaign": {
                                    "id": "22210679442",
                                    "name": "RDG_PM_Shopping - ES",
                                    "advertisingChannelType": "PERFORMANCE_MAX",
                                },
                                "metrics": {
                                    "impressions": "120",
                                    "clicks": "5",
                                    "costMicros": "1500000",
                                    "conversions": 1.25,
                                    "conversionsValue": 250.5,
                                },
                            }
                        ],
                        "nextPageToken": "page-2-tok",
                    },
                )
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "segments": {
                                "date": "2026-10-19",
                                "productMerchantId": "100000001",
                                "productLanguage": "languageConstants/1002",
                                "productFeedLabel": "",
                            },
                            "campaign": {
                                "id": "24235249335",
                                "name": "RDG_PM_Shopping - FR",
                                "advertisingChannelType": "PERFORMANCE_MAX",
                            },
                            "metrics": {
                                "impressions": "5",
                                "clicks": "0",
                                "costMicros": "990",
                                "conversions": 0,
                                "conversionsValue": 0,
                            },
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"results": []})

    client = HttpxGoogleAdsClient(
        token_provider=_StaticAdsTokenProvider(),
        transport=httpx.MockTransport(handler),
    )
    res = await client.fetch_shopping_product_daily_report(
        customer_id="1234567890",
        date_start=date(2026, 10, 19),
        date_end=date(2026, 11, 15),
    )
    assert res.pages_fetched == 2
    assert res.pagination_complete is True
    assert len(res.rows) == 2
    assert res.rows[0].conversions == Decimal("1.250000")
    assert res.rows[1].raw_product_item_id is None
    await client.fetch_campaign_daily_report(
        customer_id="1234567890",
        date_start=date(2026, 10, 19),
        date_end=date(2026, 11, 15),
    )
    # Verify GAQL omits all_conversions, ad_group, and unsupported WHERE OR / parentheses
    for q in captured_queries:
        assert "all_conversions" not in q
        assert "ad_group" not in q
        if " WHERE " in q:
            where_clause = q.split(" WHERE ", 1)[1]
            assert " OR " not in where_clause
            assert "(" not in where_clause


async def test_httpx_client_retries_429_and_rejects_incomplete_pagination() -> None:
    attempts = 0
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    def handler_retry(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(
                429,
                headers={"Retry-After": "1.5"},
                json={
                    "error": {
                        "code": 429,
                        "status": "RESOURCE_EXHAUSTED",
                        "message": "Quota exceeded",
                    }
                },
            )
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "customer": {
                            "id": "1234567890",
                            "descriptiveName": "Zoca",
                            "currencyCode": "EUR",
                            "timeZone": "Europe/Madrid",
                            "manager": False,
                            "status": "ENABLED",
                        }
                    }
                ]
            },
        )

    client = HttpxGoogleAdsClient(
        token_provider=_StaticAdsTokenProvider(),
        transport=httpx.MockTransport(handler_retry),
        max_retries=2,
        sleep_fn=fake_sleep,
    )
    meta = await client.fetch_customer_metadata(customer_id="1234567890")
    assert meta.currency_code == "EUR"
    assert attempts == 2
    assert sleeps == [1.5]

    # Incomplete pagination stops cleanly rather than returning partial report
    def handler_stuck_page(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"results": [], "nextPageToken": "always-more"})

    client_stuck = HttpxGoogleAdsClient(
        token_provider=_StaticAdsTokenProvider(),
        transport=httpx.MockTransport(handler_stuck_page),
    )
    with pytest.raises(AdsTransportError, match="Incomplete Google Ads pagination"):
        await client_stuck.fetch_campaign_daily_report(
            customer_id="1234567890",
            date_start=date(2026, 10, 19),
            date_end=date(2026, 10, 19),
            max_pages=2,
        )


async def test_httpx_client_fails_on_403_without_retried_loop() -> None:
    calls = 0

    def handler_403(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            403,
            json={
                "error": {
                    "code": 403,
                    "status": "PERMISSION_DENIED",
                    "message": "The caller does not have permission",
                    "details": [
                        {
                            "requestId": "req-403-xyz",
                            "errors": [
                                {
                                    "errorCode": {"authorizationError": "USER_PERMISSION_DENIED"},
                                    "message": "User doesn't have permission",
                                }
                            ],
                        }
                    ],
                }
            },
        )

    client = HttpxGoogleAdsClient(
        token_provider=_StaticAdsTokenProvider(),
        transport=httpx.MockTransport(handler_403),
        max_retries=3,
    )
    with pytest.raises(AdsTransportError, match="USER_PERMISSION_DENIED") as exc_info:
        await client.fetch_customer_metadata(customer_id="1234567890")
    assert "req-403-xyz" in str(exc_info.value)
    assert "ya29.test" not in str(exc_info.value)
    assert calls == 1


async def test_sync_service_dry_run_currency_guard_and_reconciliation() -> None:
    repo = _MemoryAdsRepo()
    cfg = _sample_account_config()
    fake_client = _FakeAdsClient(
        customer=AdsCustomerMetadata(
            customer_id="1234567890",
            descriptive_name="Zoca",
            currency_code="EUR",
            time_zone="Europe/Madrid",
            is_manager=False,
            status="ENABLED",
        ),
        conversion_actions=(
            AdsConversionActionMetadata(
                conversion_action_id="7012719765",
                name="RDG - Purchase",
                category="PURCHASE",
                action_type="WEBPAGE",
                status="ENABLED",
                primary_for_goal=True,
                include_in_conversions_metric=True,
                counting_type="MANY_PER_CLICK",
                attribution_model="GOOGLE_SEARCH_ATTRIBUTION_DATA_DRIVEN",
                default_currency_code="EUR",
                default_value=Decimal("1"),
                always_use_default_value=False,
            ),
            AdsConversionActionMetadata(
                conversion_action_id="7012719783",
                name="RDG - View Item",
                category="DEFAULT",
                action_type="WEBPAGE",
                status="ENABLED",
                primary_for_goal=False,
                include_in_conversions_metric=False,
                counting_type="MANY_PER_CLICK",
                attribution_model="GOOGLE_SEARCH_ATTRIBUTION_DATA_DRIVEN",
                default_currency_code="EUR",
                default_value=Decimal("1"),
                always_use_default_value=False,
            ),
        ),
        account_result=AdsAccountReportResult(
            rows=(
                AdsAccountDailyRow(
                    report_date=date(2026, 11, 16),
                    impressions=1000,
                    clicks=20,
                    cost_micros=5000000,
                    conversions=Decimal("2.500000"),
                    conversions_value=Decimal("300.000000"),
                ),
            ),
            pages_fetched=1,
            pagination_complete=True,
        ),
        campaign_result=AdsCampaignReportResult(
            rows=(
                AdsCampaignReportRow(
                    report_date=date(2026, 11, 16),
                    campaign_id="22210679442",
                    campaign_name="RDG_PM_Shopping - ES - Oferta",
                    campaign_status="ENABLED",
                    advertising_channel_type="PERFORMANCE_MAX",
                    impressions=1000,
                    clicks=20,
                    cost_micros=5000000,
                    conversions=Decimal("2.499500"),
                    conversions_value=Decimal("300.000000"),
                ),
            ),
            pages_fetched=1,
            pagination_complete=True,
        ),
        product_result=AdsProductReportResult(
            rows=(
                AdsProductReportRow(
                    report_date=date(2026, 11, 16),
                    campaign_id="22210679442",
                    campaign_name="RDG_PM_Shopping - ES - Oferta",
                    advertising_channel_type="PERFORMANCE_MAX",
                    merchant_id="100000001",
                    raw_product_item_id="fuji00302",
                    raw_product_language="languageConstants/1003",
                    raw_feed_label="ES",
                    impressions=1800,
                    clicks=19,
                    cost_micros=4900000,
                    conversions=Decimal("2.499500"),
                    conversions_value=Decimal("300.000000"),
                ),
            ),
            pages_fetched=1,
            pagination_complete=True,
        ),
    )

    service = AdsSyncService(client=fake_client, ingestion_repository=repo)
    dry_res = await service.sync_reports(
        cfg,
        date_start=date(2026, 11, 16),
        date_end=date(2026, 11, 16),
        dry_run=True,
    )
    assert dry_res.dry_run is True
    assert repo.accounts == {}
    assert repo.campaign_imports == []
    assert repo.product_imports == []
    assert dry_res.campaign_summary is not None
    assert dry_res.campaign_summary.report_definition == ACTIVE_ADS_CAMPAIGN_REPORT_DEFINITION
    assert dry_res.product_summary is not None
    assert dry_res.product_summary.report_definition == ACTIVE_ADS_PRODUCT_REPORT_DEFINITION
    assert dry_res.conversion_governance["active_secondary_excluded_count"] == 1
    assert dry_res.reconciliation["campaign_vs_account_conversions_delta"] == "-0.000500"

    # Currency mismatch must reject before persistence
    bad_cfg = AdsAccountConfig(
        account_code="zoca-ads",
        customer_id="1234567890",
        display_name="Zoca Google Ads",
        currency_code="USD",
        time_zone="Europe/Madrid",
        eligible_source_codes=("zoca_woocommerce",),
        merchant_ids=("100000001",),
    )
    with pytest.raises(AdsValidationError, match="currency"):
        await service.sync_reports(
            bad_cfg,
            date_start=date(2026, 11, 16),
            date_end=date(2026, 11, 16),
        )
    assert repo.campaign_imports == []
    assert len(repo.failed_runs) == 1


@pytest.mark.asyncio
async def test_ads_query_service_list_products_sorting_and_null_last_roas() -> None:
    """GET /api/v1/ads/products sorts server-side with deterministic null-last ROAS."""
    from product_intelligence.application.ads_queries import AdsQueryService
    from product_intelligence.domain.ads import AdsProductFeedAggregate
    from product_intelligence.domain.auth import PrincipalContext

    class _FakeAdsQueryRepo:
        async def get_account_config(self, account_code: str) -> AdsAccountConfig | None:
            return _sample_account_config() if account_code == "zoca-ads" else None

        async def list_product_feed_aggregates(
            self, **kwargs: object
        ) -> tuple[AdsProductFeedAggregate, ...]:
            del kwargs
            return (
                AdsProductFeedAggregate(
                    merchant_id="100000001",
                    product_item_id="SKU-HIGH-COST",
                    raw_product_item_id="SKU-HIGH-COST",
                    normalized_sku="SKU-HIGH-COST",
                    product_language="es",
                    raw_product_language="languageConstants/1003",
                    product_feed_label="ES",
                    raw_feed_label="ES",
                    observation_rows=1,
                    impressions=500,
                    clicks=40,
                    cost_micros=50_000_000,
                    conversions=Decimal("2"),
                    conversions_value=Decimal("200.00"),  # ROAS 4.0
                ),
                AdsProductFeedAggregate(
                    merchant_id="100000001",
                    product_item_id="SKU-HIGH-ROAS",
                    raw_product_item_id="SKU-HIGH-ROAS",
                    normalized_sku="SKU-HIGH-ROAS",
                    product_language="es",
                    raw_product_language="languageConstants/1003",
                    product_feed_label="ES",
                    raw_feed_label="ES",
                    observation_rows=1,
                    impressions=200,
                    clicks=15,
                    cost_micros=10_000_000,
                    conversions=Decimal("3"),
                    conversions_value=Decimal("300.00"),  # ROAS 30.0
                ),
                AdsProductFeedAggregate(
                    merchant_id="100000001",
                    product_item_id="SKU-ZERO-COST",
                    raw_product_item_id="SKU-ZERO-COST",
                    normalized_sku="SKU-ZERO-COST",
                    product_language="es",
                    raw_product_language="languageConstants/1003",
                    product_feed_label="ES",
                    raw_feed_label="ES",
                    observation_rows=1,
                    impressions=100,
                    clicks=0,
                    cost_micros=0,
                    conversions=Decimal("0"),
                    conversions_value=Decimal("0.00"),  # ROAS None
                ),
            )

        async def list_eligible_catalog_candidates(
            self, source_codes: tuple[str, ...]
        ) -> tuple[object, ...]:
            del source_codes
            return ()

    service = AdsQueryService(
        repository=_FakeAdsQueryRepo(),  # type: ignore[arg-type]
        default_principal=PrincipalContext.full_readonly_for_tests(),
    )

    by_cost_desc = await service.list_products(
        account_code="zoca-ads",
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 28),
    )
    assert [r.product_item_id for r in by_cost_desc.items] == [
        "SKU-HIGH-COST",
        "SKU-HIGH-ROAS",
        "SKU-ZERO-COST",
    ]

    by_roas_desc = await service.list_products(
        account_code="zoca-ads",
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 28),
        sort_by="roas",
        sort_dir="desc",
    )
    assert [r.product_item_id for r in by_roas_desc.items] == [
        "SKU-HIGH-ROAS",
        "SKU-HIGH-COST",
        "SKU-ZERO-COST",
    ]

    by_roas_asc = await service.list_products(
        account_code="zoca-ads",
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 28),
        sort_by="roas",
        sort_dir="asc",
    )
    # Null ROAS stays last even on ascending sort
    assert [r.product_item_id for r in by_roas_asc.items] == [
        "SKU-HIGH-COST",
        "SKU-HIGH-ROAS",
        "SKU-ZERO-COST",
    ]

    by_val_desc = await service.list_products(
        account_code="zoca-ads",
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 28),
        sort_by="conversion_value",
        sort_dir="desc",
    )
    assert [r.product_item_id for r in by_val_desc.items] == [
        "SKU-HIGH-ROAS",
        "SKU-HIGH-COST",
        "SKU-ZERO-COST",
    ]


async def test_ads_summary_limitations_format_human_readable_without_python_list_literals() -> None:
    from product_intelligence.application.ads_queries import AdsQueryService
    from product_intelligence.domain.ads import (
        AdsCampaignChannelAggregate,
        AdsCatalogCandidate,
        AdsProductFeedAggregate,
        AdsSummaryInputs,
    )
    from product_intelligence.domain.auth import PrincipalContext

    class _FakeSummaryRepo:
        async def get_summary_inputs(
            self,
            *,
            account_code: str,
            campaign_report_definition: str,
            product_report_definition: str,
            date_from: date,
            date_to: date,
        ) -> AdsSummaryInputs:
            del account_code, campaign_report_definition, product_report_definition
            del date_from, date_to
            return AdsSummaryInputs(
                account=AdsAccountConfig(
                    account_code="zoca-ads",
                    customer_id="1234567890",
                    display_name="Zoca Ads",
                    currency_code="EUR",
                    time_zone="Europe/Madrid",
                    eligible_source_codes=("zoca_woocommerce", "digalco_woocommerce"),
                    merchant_ids=("100000001",),
                ),
                available_campaign_date_min=date(2026, 11, 1),
                available_campaign_date_max=date(2026, 11, 28),
                available_product_date_min=date(2026, 11, 1),
                available_product_date_max=date(2026, 11, 28),
                channel_aggregates=(
                    AdsCampaignChannelAggregate(
                        advertising_channel_type="PERFORMANCE_MAX",
                        observation_rows=10,
                        impressions=1000,
                        clicks=100,
                        cost_micros=50_000_000,
                        conversions=Decimal("2"),
                        conversions_value=Decimal("200.00"),
                    ),
                ),
                product_aggregates=(
                    AdsProductFeedAggregate(
                        merchant_id="100000001",
                        product_item_id="DUP-SKU",
                        raw_product_item_id="DUP-SKU",
                        normalized_sku="DUP-SKU",
                        product_language="es",
                        raw_product_language="languageConstants/1003",
                        product_feed_label="ES",
                        raw_feed_label="ES",
                        observation_rows=2,
                        impressions=100,
                        clicks=10,
                        cost_micros=5_000_000,
                        conversions=Decimal("0"),
                        conversions_value=Decimal("0.00"),
                    ),
                    AdsProductFeedAggregate(
                        merchant_id="100000001",
                        product_item_id="UNMATCHED-SKU",
                        raw_product_item_id="UNMATCHED-SKU",
                        normalized_sku="UNMATCHED-SKU",
                        product_language="es",
                        raw_product_language="languageConstants/1003",
                        product_feed_label="ES",
                        raw_feed_label="ES",
                        observation_rows=1,
                        impressions=50,
                        clicks=5,
                        cost_micros=2_000_000,
                        conversions=Decimal("0"),
                        conversions_value=Decimal("0.00"),
                    ),
                ),
                catalog_candidates=(
                    AdsCatalogCandidate(
                        source_product_id=1,
                        canonical_product_id=10,
                        source_code="zoca_woocommerce",
                        external_id="101",
                        sku="DUP-SKU",
                        canonical_title="Product A",
                    ),
                    AdsCatalogCandidate(
                        source_product_id=2,
                        canonical_product_id=11,
                        source_code="zoca_woocommerce",
                        external_id="102",
                        sku="DUP-SKU",
                        canonical_title="Product B",
                    ),
                ),
            )

    service = AdsQueryService(
        repository=_FakeSummaryRepo(),  # type: ignore[arg-type]
        default_principal=PrincipalContext.full_readonly_for_tests(),
    )
    summary = await service.get_summary(
        account_code="zoca-ads",
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 28),
    )
    identity_msgs = [m for m in summary.limitations if m.startswith("Identity limitations against")]
    assert len(identity_msgs) == 1
    assert "zoca_woocommerce, digalco_woocommerce" in identity_msgs[0]
    assert "(DUP-SKU)" in identity_msgs[0]
    assert "['" not in identity_msgs[0]
    assert '["' not in identity_msgs[0]
