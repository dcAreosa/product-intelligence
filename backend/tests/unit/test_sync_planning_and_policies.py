"""Unit tests for Phase 3A sync policies, scheduling, gap recovery, and bounded WooCommerce sync."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any

import pytest

from product_intelligence.application.woocommerce_metadata_sync import (
    WooCommerceMetadataSyncService,
)
from product_intelligence.application.woocommerce_sync import WooCommerceSyncService
from product_intelligence.domain.categories import (
    CategoryHierarchyUpsertOutcome,
    NormalizedCategoryMetadata,
    PriceTaxBasis,
    PriceTaxBasisUpdateOutcome,
)
from product_intelligence.domain.products import (
    CatalogDiffReport,
    IngestionSummary,
    NormalizedProductInput,
    SourceDescriptor,
)
from product_intelligence.domain.sync import (
    DateInterval,
    SyncExecutionFence,
    SyncValidationError,
)
from product_intelligence.domain.sync_planning import (
    GSC_REPORTING_TIMEZONE,
    SyncSchedulePolicy,
    chunk_date_interval,
    compute_next_scheduled_at,
    default_policy_for_dataset,
    find_missing_intervals,
    intersect_coverage_intervals,
    merge_coverage_intervals,
    mode_covered_by,
    mode_supersedes,
    plan_analytical_sync_windows,
    plan_woocommerce_acquisition,
    resolve_reporting_today,
)
from product_intelligence.domain.woocommerce import (
    WooCommercePage,
    WooCommerceSourceConfig,
    WooCommerceTaxSettingsProbe,
    WooCommerceTransportError,
)


def test_compute_next_scheduled_at_respects_madrid_dst_transitions() -> None:
    policy = SyncSchedulePolicy(
        schedule_timezone="Europe/Madrid",
        daily_hour=4,
        daily_minute=0,
    )
    # Before spring-forward (2026-03-29 02:00 -> 03:00 CEST, UTC+2)
    before_spring = datetime(2026, 3, 28, 22, 0, tzinfo=UTC)  # 23:00 CET
    next_spring = compute_next_scheduled_at(policy=policy, now_utc=before_spring)
    # 2026-03-29 04:00 Europe/Madrid is 02:00 UTC (CEST = UTC+2)
    assert next_spring == datetime(2026, 3, 29, 2, 0, tzinfo=UTC)

    # Before fall-back (2026-10-25 03:00 -> 02:00 CET, UTC+1)
    before_fall = datetime(2026, 10, 24, 22, 30, tzinfo=UTC)  # 2026-10-25 00:30 CEST
    next_fall = compute_next_scheduled_at(policy=policy, now_utc=before_fall)
    # 2026-10-25 04:00 Europe/Madrid is 03:00 UTC (CET = UTC+1)
    assert next_fall == datetime(2026, 10, 25, 3, 0, tzinfo=UTC)


def test_compute_next_scheduled_at_interval_and_daily() -> None:
    interval_policy = default_policy_for_dataset("woocommerce_products")
    now = datetime(2026, 12, 3, 10, 15, tzinfo=UTC)
    # Default interval_minutes=30 -> next 30-min boundary is 10:30 UTC
    assert compute_next_scheduled_at(policy=interval_policy, now_utc=now) == datetime(
        2026, 12, 3, 10, 30, tzinfo=UTC
    )

    daily_policy = default_policy_for_dataset("wpml_localization")
    # 2026-12-03 10:15 UTC = 11:15 CET; next daily run is 2026-12-04 02:45 CET = 01:45 UTC
    assert compute_next_scheduled_at(policy=daily_policy, now_utc=now) == datetime(
        2026, 12, 4, 1, 45, tzinfo=UTC
    )


def test_reporting_today_uses_explicit_timezones() -> None:
    # 2026-12-03 03:30 UTC:
    # - Europe/Madrid (CET, UTC+1): 2026-12-03 04:30 -> 2026-12-03
    # - America/Los_Angeles (PST, UTC-8): 2026-12-02 19:30 -> 2026-12-02
    now_utc = datetime(2026, 12, 3, 3, 30, tzinfo=UTC)
    assert resolve_reporting_today(now_utc=now_utc, reporting_timezone="Europe/Madrid") == date(
        2026, 12, 3
    )
    assert resolve_reporting_today(
        now_utc=now_utc, reporting_timezone=GSC_REPORTING_TIMEZONE
    ) == date(2026, 12, 2)


def test_coverage_interval_merge_intersect_and_missing() -> None:
    merged = merge_coverage_intervals(
        [
            DateInterval(date(2026, 11, 10), date(2026, 11, 20)),
            DateInterval(date(2026, 11, 1), date(2026, 11, 9)),  # adjacent -> merges
            DateInterval(date(2026, 11, 25), date(2026, 11, 30)),  # gap 21..24
        ]
    )
    assert merged == (
        DateInterval(date(2026, 11, 1), date(2026, 11, 20)),
        DateInterval(date(2026, 11, 25), date(2026, 11, 30)),
    )

    # Ads campaign vs product intersection
    campaign_cov = (DateInterval(date(2026, 11, 1), date(2026, 11, 30)),)
    product_cov = (
        DateInterval(date(2026, 11, 1), date(2026, 11, 15)),
        DateInterval(date(2026, 11, 20), date(2026, 11, 28)),
    )
    combined = intersect_coverage_intervals(campaign_cov, product_cov)
    assert combined == (
        DateInterval(date(2026, 11, 1), date(2026, 11, 15)),
        DateInterval(date(2026, 11, 20), date(2026, 11, 28)),
    )

    missing = find_missing_intervals(
        managed_start=date(2026, 11, 1),
        target_end=date(2026, 11, 30),
        covered_intervals=combined,
    )
    assert missing == (
        DateInterval(date(2026, 11, 16), date(2026, 11, 19)),
        DateInterval(date(2026, 11, 29), date(2026, 11, 30)),
    )


def test_chunk_date_interval_splits_deterministically() -> None:
    chunks = chunk_date_interval(DateInterval(date(2026, 11, 1), date(2026, 11, 10)), max_days=4)
    assert chunks == (
        DateInterval(date(2026, 11, 1), date(2026, 11, 4)),
        DateInterval(date(2026, 11, 5), date(2026, 11, 8)),
        DateInterval(date(2026, 11, 9), date(2026, 11, 10)),
    )


def test_plan_analytical_sync_windows_recovers_internal_gaps_and_trailing_outage() -> None:
    policy = SyncSchedulePolicy(
        schedule_timezone="Europe/Madrid",
        daily_hour=4,
        daily_minute=30,
        availability_lag_days=3,
        rolling_window_days=7,
        max_window_days=14,
        max_catchup_days=60,
    )
    now_utc = datetime(
        2026, 12, 3, 12, 0, tzinfo=UTC
    )  # LA date = 2026-12-03, effective end = 11-30
    plan = plan_analytical_sync_windows(
        policy=policy,
        reporting_timezone=GSC_REPORTING_TIMEZONE,
        now_utc=now_utc,
        covered_intervals=(
            DateInterval(date(2026, 10, 1), date(2026, 10, 10)),
            # Internal gap: 2026-10-11 .. 2026-10-28 (18 days -> 2 chunks of 14 + 4)
            DateInterval(date(2026, 10, 29), date(2026, 11, 10)),
            # Trailing outage gap: 2026-11-11 .. 2026-11-30
        ),
        managed_history_start=date(2026, 10, 1),
    )
    assert plan.target_available_end == date(2026, 11, 30)
    assert plan.internal_gaps == (DateInterval(date(2026, 10, 11), date(2026, 10, 28)),)
    assert plan.trailing_missing == DateInterval(date(2026, 11, 11), date(2026, 11, 30))
    windows = [a.window for a in plan.planned_acquisitions]
    assert all(iv.start >= date(2026, 10, 1) for iv in windows)
    assert all((iv.end - iv.start).days + 1 <= 14 for iv in windows)
    assert DateInterval(date(2026, 10, 11), date(2026, 10, 24)) in windows
    assert DateInterval(date(2026, 10, 25), date(2026, 10, 28)) in windows
    assert DateInterval(date(2026, 11, 11), date(2026, 11, 24)) in windows
    assert DateInterval(date(2026, 11, 25), date(2026, 11, 30)) in windows


def test_plan_woocommerce_acquisition_requires_complete_when_watermark_null() -> None:
    policy = default_policy_for_dataset("woocommerce_products")
    now = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)

    no_wm = plan_woocommerce_acquisition(policy=policy, watermark_at=None, now_utc=now)
    assert no_wm.mode == "complete"
    assert no_wm.modified_after is None
    assert no_wm.modified_before is None

    wm = datetime(2026, 12, 3, 6, 0, tzinfo=UTC)
    incr = plan_woocommerce_acquisition(policy=policy, watermark_at=wm, now_utc=now)
    assert incr.mode == "incremental"
    assert incr.modified_after == datetime(2026, 12, 3, 5, 45, tzinfo=UTC)  # 15m overlap
    assert incr.modified_before == now


def test_mode_superseding_and_coverage_rules() -> None:
    assert mode_supersedes("complete", "incremental") is True
    assert mode_supersedes("incremental", "complete") is False
    assert mode_covered_by("incremental", "complete") is True
    assert mode_covered_by("complete", "incremental") is False


class _StubWooRepo:
    def __init__(self) -> None:
        self.import_calls: list[dict[str, Any]] = []
        self.tax_updates: list[dict[str, Any]] = []

    async def import_batch(
        self,
        source: SourceDescriptor,
        fixture_name: str,
        products: Sequence[NormalizedProductInput],
        *,
        records_skipped: int = 0,
        complete_scope: tuple[str, str] | None = None,
        fence: SyncExecutionFence | None = None,
    ) -> IngestionSummary:
        self.import_calls.append(
            {
                "source_code": source.code,
                "count": len(products),
                "complete_scope": complete_scope,
                "fence": fence,
            }
        )
        return IngestionSummary(
            run_id=1,
            source_code=source.code,
            status="succeeded",
            records_total=len(products),
            records_created=len(products),
            records_updated=0,
            records_unchanged=0,
            records_skipped=records_skipped,
            records_deactivated=0,
        )

    async def preview_import_diff(
        self,
        source_code: str,
        products: Sequence[NormalizedProductInput],
        *,
        complete_scope: tuple[str, str] | None = None,
    ) -> CatalogDiffReport:
        return CatalogDiffReport(
            source_code=source_code,
            incoming_total=len(products),
            created_external_ids=(),
            changed_external_ids=(),
            unchanged_external_ids=(),
            deactivated_candidate_external_ids=(),
            missing_existing_external_ids=(),
            dry_run=True,
        )

    async def record_failed_run(
        self,
        source: SourceDescriptor,
        fixture_name: str,
        total_records: int,
        error_summary: str,
    ) -> int:
        return 1

    async def upsert_source_categories_hierarchy(
        self,
        source_code: str,
        categories: Sequence[NormalizedCategoryMetadata],
        *,
        dry_run: bool = False,
        synced_at: datetime | None = None,
        fence: SyncExecutionFence | None = None,
    ) -> CategoryHierarchyUpsertOutcome:
        return CategoryHierarchyUpsertOutcome(
            created_count=0,
            updated_count=0,
            unchanged_count=len(categories),
            all_source_categories=(),
            referenced_external_category_ids=frozenset(),
        )

    async def update_source_price_tax_basis(
        self,
        source_code: str,
        *,
        price_tax_basis: PriceTaxBasis,
        provenance: str | None = None,
        verified_at: datetime | None = None,
        dry_run: bool = False,
        fence: SyncExecutionFence | None = None,
        allow_verified_flip: bool = False,
    ) -> PriceTaxBasisUpdateOutcome:
        self.tax_updates.append(
            {
                "source_code": source_code,
                "price_tax_basis": price_tax_basis,
                "provenance": provenance,
                "allow_verified_flip": allow_verified_flip,
                "fence": fence,
            }
        )
        return PriceTaxBasisUpdateOutcome(
            changed=True,
            preserved_existing=False,
            previous_basis="tax_exclusive",
            effective_basis=price_tax_basis,
            effective_provenance=provenance,
        )


class _StubWooClient:
    def __init__(
        self,
        pages: list[WooCommercePage],
        tax_probes: list[WooCommerceTaxSettingsProbe] | None = None,
    ) -> None:
        self.pages = pages
        self.tax_probes = list(tax_probes or [])
        self.calls: list[dict[str, Any]] = []

    async def fetch_products_page(
        self,
        *,
        page: int,
        per_page: int,
        product_type: str = "simple",
        status: str = "publish",
        language: str = "es",
        modified_after: datetime | None = None,
        modified_before: datetime | None = None,
        fields: tuple[str, ...] | None = None,
    ) -> WooCommercePage:
        self.calls.append(
            {
                "page": page,
                "modified_after": modified_after,
                "modified_before": modified_before,
            }
        )
        return self.pages[page - 1]

    async def fetch_categories_page(
        self,
        *,
        page: int,
        per_page: int,
        language: str,
    ) -> WooCommercePage:
        return WooCommercePage(items=(), page=page, total=0, total_pages=0)

    async def fetch_price_tax_basis(self) -> WooCommerceTaxSettingsProbe:
        return self.tax_probes.pop(0)


def _sample_woo_config() -> WooCommerceSourceConfig:
    return WooCommerceSourceConfig(
        source_code="zoca_woocommerce",
        source_name="Zoca",
        base_url="https://zoca.es",
        consumer_key="ck",
        consumer_secret="cs",
        canonical_hosts=("zoca.es",),
        local_hosts=(),
        currency="EUR",
    )


@pytest.mark.asyncio
async def test_woocommerce_bounded_modified_since_handles_empty_and_header_drift() -> None:
    cfg = _sample_woo_config()
    after = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
    before = datetime(2026, 12, 3, 0, 0, tzinfo=UTC)

    # Empty bounded interval succeeds cleanly
    repo = _StubWooRepo()
    client = _StubWooClient([WooCommercePage(items=(), page=1, total=0, total_pages=0)])
    svc = WooCommerceSyncService(repo, client)
    res = await svc.sync(
        cfg,
        mode="modified_since",
        modified_after=after,
        modified_before=before,
    )
    assert res.fetched_count == 0
    assert res.pagination_complete is True
    assert client.calls[0]["modified_after"] == after
    assert client.calls[0]["modified_before"] == before

    # Header drift mid-pagination aborts without calling import_batch
    drift_repo = _StubWooRepo()
    drift_client = _StubWooClient(
        [
            WooCommercePage(
                items=(
                    {
                        "id": 1,
                        "type": "simple",
                        "status": "publish",
                        "lang": "es",
                        "name": "Prod 1",
                        "sku": "SKU-1",
                        "permalink": "https://zoca.es/p/1",
                        "price": "10.00",
                    },
                ),
                page=1,
                total=2,
                total_pages=2,
            ),
            WooCommercePage(
                items=(),
                page=2,
                total=3,  # Drifted total!
                total_pages=3,
            ),
        ]
    )
    drift_svc = WooCommerceSyncService(drift_repo, drift_client)
    with pytest.raises(WooCommerceTransportError, match="Inconsistent pagination headers"):
        await drift_svc.sync(
            cfg,
            mode="modified_since",
            modified_after=after,
            modified_before=before,
        )
    assert drift_repo.import_calls == []


@pytest.mark.asyncio
async def test_reconcile_catalogue_with_tax_basis_aborts_before_commit_on_mid_scan_flip() -> None:
    cfg = _sample_woo_config()
    repo = _StubWooRepo()
    # Pre-scan says tax_exclusive; post-scan says tax_inclusive with a real product fetched
    client = _StubWooClient(
        pages=[
            WooCommercePage(
                items=(
                    {
                        "id": 10,
                        "type": "simple",
                        "status": "publish",
                        "lang": "es",
                        "name": "Potentially Mixed-Tax Product",
                        "sku": "SKU-MIXED",
                        "permalink": "https://zoca.es/p/10",
                        "price": "121.00",
                    },
                ),
                page=1,
                total=1,
                total_pages=1,
            )
        ],
        tax_probes=[
            WooCommerceTaxSettingsProbe(
                price_tax_basis="tax_exclusive",
                provenance="wc_rest_pre",
                accessible=True,
            ),
            WooCommerceTaxSettingsProbe(
                price_tax_basis="tax_inclusive",
                provenance="wc_rest_post",
                accessible=True,
            ),
        ],
    )
    woo_sync = WooCommerceSyncService(repo, client)
    meta_sync = WooCommerceMetadataSyncService(repo, client)

    with pytest.raises(SyncValidationError, match="changed mid-scan"):
        await meta_sync.reconcile_catalogue_with_tax_basis(cfg, product_sync_service=woo_sync)

    # CRITICAL: Zero inconsistent product rows may be committed!
    assert repo.import_calls == []
    assert len(repo.tax_updates) == 1
    assert repo.tax_updates[0]["price_tax_basis"] == "uncertain_pending_reconciliation"
    assert repo.tax_updates[0]["allow_verified_flip"] is True

    # Failed post-scan probe also aborts BEFORE product commit and marks uncertain
    repo_fail = _StubWooRepo()
    client_fail = _StubWooClient(
        pages=[WooCommercePage(items=(), page=1, total=0, total_pages=0)],
        tax_probes=[
            WooCommerceTaxSettingsProbe(
                price_tax_basis="tax_exclusive",
                provenance="wc_rest_pre",
                accessible=True,
            ),
        ],  # Second probe raises IndexError -> simulated transport/probe failure
    )
    woo_sync_fail = WooCommerceSyncService(repo_fail, client_fail)
    meta_sync_fail = WooCommerceMetadataSyncService(repo_fail, client_fail)
    with pytest.raises(SyncValidationError, match="Post-scan tax-basis probe failed"):
        await meta_sync_fail.reconcile_catalogue_with_tax_basis(
            cfg, product_sync_service=woo_sync_fail
        )
    assert repo_fail.import_calls == []
    assert repo_fail.tax_updates[0]["price_tax_basis"] == "uncertain_pending_reconciliation"
