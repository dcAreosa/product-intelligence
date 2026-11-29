from datetime import date
from unittest.mock import AsyncMock

import pytest

from product_intelligence.application.ads_queries import AdsQueryService
from product_intelligence.application.analytics_queries import AnalyticsQueryService
from product_intelligence.application.gsc_queries import GscQueryService
from product_intelligence.application.intelligence_service import UnifiedIntelligenceService
from product_intelligence.domain.ads import AdsValidationError
from product_intelligence.domain.analytics import AnalyticsValidationError
from product_intelligence.domain.auth import PrincipalContext
from product_intelligence.domain.gsc import GscValidationError
from product_intelligence.domain.intelligence import ComparisonProductTarget
from product_intelligence.domain.policies import (
    DEFAULT_MAX_COHORT_DAYS,
    DEFAULT_MAX_COMPARISON_DAYS,
    DEFAULT_MAX_OVERVIEW_DAYS,
    AnalyticalWindowPolicy,
    validate_inclusive_date_window,
)
from product_intelligence.infrastructure.config import Settings


def test_inclusive_date_window_boundaries() -> None:
    # 2025-01-01..2026-01-01 is 366 inclusive days (non-leap year 365 + 1)
    assert (
        validate_inclusive_date_window(
            date_from=date(2025, 1, 1),
            date_to=date(2026, 1, 1),
            max_days=DEFAULT_MAX_OVERVIEW_DAYS,
            scope_label="overview",
        )
        == 366
    )
    with pytest.raises(ValueError, match="367 inclusive days"):
        validate_inclusive_date_window(
            date_from=date(2025, 1, 1),
            date_to=date(2026, 1, 2),
            max_days=DEFAULT_MAX_OVERVIEW_DAYS,
            scope_label="overview",
        )

    # 2026-01-01..2026-06-29 is 180 inclusive days
    assert (
        validate_inclusive_date_window(
            date_from=date(2026, 1, 1),
            date_to=date(2026, 6, 29),
            max_days=DEFAULT_MAX_COMPARISON_DAYS,
            scope_label="comparison",
        )
        == 180
    )
    with pytest.raises(ValueError, match="181 inclusive days"):
        validate_inclusive_date_window(
            date_from=date(2026, 1, 1),
            date_to=date(2026, 6, 30),
            max_days=DEFAULT_MAX_COHORT_DAYS,
            scope_label="cohort",
        )

    with pytest.raises(ValueError, match="must be <="):
        validate_inclusive_date_window(
            date_from=date(2026, 6, 2),
            date_to=date(2026, 6, 1),
            max_days=30,
            scope_label="overview",
        )


def test_settings_constructs_configurable_window_policy() -> None:
    cfg = Settings(
        analytical_max_overview_days=90,
        analytical_max_comparison_days=45,
        analytical_max_cohort_days=30,
        analytical_statement_timeout_ms=2500,
    )
    policy = cfg.analytical_window_policy()
    assert policy == AnalyticalWindowPolicy(
        max_overview_days=90,
        max_comparison_days=45,
        max_cohort_days=30,
    )
    assert cfg.analytical_statement_timeout_ms == 2500


@pytest.mark.asyncio
async def test_application_services_enforce_window_policies() -> None:
    intel_repo = AsyncMock()
    intel_service = UnifiedIntelligenceService(
        repository=intel_repo,
        window_policy=AnalyticalWindowPolicy(
            max_overview_days=366,
            max_comparison_days=180,
            max_cohort_days=180,
        ),
        default_principal=PrincipalContext.full_readonly_for_tests(),
    )

    with pytest.raises(GscValidationError, match="367 inclusive days"):
        await intel_service.list_products(
            source_code="zoca_woocommerce",
            date_from=date(2025, 1, 1),
            date_to=date(2026, 1, 2),
        )
    intel_repo.list_products.assert_not_awaited()

    with pytest.raises(GscValidationError, match="181 inclusive days"):
        await intel_service.get_product_performance(
            canonical_product_id=1,
            source_code="zoca_woocommerce",
            date_from=date(2026, 1, 1),
            date_to=date(2026, 6, 30),
        )

    with pytest.raises(GscValidationError, match="181 inclusive days"):
        await intel_service.compare_products(
            source_code="zoca_woocommerce",
            targets=(
                ComparisonProductTarget(canonical_product_id=1),
                ComparisonProductTarget(canonical_product_id=2),
            ),
            date_from=date(2026, 1, 1),
            date_to=date(2026, 6, 30),
        )

    with pytest.raises(GscValidationError, match="181 inclusive days"):
        await intel_service.compare_periods(
            source_code="zoca_woocommerce",
            targets=(ComparisonProductTarget(canonical_product_id=1),),
            date_from=date(2026, 1, 1),
            date_to=date(2026, 6, 30),
        )

    with pytest.raises(GscValidationError, match="181 inclusive days"):
        await intel_service.compare_cohort(
            source_code="zoca_woocommerce",
            target=ComparisonProductTarget(canonical_product_id=1),
            cohort_type="same_category",
            date_from=date(2026, 1, 1),
            date_to=date(2026, 6, 30),
        )

    gsc_service = GscQueryService(
        repository=AsyncMock(),
        default_principal=PrincipalContext.full_readonly_for_tests(),
    )
    with pytest.raises(GscValidationError, match="367 inclusive days"):
        await gsc_service.get_summary(
            property_code="zoca-gsc",
            date_from=date(2025, 1, 1),
            date_to=date(2026, 1, 2),
        )

    ga4_service = AnalyticsQueryService(
        repository=AsyncMock(),
        default_principal=PrincipalContext.full_readonly_for_tests(),
    )
    with pytest.raises(AnalyticsValidationError, match="367 inclusive days"):
        await ga4_service.get_summary(
            property_code="zoca-ga4",
            date_from=date(2025, 1, 1),
            date_to=date(2026, 1, 2),
        )

    ads_service = AdsQueryService(
        repository=AsyncMock(),
        default_principal=PrincipalContext.full_readonly_for_tests(),
    )
    with pytest.raises(AdsValidationError, match="367 inclusive days"):
        await ads_service.get_summary(
            account_code="zoca-ads",
            date_from=date(2025, 1, 1),
            date_to=date(2026, 1, 2),
        )
    with pytest.raises(AdsValidationError, match="367 inclusive days"):
        await ads_service.list_campaigns(
            account_code="zoca-ads",
            date_from=date(2025, 1, 1),
            date_to=date(2026, 1, 2),
        )
    with pytest.raises(AdsValidationError, match="367 inclusive days"):
        await ads_service.list_products(
            account_code="zoca-ads",
            date_from=date(2025, 1, 1),
            date_to=date(2026, 1, 2),
        )
