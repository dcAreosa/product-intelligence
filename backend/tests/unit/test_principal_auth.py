import json
from datetime import date
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from product_intelligence.application.ads_queries import AdsQueryService
from product_intelligence.application.analytics_queries import AnalyticsQueryService
from product_intelligence.application.gsc_queries import GscQueryService
from product_intelligence.application.intelligence_service import UnifiedIntelligenceService
from product_intelligence.application.product_queries import ProductQueryService
from product_intelligence.application.reconciliation_service import ObservabilityQueryService
from product_intelligence.domain.auth import (
    AnalyticalAuthenticationError,
    AnalyticalAuthorizationError,
    PrincipalContext,
)
from product_intelligence.domain.intelligence import (
    IntelligenceContext,
    IntelligencePropertyOption,
    IntelligenceSourceOption,
)
from product_intelligence.domain.products import ProductListPage, ProductListQuery
from product_intelligence.domain.reconciliation import CandidateFilterQuery
from product_intelligence.infrastructure.config import ApiAuthTokenSpec, Settings


def test_principal_context_invariants_and_helpers() -> None:
    with pytest.raises(ValueError, match="principal_id"):
        PrincipalContext(principal_id="   ")
    with pytest.raises(ValueError, match="read_only=True"):
        PrincipalContext(principal_id="u1", read_only=False)

    scoped = PrincipalContext(
        principal_id="analyst-zoca",
        allowed_source_codes=frozenset({"zoca_woocommerce"}),
        allowed_gsc_properties=frozenset({"zoca-gsc"}),
        allowed_ga4_properties=frozenset({"zoca-ga4"}),
        allowed_ads_accounts=frozenset({"zoca-ads"}),
        auth_mode="bearer_token",
    )
    assert scoped.require_source("zoca_woocommerce") == "zoca_woocommerce"
    assert scoped.require_gsc_property("zoca-gsc") == "zoca-gsc"
    assert scoped.require_ga4_property("zoca-ga4") == "zoca-ga4"
    assert scoped.require_ads_account("zoca-ads") == "zoca-ads"

    with pytest.raises(AnalyticalAuthorizationError, match="digalco_woocommerce"):
        scoped.require_source("digalco_woocommerce")
    with pytest.raises(AnalyticalAuthorizationError, match="other-gsc"):
        scoped.require_gsc_property("other-gsc")
    with pytest.raises(AnalyticalAuthorizationError, match="zoca-es"):
        scoped.require_ga4_property("zoca-es")
    with pytest.raises(AnalyticalAuthorizationError, match="other-ads"):
        scoped.require_ads_account("other-ads")


def test_production_auth_configuration_fails_closed() -> None:
    with pytest.raises(ValidationError, match="AUTH_MODE must be 'token'"):
        Settings(
            app_env="production",
            postgres_password="strong-prod-secret-value",
            auth_mode="local_dev",
        )

    with pytest.raises(ValidationError, match="API_AUTH_TOKENS_JSON"):
        Settings(
            app_env="production",
            postgres_password="strong-prod-secret-value",
            auth_mode="token",
            api_auth_tokens_json=None,
        )

    token_json = json.dumps(
        [
            {
                "token": "top-secret-bearer-value",
                "principal_id": "prod-analyst",
                "allowed_source_codes": ["zoca_woocommerce"],
                "allowed_gsc_properties": ["zoca-gsc"],
                "allowed_ga4_properties": ["zoca-ga4"],
                "allowed_ads_accounts": ["zoca-ads"],
            }
        ]
    )
    prod = Settings(
        app_env="production",
        postgres_password="strong-prod-secret-value",
        auth_mode="token",
        api_auth_tokens_json=token_json,
    )
    principal = prod.resolve_principal(authorization_header="Bearer top-secret-bearer-value")
    assert principal.principal_id == "prod-analyst"
    assert principal.allowed_source_codes == frozenset({"zoca_woocommerce"})
    assert principal.allow_all_scopes is False
    assert principal.auth_mode == "bearer_token"

    with pytest.raises(AnalyticalAuthenticationError):
        prod.resolve_principal(authorization_header=None)
    with pytest.raises(AnalyticalAuthenticationError):
        prod.resolve_principal(authorization_header="Bearer wrong-token")

    spec = ApiAuthTokenSpec(token="super-secret-value", principal_id="a1")
    assert "super-secret-value" not in repr(spec)


@pytest.mark.asyncio
async def test_application_services_fail_closed_and_enforce_scopes() -> None:
    # No caller principal provided anywhere -> fails closed
    unbound = UnifiedIntelligenceService(repository=AsyncMock())
    with pytest.raises(AnalyticalAuthorizationError, match="PrincipalContext is required"):
        await unbound.get_context()

    zoca_only = PrincipalContext(
        principal_id="tool-caller",
        allowed_source_codes=frozenset({"zoca_woocommerce"}),
        allowed_gsc_properties=frozenset({"zoca-gsc"}),
        allowed_ga4_properties=frozenset({"zoca-ga4"}),
        allowed_ads_accounts=frozenset({"zoca-ads"}),
        auth_mode="test_context",
    )

    intel_repo = AsyncMock()
    intel_repo.get_context.return_value = IntelligenceContext(
        sources=(
            IntelligenceSourceOption(
                code="zoca_woocommerce",
                name="Zoca",
                source_type="woocommerce_rest",
                product_count=10,
                last_import_at=None,
            ),
            IntelligenceSourceOption(
                code="digalco_woocommerce",
                name="Digalco",
                source_type="woocommerce_rest",
                product_count=5,
                last_import_at=None,
            ),
        ),
        gsc_properties=(
            IntelligencePropertyOption(
                property_code="zoca-gsc",
                display_name="Zoca GSC",
                source_kind="real",
                eligible_source_codes=("zoca_woocommerce",),
            ),
            IntelligencePropertyOption(
                property_code="digalco-gsc",
                display_name="Digalco GSC",
                source_kind="real",
                eligible_source_codes=("digalco_woocommerce",),
            ),
        ),
        ga4_properties=(
            IntelligencePropertyOption(
                property_code="zoca-ga4",
                display_name="Zoca GA4",
                source_kind="real",
                eligible_source_codes=("zoca_woocommerce",),
            ),
            IntelligencePropertyOption(
                property_code="zoca-es",
                display_name="Zoca Legacy GA4",
                source_kind="real",
                eligible_source_codes=("zoca_woocommerce",),
            ),
        ),
        categories=("Hardware",),
        category_options=(),
        ads_accounts=(
            IntelligencePropertyOption(
                property_code="zoca-ads",
                display_name="Zoca Ads",
                source_kind="real",
                eligible_source_codes=("zoca_woocommerce",),
            ),
            IntelligencePropertyOption(
                property_code="other-ads",
                display_name="Other Ads",
                source_kind="real",
                eligible_source_codes=("zoca_woocommerce",),
            ),
        ),
    )
    intel_service = UnifiedIntelligenceService(repository=intel_repo)

    filtered_ctx = await intel_service.get_context(principal=zoca_only)
    assert [s.code for s in filtered_ctx.sources] == ["zoca_woocommerce"]
    assert [p.property_code for p in filtered_ctx.gsc_properties] == ["zoca-gsc"]
    assert [p.property_code for p in filtered_ctx.ga4_properties] == ["zoca-ga4"]
    assert [a.property_code for a in filtered_ctx.ads_accounts] == ["zoca-ads"]

    with pytest.raises(AnalyticalAuthorizationError, match="digalco_woocommerce"):
        await intel_service.list_products(
            source_code="digalco_woocommerce",
            date_from=date(2026, 11, 1),
            date_to=date(2026, 11, 2),
            principal=zoca_only,
        )
    intel_repo.list_products.assert_not_awaited()

    with pytest.raises(AnalyticalAuthorizationError, match="zoca-es"):
        await intel_service.list_products(
            source_code="zoca_woocommerce",
            ga4_property_code="zoca-es",
            date_from=date(2026, 11, 1),
            date_to=date(2026, 11, 2),
            principal=zoca_only,
        )

    # Omitted connectors auto-resolve strictly within caller's authorized scope
    await intel_service.list_products(
        source_code="zoca_woocommerce",
        date_from=date(2026, 11, 1),
        date_to=date(2026, 11, 2),
        principal=zoca_only,
    )
    call_kwargs = intel_repo.list_products.call_args.kwargs
    assert call_kwargs["gsc_property_code"] == "zoca-gsc"
    assert call_kwargs["ga4_property_code"] == "zoca-ga4"
    assert call_kwargs["ads_account_code"] == "zoca-ads"

    # Cross-service checks for GSC, GA4, Ads, and Products
    gsc_service = GscQueryService(repository=AsyncMock())
    with pytest.raises(AnalyticalAuthorizationError):
        await gsc_service.get_summary(
            property_code="digalco-gsc",
            date_from=date(2026, 11, 1),
            date_to=date(2026, 11, 2),
            principal=zoca_only,
        )

    ga4_service = AnalyticsQueryService(repository=AsyncMock())
    with pytest.raises(AnalyticalAuthorizationError):
        await ga4_service.get_summary(
            property_code="zoca-es",
            date_from=date(2026, 11, 1),
            date_to=date(2026, 11, 2),
            principal=zoca_only,
        )

    ads_service = AdsQueryService(repository=AsyncMock())
    with pytest.raises(AnalyticalAuthorizationError):
        await ads_service.get_summary(
            account_code="other-ads",
            date_from=date(2026, 11, 1),
            date_to=date(2026, 11, 2),
            principal=zoca_only,
        )

    prod_repo = AsyncMock()
    prod_repo.list_products.return_value = ProductListPage(
        items=(), total=0, page=1, page_size=10, total_pages=1, sources=()
    )
    prod_service = ProductQueryService(repository=prod_repo)
    with pytest.raises(AnalyticalAuthorizationError):
        await prod_service.list_products(
            ProductListQuery(source_code="digalco_woocommerce"),
            principal=zoca_only,
        )
    await prod_service.list_products(ProductListQuery(), principal=zoca_only)
    assert prod_repo.list_products.call_args.args[0].allowed_source_codes == ("zoca_woocommerce",)

    obs_repo = AsyncMock()
    obs_service = ObservabilityQueryService(repository=obs_repo)
    with pytest.raises(AnalyticalAuthorizationError, match="PrincipalContext is required"):
        await obs_service.list_sources_overview()
    with pytest.raises(AnalyticalAuthorizationError, match="digalco_woocommerce"):
        await obs_service.list_candidates_page(
            CandidateFilterQuery(source_pair="zoca_woocommerce:digalco_woocommerce"),
            principal=zoca_only,
        )
    obs_repo.list_candidates_page.assert_not_awaited()
    await obs_service.list_sources_overview(principal=zoca_only)
    assert obs_repo.list_sources_overview.call_args.kwargs["allowed_source_codes"] == (
        "zoca_woocommerce",
    )
