import argparse
import asyncio
import contextlib
import json
import os
import sys
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import cast

from sqlalchemy import select

from product_intelligence.application.ads_sync import AdsSyncService
from product_intelligence.application.ai_cost import load_pricing_table_from_json
from product_intelligence.application.ai_eval_runner import EvalMode, run_ai_analyst_eval
from product_intelligence.application.analytics_eval import evaluate_analytics_attribution
from product_intelligence.application.analytics_ingestion import AnalyticsIngestionService
from product_intelligence.application.ga4_sync import Ga4ReportSyncService
from product_intelligence.application.gsc_sync import (
    GscAliasImportService,
    GscReportSyncService,
)
from product_intelligence.application.localization_sync import LocalizationSyncService
from product_intelligence.application.product_ingestion import ProductIngestionService
from product_intelligence.application.reconciliation_eval import evaluate_against_ground_truth
from product_intelligence.application.reconciliation_service import (
    ObservabilityQueryService,
    ReconciliationService,
)
from product_intelligence.application.woocommerce_metadata_sync import (
    WooCommerceMetadataSyncService,
)
from product_intelligence.application.woocommerce_sync import WooCommerceSyncService
from product_intelligence.domain.ads import (
    AdsAccountConfig,
    AdsConfigurationError,
    AdsLifecycleStatus,
    AdsNotFoundError,
    AdsReportType,
    AdsTransportError,
    AdsValidationError,
    normalize_customer_id,
)
from product_intelligence.domain.analytics import (
    AnalyticsNotFoundError,
    AnalyticsPropertyConfig,
    AnalyticsValidationError,
    Ga4FactRecord,
    PropertyLifecycleStatus,
)
from product_intelligence.domain.auth import (
    AnalyticalAuthenticationError,
    AnalyticalAuthorizationError,
    PrincipalContext,
)
from product_intelligence.domain.ga4_connector import (
    Ga4ConfigurationError,
    Ga4ConnectorConfig,
    Ga4TransportError,
)
from product_intelligence.domain.gsc import (
    GscConflictError,
    GscNotFoundError,
    GscPropertyConfig,
    GscValidationError,
)
from product_intelligence.domain.gsc_auth import (
    GscConfigurationError,
    GscTransportError,
)
from product_intelligence.domain.localization import LocalizationSnapshotMode
from product_intelligence.domain.products import ProductValidationError
from product_intelligence.domain.reconciliation import (
    ReconciliationConflictError,
    ReconciliationNotFoundError,
)
from product_intelligence.domain.sync import (
    VALID_SYNC_DATASET_KINDS,
    VALID_SYNC_JOB_MODES,
    SyncDatasetKind,
    SyncJobMode,
    SyncLockConflictError,
    SyncValidationError,
)
from product_intelligence.domain.sync_planning import (
    GSC_REPORTING_TIMEZONE,
    SyncSchedulePolicy,
    plan_analytical_sync_windows,
    plan_woocommerce_acquisition,
)
from product_intelligence.domain.woocommerce import (
    SyncMode,
    WooCommerceSourceConfig,
    WooCommerceTransportError,
)
from product_intelligence.infrastructure.config import Settings, get_settings
from product_intelligence.infrastructure.db.ads_repository import SqlAlchemyAdsIngestionRepository
from product_intelligence.infrastructure.db.analytics_repository import (
    SqlAlchemyAnalyticsIngestionRepository,
    SqlAlchemyAnalyticsQueryRepository,
)
from product_intelligence.infrastructure.db.demo_seeder import seed_offline_demo_dataset
from product_intelligence.infrastructure.db.gsc_repository import (
    SqlAlchemyGscIngestionRepository,
)
from product_intelligence.infrastructure.db.localization_repository import (
    SqlAlchemyLocalizationSyncRepository,
)
from product_intelligence.infrastructure.db.models import SourceSystemModel
from product_intelligence.infrastructure.db.product_repository import (
    SqlAlchemyProductIngestionRepository,
)
from product_intelligence.infrastructure.db.reconciliation_repository import (
    SqlAlchemyObservabilityQueryRepository,
    SqlAlchemyReconciliationRepository,
)
from product_intelligence.infrastructure.db.session import DatabaseManager
from product_intelligence.infrastructure.db.sync_lock_resolver import (
    resolve_ads_lock_keys,
    resolve_catalogue_lock_keys,
    resolve_ga4_lock_keys,
    resolve_gsc_lock_keys,
)
from product_intelligence.infrastructure.db.sync_locks import (
    PostgresExecutionLockManager,
    gsc_token_file_lock_key,
)
from product_intelligence.infrastructure.db.sync_repository import SqlAlchemySyncStateRepository
from product_intelligence.infrastructure.gsc.auth import (
    HttpxGscSitesClient,
    InstalledAppGscTokenProvider,
)
from product_intelligence.infrastructure.gsc.client import HttpxGscSearchAnalyticsClient
from product_intelligence.infrastructure.llm import (
    LlamaCppClientConfig,
    LlamaCppHttpClient,
    OpenAiResponsesClientConfig,
    OpenAiResponsesHttpClient,
)
from product_intelligence.infrastructure.logging import configure_logging
from product_intelligence.infrastructure.mcp import run_mcp_stdio
from product_intelligence.infrastructure.woocommerce.client import HttpxWooCommerceClient

DEFAULT_FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "woocommerce_products.json"
DEFAULT_US_FIXTURE = DEFAULT_FIXTURE.with_name("woocommerce_us_products.json")
DEFAULT_GROUND_TRUTH = (
    Path(__file__).resolve().parents[2] / "fixtures" / "reconciliation_ground_truth.json"
)
DEFAULT_GA4_PROPERTIES = DEFAULT_FIXTURE.with_name("ga4_properties.json")
DEFAULT_GA4_EU_FIXTURE = DEFAULT_FIXTURE.with_name("ga4_daily_eu.json")
DEFAULT_GA4_GROUND_TRUTH = DEFAULT_FIXTURE.with_name("ga4_attribution_ground_truth.json")


async def _run_import(fixture_path: Path) -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    db_manager = DatabaseManager(settings.database_url)
    try:
        repo = SqlAlchemyProductIngestionRepository(db_manager.session_factory)
        service = ProductIngestionService(repo)
        summary = await service.import_fixture_file(fixture_path)
        print(
            f"Import run #{summary.run_id} ({summary.source_code}) {summary.status}: "
            f"total={summary.records_total}, created={summary.records_created}, "
            f"updated={summary.records_updated}, unchanged={summary.records_unchanged}"
        )
        return 0
    except ProductValidationError as exc:
        print(f"Import rejected: {exc}", file=sys.stderr)
        return 1
    finally:
        await db_manager.dispose()


async def _run_reconcile(
    action: str,
    *,
    target_id: int | None = None,
    reason: str | None = None,
    dry_run: bool = False,
) -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    db_manager = DatabaseManager(settings.database_url)
    try:
        repo = SqlAlchemyReconciliationRepository(db_manager.session_factory)
        service = ReconciliationService(repo)
        if action == "generate":
            report = await service.generate_candidates(dry_run=dry_run)
            prefix = (
                "Reconciliation candidates [DRY RUN]" if dry_run else "Reconciliation candidates"
            )
            print(
                f"{prefix}: evaluated_pairs={report.evaluated_pairs}, "
                f"created={report.created_candidates}, updated={report.updated_candidates}, "
                f"superseded={report.superseded_candidates}, "
                f"preserved_decisions={report.preserved_decisions}"
            )
            return 0
        if action == "accept" and target_id is not None:
            outcome = await service.accept_candidate(target_id, reason=reason)
            print(
                f"Accepted candidate #{outcome.candidate_id}: "
                f"source_product #{outcome.source_product_id} -> "
                f"canonical #{outcome.target_canonical_product_id}"
            )
            return 0
        if action == "reject" and target_id is not None:
            outcome = await service.reject_candidate(target_id, reason=reason)
            print(f"Rejected candidate #{outcome.candidate_id}")
            return 0
        if action == "split" and target_id is not None:
            outcome = await service.split_product(target_id, reason=reason)
            print(
                f"Split source_product #{outcome.source_product_id}: "
                f"canonical #{outcome.previous_canonical_product_id} -> "
                f"#{outcome.target_canonical_product_id}"
            )
            return 0
        if action == "evaluate":
            obs_repo = SqlAlchemyObservabilityQueryRepository(db_manager.session_factory)
            obs_service = ObservabilityQueryService(
                obs_repo,
                default_principal=PrincipalContext(
                    principal_id="cli-operator",
                    role="admin_readonly",
                    allow_all_scopes=True,
                    auth_mode="local_dev",
                ),
            )
            snapshots = await repo.list_product_snapshots()
            candidates = await obs_service.list_candidates(limit=500)
            active_pairs = [
                (c.left_id, c.right_id) for c in candidates if c.status in ("pending", "accepted")
            ]
            eval_report = evaluate_against_ground_truth(
                DEFAULT_GROUND_TRUTH,
                snapshots,
                active_pairs,
                fixture_paths=[DEFAULT_FIXTURE, DEFAULT_US_FIXTURE],
            )
            p = eval_report.proposed_candidates
            c_m = eval_report.confirmed_links
            print(
                f"Evaluated sources: {', '.join(eval_report.evaluated_sources)}\n"
                f"Ground truth pairs: {eval_report.ground_truth_pairs}\n"
                f"Proposed candidates -> TP={p.true_positives}, FP={p.false_positives}, "
                f"FN={p.false_negatives}, Precision={p.precision}, Recall={p.recall}, F1={p.f1}\n"
                f"Confirmed links     -> TP={c_m.true_positives}, FP={c_m.false_positives}, "
                f"FN={c_m.false_negatives}, Precision={c_m.precision}, "
                f"Recall={c_m.recall}, F1={c_m.f1}"
            )
            if eval_report.missing_ground_truth_records:
                missing_str = ", ".join(
                    f"{src}:{ext}" for src, ext in eval_report.missing_ground_truth_records
                )
                print(
                    f"Missing ground-truth records: {missing_str}",
                    file=sys.stderr,
                )
                return 1
            return 0
        return 1
    except (ReconciliationNotFoundError, ReconciliationConflictError) as exc:
        print(f"Reconciliation error: {exc}", file=sys.stderr)
        return 1
    finally:
        await db_manager.dispose()


async def _run_analytics_seed(properties_path: Path) -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    db_manager = DatabaseManager(settings.database_url)
    try:
        repo = SqlAlchemyAnalyticsIngestionRepository(db_manager.session_factory)
        service = AnalyticsIngestionService(repo)
        props = await service.seed_properties_file(properties_path)
        for prop in props:
            print(
                f"Seeded analytics property '{prop.property_code}' "
                f"({prop.currency_code}, {prop.time_zone}, strategy={prop.item_id_strategy}, "
                f"sources={list(prop.eligible_source_codes)})"
            )
        return 0
    except AnalyticsValidationError as exc:
        print(f"Property seed rejected: {exc}", file=sys.stderr)
        return 1
    finally:
        await db_manager.dispose()


async def _run_analytics_import(fixture_path: Path) -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    db_manager = DatabaseManager(settings.database_url)
    try:
        repo = SqlAlchemyAnalyticsIngestionRepository(db_manager.session_factory)
        service = AnalyticsIngestionService(repo)
        summary = await service.import_report_file(fixture_path)
        print(
            f"Analytics import run #{summary.run_id} ({summary.property_code}) {summary.status}: "
            f"total={summary.records_total}, created={summary.records_created}, "
            f"updated={summary.records_updated}, unchanged={summary.records_unchanged}, "
            f"removed={summary.records_removed}"
        )
        return 0
    except (AnalyticsValidationError, AnalyticsNotFoundError) as exc:
        print(f"Analytics import rejected: {exc}", file=sys.stderr)
        return 1
    finally:
        await db_manager.dispose()


async def _run_analytics_evaluate(ground_truth_path: Path) -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    db_manager = DatabaseManager(settings.database_url)
    try:
        query_repo = SqlAlchemyAnalyticsQueryRepository(db_manager.session_factory)
        prop_views = await query_repo.list_properties()
        prop_configs = [
            AnalyticsPropertyConfig(
                property_code=p.property_code,
                display_name=p.display_name,
                time_zone=p.time_zone,
                currency_code=p.currency_code,
                eligible_source_codes=p.eligible_source_codes,
                item_id_strategy=p.item_id_strategy,
                config_version=p.config_version,
            )
            for p in prop_views
        ]
        all_sources = sorted({sc for p in prop_configs for sc in p.eligible_source_codes})
        catalog_candidates = await query_repo.list_eligible_catalog_candidates(all_sources)
        facts: list[Ga4FactRecord] = []
        for prop in prop_configs:
            prop_facts = await query_repo.list_facts_for_window(
                property_code=prop.property_code,
                date_from=date(2000, 1, 1),
                date_to=date(2100, 12, 31),
            )
            facts.extend(prop_facts)

        report = evaluate_analytics_attribution(
            ground_truth_path=ground_truth_path,
            properties=prop_configs,
            facts=facts,
            catalog_candidates=catalog_candidates,
        )
        print(
            f"Analytics attribution evaluation "
            f"(universe={report.evaluated_identities} identities):\n"
            f"Identity accuracy -> TP={report.true_positives}, FP={report.false_positives}, "
            f"FN={report.false_negatives}, "
            f"Precision={report.precision}, Recall={report.recall}, F1={report.f1}\n"
            f"Attributed row coverage (matched/total rows, not accuracy) -> "
            f"{report.observation_row_coverage}\n"
            f"Attributed view-weighted coverage (matched/total views, not accuracy) -> "
            f"{report.item_view_weighted_coverage}"
        )
        if report.missing_identities:
            missing = ", ".join(f"{p}:{i}:{v or '<none>'}" for p, i, v in report.missing_identities)
            print(f"Missing ground-truth identities: {missing}", file=sys.stderr)
            return 1
        return 0
    finally:
        await db_manager.dispose()


def _build_woo_config(
    settings: Settings,
    *,
    source: str,
    per_page: int | None,
    verify_ssl: bool | None,
) -> WooCommerceSourceConfig:
    if source == "zoca":
        base_url = settings.woo_zoca_base_url
        key = settings.woo_zoca_consumer_key
        secret = settings.woo_zoca_consumer_secret
        source_code = "zoca_woocommerce"
        source_name = "Zoca WooCommerce (B2C)"
    elif source == "digalco":
        base_url = settings.woo_digalco_base_url
        key = settings.woo_digalco_consumer_key
        secret = settings.woo_digalco_consumer_secret
        source_code = "digalco_woocommerce"
        source_name = "Digalco WooCommerce (B2B)"
    else:
        raise ValueError(f"Unsupported WooCommerce source: {source}")

    if not base_url or not key or not secret:
        raise ValueError(
            f"Missing WooCommerce credentials/URL for '{source}'. "
            f"Set WOO_{source.upper()}_BASE_URL, WOO_{source.upper()}_CONSUMER_KEY, "
            f"and WOO_{source.upper()}_CONSUMER_SECRET."
        )

    canonical_hosts, local_hosts = settings.resolve_woo_hosts(source)
    media_delivery_host = settings.resolve_woo_media_delivery_host(source)
    return WooCommerceSourceConfig(
        source_code=source_code,
        source_name=source_name,
        base_url=base_url,
        consumer_key=key,
        consumer_secret=secret,
        currency="EUR",
        language_code="es",
        per_page=per_page if per_page is not None else settings.woo_per_page,
        timeout_seconds=settings.woo_timeout_seconds,
        verify_ssl=verify_ssl if verify_ssl is not None else settings.woo_verify_ssl,
        canonical_hosts=canonical_hosts,
        local_hosts=local_hosts,
        media_delivery_host=media_delivery_host,
    )


async def _run_woocommerce_import(
    *,
    source: str,
    mode: SyncMode,
    sample_limit: int,
    per_page: int | None,
    verify_ssl: bool | None,
    dry_run: bool = False,
    modified_after: datetime | None = None,
    modified_before: datetime | None = None,
) -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    try:
        config = _build_woo_config(
            settings,
            source=source,
            per_page=per_page,
            verify_ssl=verify_ssl,
        )
    except ValueError as exc:
        print(f"WooCommerce configuration error: {exc}", file=sys.stderr)
        return 1

    db_manager = DatabaseManager(settings.database_url)
    lock_mgr = PostgresExecutionLockManager(settings.database_url)
    try:
        locks = (
            ()
            if dry_run
            else await resolve_catalogue_lock_keys(db_manager.session_factory, config.source_code)
        )
        async with lock_mgr.acquire(locks):
            repo = SqlAlchemyProductIngestionRepository(db_manager.session_factory)
            client = HttpxWooCommerceClient(config)
            service = WooCommerceSyncService(repo, client)
            result = await service.sync(
                config,
                mode=mode,
                sample_limit=sample_limit,
                modified_after=modified_after,
                modified_before=modified_before,
                dry_run=dry_run,
            )
        prefix = "WooCommerce DRY-RUN" if result.dry_run else f"WooCommerce sync #{result.run_id}"
        print(
            f"{prefix} ({result.source_code}, mode={result.mode}): "
            f"fetched={result.fetched_count}, imported={result.imported_count} "
            f"(created={result.created_count}, updated={result.updated_count}, "
            f"unchanged={result.unchanged_count}), skipped={result.skipped_count} "
            f"{result.skip_reasons}, rejected={result.rejected_count} {result.reject_reasons}, "
            f"deactivated={result.deactivated_count} "
            f"(candidates={len(result.deactivated_candidate_external_ids)}), "
            f"fallback_langs={result.unexpected_fallback_languages}, "
            f"dup_ext_ids={len(result.duplicate_external_ids)}, "
            f"pages={result.pages_fetched}/{result.expected_total_pages}, "
            f"complete={result.pagination_complete}, "
            f"missing_sku={result.missing_sku_count}, dup_skus={len(result.duplicate_skus)}, "
            f"duration={result.duration_seconds}s"
        )
        return 0
    except (WooCommerceTransportError, SyncLockConflictError) as exc:
        print(f"WooCommerce sync failed: {exc}", file=sys.stderr)
        return 1
    finally:
        await db_manager.dispose()


def _build_ga4_config(settings: Settings, *, source: str) -> Ga4ConnectorConfig:
    if source == "zoca":
        prop_id = settings.ga4_zoca_property_id
        prop_code = settings.ga4_zoca_property_code
        display_name = settings.ga4_zoca_display_name
        time_zone = settings.ga4_zoca_time_zone
        currency_code = settings.ga4_zoca_currency_code
        lifecycle_status = settings.ga4_zoca_lifecycle_status
        is_preferred = settings.ga4_zoca_is_preferred
        eligible_sources = ("zoca_woocommerce",)
    elif source == "digalco":
        prop_id = settings.ga4_digalco_property_id
        prop_code = settings.ga4_digalco_property_code
        display_name = settings.ga4_digalco_display_name
        time_zone = settings.ga4_digalco_time_zone
        currency_code = settings.ga4_digalco_currency_code
        lifecycle_status = settings.ga4_digalco_lifecycle_status
        is_preferred = settings.ga4_digalco_is_preferred
        eligible_sources = ("digalco_woocommerce",)
    else:
        raise Ga4ConfigurationError(f"Unsupported GA4 source '{source}'.")

    if not prop_id or not prop_id.strip():
        raise Ga4ConfigurationError(
            f"Missing GA4_{source.upper()}_PROPERTY_ID in environment or .env."
        )
    if not settings.ga4_credentials_path and not settings.ga4_credentials_json:
        raise Ga4ConfigurationError(
            "Missing GA4_CREDENTIALS_PATH or GA4_CREDENTIALS_JSON in environment or .env."
        )

    return Ga4ConnectorConfig(
        property_code=prop_code,
        ga4_property_id=prop_id.strip(),
        display_name=display_name,
        time_zone=time_zone,
        currency_code=currency_code,
        eligible_source_codes=eligible_sources,
        item_id_strategy="sku_then_external_id",
        lifecycle_status=lifecycle_status,
        is_preferred=is_preferred,
        credentials_path=settings.ga4_credentials_path,
        credentials_json=settings.ga4_credentials_json,
        timeout_seconds=settings.ga4_timeout_seconds,
        page_limit=settings.ga4_page_limit,
    )


async def _run_configure_ga4_property(
    *,
    property_code: str,
    ga4_property_id: str,
    display_name: str,
    source_code: str,
    time_zone: str,
    currency_code: str,
    lifecycle_status: PropertyLifecycleStatus,
    is_preferred: bool,
) -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    db_manager = DatabaseManager(settings.database_url)
    try:
        repo = SqlAlchemyAnalyticsIngestionRepository(db_manager.session_factory)
        saved = await repo.upsert_property(
            AnalyticsPropertyConfig(
                property_code=property_code.strip(),
                ga4_property_id=ga4_property_id.strip(),
                display_name=display_name.strip(),
                time_zone=time_zone.strip(),
                currency_code=currency_code.strip().upper(),
                eligible_source_codes=(source_code.strip(),),
                item_id_strategy="sku_then_external_id",
                source_kind="ga4_data_api",
                lifecycle_status=lifecycle_status,
                is_preferred=is_preferred,
                config_version=1,
            )
        )
        print(
            f"Configured GA4 property '{saved.property_code}' "
            f"(ga4_property_id={saved.ga4_property_id}, status={saved.lifecycle_status}, "
            f"preferred={saved.is_preferred}, sources={list(saved.eligible_source_codes)})"
        )
        return 0
    except AnalyticsValidationError as exc:
        print(f"GA4 property configuration rejected: {exc}", file=sys.stderr)
        return 1
    finally:
        await db_manager.dispose()


async def _run_ga4_live_import(
    *,
    source: str,
    date_start: date,
    date_end: date,
    skip_compatibility_check: bool = False,
) -> int:
    from product_intelligence.infrastructure.ga4.client import (
        HttpxGa4DataApiClient,
        ServiceAccountTokenProvider,
    )

    settings = get_settings()
    try:
        config = _build_ga4_config(settings, source=source)
    except Ga4ConfigurationError as exc:
        print(f"GA4 configuration error: {exc}", file=sys.stderr)
        return 1

    db_manager = DatabaseManager(settings.database_url)
    lock_mgr = PostgresExecutionLockManager(settings.database_url)
    try:
        locks = await resolve_ga4_lock_keys(db_manager.session_factory, config.property_code)
        async with lock_mgr.acquire(locks):
            ingestion_repo = SqlAlchemyAnalyticsIngestionRepository(db_manager.session_factory)
            ingestion_service = AnalyticsIngestionService(ingestion_repo)
            token_provider = ServiceAccountTokenProvider(
                credentials_path=config.credentials_path,
                credentials_json=config.credentials_json,
            )
            client = HttpxGa4DataApiClient(
                token_provider=token_provider,
                timeout_seconds=config.timeout_seconds,
                max_retries=config.max_retries,
            )
            sync_service = Ga4ReportSyncService(
                client=client,
                ingestion_service=ingestion_service,
                ingestion_repository=ingestion_repo,
            )
            result = await sync_service.sync_report(
                config,
                date_start=date_start,
                date_end=date_end,
                skip_compatibility_check=skip_compatibility_check,
            )
        summary = result.import_summary
        print(
            f"GA4 Data API sync #{summary.run_id} ({result.property_code} / "
            f"property {result.ga4_property_id}, {result.date_start}..{result.date_end}): "
            f"fetched={result.rows_fetched}/{result.total_row_count}, "
            f"created={summary.records_created}, updated={summary.records_updated}, "
            f"unchanged={summary.records_unchanged}, removed={summary.records_removed}"
        )
        return 0
    except (
        Ga4ConfigurationError,
        Ga4TransportError,
        AnalyticsValidationError,
        SyncLockConflictError,
    ) as exc:
        print(f"GA4 Data API sync failed: {exc}", file=sys.stderr)
        return 1
    finally:
        await db_manager.dispose()


async def _run_gsc_auth(*, port: int = 0, open_browser: bool = False) -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    lock_mgr = PostgresExecutionLockManager(settings.database_url)
    locks = (
        (gsc_token_file_lock_key(settings.gsc_oauth_token_path),)
        if settings.gsc_oauth_token_path
        else ()
    )
    provider = InstalledAppGscTokenProvider(
        client_secrets_path=settings.gsc_oauth_client_path,
        token_path=settings.gsc_oauth_token_path,
    )
    try:
        async with lock_mgr.acquire(locks):
            saved_path = provider.authorize_interactive(
                host="localhost",
                port=port,
                open_browser=open_browser,
            )
        print(f"GSC OAuth token saved with 0600 permissions at: {saved_path}", flush=True)
        return 0
    except (GscConfigurationError, GscTransportError, SyncLockConflictError) as exc:
        print(f"GSC OAuth authorization failed: {exc}", file=sys.stderr)
        return 1


async def _run_gsc_sites() -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    lock_mgr = PostgresExecutionLockManager(settings.database_url)
    locks = (
        (gsc_token_file_lock_key(settings.gsc_oauth_token_path),)
        if settings.gsc_oauth_token_path
        else ()
    )
    provider = InstalledAppGscTokenProvider(
        client_secrets_path=settings.gsc_oauth_client_path,
        token_path=settings.gsc_oauth_token_path,
    )
    client = HttpxGscSitesClient(
        token_provider=provider,
        timeout_seconds=settings.gsc_timeout_seconds,
    )
    try:
        async with lock_mgr.acquire(locks):
            sites = await client.list_sites()
        if not sites:
            print("No Search Console properties are accessible for this account.")
            return 0
        print(f"Accessible Search Console properties ({len(sites)}):")
        zoca_matches = [s for s in sites if "zoca" in s.site_url.lower()]
        for entry in sites:
            print(f"  - siteUrl={entry.site_url} | permissionLevel={entry.permission_level}")
        if zoca_matches:
            print("Zoca property matches:")
            for entry in zoca_matches:
                print(f"  * {entry.site_url} ({entry.permission_level})")
        else:
            print("No property matching 'zoca' was found in the accessible sites list.")
        return 0
    except (GscConfigurationError, GscTransportError, SyncLockConflictError) as exc:
        print(f"GSC site listing failed: {exc}", file=sys.stderr)
        return 1


async def _run_gsc_live_import(
    *,
    source: str,
    date_start: date,
    date_end: date,
) -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    if source != "zoca":
        print(f"Unsupported GSC source '{source}'.", file=sys.stderr)
        return 1

    config = GscPropertyConfig(
        property_code="zoca-gsc",
        display_name="Zoca Search Console",
        site_url="https://zoca.es/",
        canonical_hosts=("zoca.es", "www.zoca.es"),
        snapshot_hosts=("zoca-local.ddev.site",),
        eligible_source_codes=("zoca_woocommerce",),
        search_type="web",
        source_kind="gsc_api",
    )
    db_manager = DatabaseManager(settings.database_url)
    lock_mgr = PostgresExecutionLockManager(settings.database_url)
    try:
        locks = await resolve_gsc_lock_keys(
            db_manager.session_factory,
            config.property_code,
            token_path=settings.gsc_oauth_token_path,
        )
        async with lock_mgr.acquire(locks):
            repo = SqlAlchemyGscIngestionRepository(db_manager.session_factory)
            token_provider = InstalledAppGscTokenProvider(
                client_secrets_path=settings.gsc_oauth_client_path,
                token_path=settings.gsc_oauth_token_path,
            )
            client = HttpxGscSearchAnalyticsClient(
                token_provider=token_provider,
                timeout_seconds=settings.gsc_timeout_seconds,
            )
            sync_service = GscReportSyncService(
                client=client,
                ingestion_repository=repo,
            )
            result = await sync_service.sync_report(
                config,
                date_start=date_start,
                date_end=date_end,
            )
        summary = result.import_summary
        print(
            f"GSC sync #{summary.run_id} ({result.property_code} / {result.site_url}, "
            f"{result.date_start}..{result.date_end}): "
            f"fetched={result.rows_fetched}, pages={result.pages_fetched}, "
            f"created={summary.records_created}, updated={summary.records_updated}, "
            f"unchanged={summary.records_unchanged}, removed={summary.records_removed}"
        )
        return 0
    except (
        GscConfigurationError,
        GscTransportError,
        GscValidationError,
        GscNotFoundError,
        SyncLockConflictError,
    ) as exc:
        print(f"GSC sync failed: {exc}", file=sys.stderr)
        return 1
    finally:
        await db_manager.dispose()


async def _run_gsc_wpml_alias_import(
    *,
    source_code: str,
    tsv_path: Path,
    base_url: str,
) -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    db_manager = DatabaseManager(settings.database_url)
    lock_mgr = PostgresExecutionLockManager(settings.database_url)
    try:
        locks = await resolve_catalogue_lock_keys(db_manager.session_factory, source_code)
        async with lock_mgr.acquire(locks):
            repo = SqlAlchemyGscIngestionRepository(db_manager.session_factory)
            service = GscAliasImportService(repo)
            created, updated = await service.import_wpml_tsv(
                source_code=source_code,
                tsv_path=tsv_path,
                base_url=base_url,
            )
        print(f"WPML URL alias sync ({source_code}): created={created}, updated={updated}")
        return 0
    except (GscValidationError, GscConflictError, GscNotFoundError, SyncLockConflictError) as exc:
        print(f"WPML URL alias sync failed: {exc}", file=sys.stderr)
        return 1
    finally:
        await db_manager.dispose()


async def _run_sync_localization_snapshot(
    *,
    source_code: str,
    snapshot_id: str,
    snapshot_mode: LocalizationSnapshotMode,
    translations_tsv: Path,
    primary_tsv: Path | None,
    base_url: str,
    allowed_hosts: list[str],
    fallback_languages: list[str],
    dry_run: bool = False,
) -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    db_manager = DatabaseManager(settings.database_url)
    lock_mgr = PostgresExecutionLockManager(settings.database_url)
    try:
        locks = (
            ()
            if dry_run
            else await resolve_catalogue_lock_keys(db_manager.session_factory, source_code)
        )
        async with lock_mgr.acquire(locks):
            repo = SqlAlchemyLocalizationSyncRepository(db_manager.session_factory)
            service = LocalizationSyncService(repo)
            summary = await service.sync_from_wpml_tsv(
                source_code=source_code,
                snapshot_id=snapshot_id,
                snapshot_mode=snapshot_mode,
                allowed_hosts=allowed_hosts,
                base_url=base_url,
                translations_tsv_path=translations_tsv,
                primary_tsv_path=primary_tsv,
                display_as_translated_languages=fallback_languages,
                dry_run=dry_run,
            )
        prefix = (
            "Localization DRY-RUN" if summary.dry_run else f"Localization sync #{summary.run_id}"
        )
        print(
            f"{prefix} ({summary.source_code}, "
            f"mode={summary.snapshot_mode}, snapshot={summary.snapshot_id}): "
            f"primary_validated={summary.primary_validated}, "
            f"primary_missing={summary.primary_missing}, "
            f"created={summary.records_created}, updated={summary.records_updated}, "
            f"unchanged={summary.records_unchanged}, deactivated={summary.records_deactivated}, "
            f"skipped={summary.records_skipped}"
        )
        return 0
    except (GscValidationError, GscConflictError, GscNotFoundError, SyncLockConflictError) as exc:
        print(f"Localization sync failed: {exc}", file=sys.stderr)
        return 1
    finally:
        await db_manager.dispose()


async def _run_sync_localization_rest(
    *,
    source: str,
    snapshot_mode: LocalizationSnapshotMode,
    snapshot_id: str | None,
    batch_size: int,
    sample_limit: int | None,
    fallback_languages: list[str],
    verify_ssl: bool | None,
    dry_run: bool = False,
) -> int:
    from urllib.parse import urlparse

    settings = get_settings()
    configure_logging(settings.log_level)
    try:
        config = _build_woo_config(
            settings,
            source=source,
            per_page=batch_size,
            verify_ssl=verify_ssl,
        )
    except ValueError as exc:
        print(f"WooCommerce configuration error: {exc}", file=sys.stderr)
        return 1

    allowed_hosts: list[str] = list(config.canonical_hosts) + list(config.local_hosts)
    parsed_host = (urlparse(config.base_url).hostname or "").strip().lower()
    if parsed_host and parsed_host not in {h.lower() for h in allowed_hosts}:
        allowed_hosts.append(parsed_host)

    effective_snapshot_id = snapshot_id or (
        f"{config.source_code}-rest-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}"
    )

    db_manager = DatabaseManager(settings.database_url)
    lock_mgr = PostgresExecutionLockManager(settings.database_url)
    try:
        locks = (
            ()
            if dry_run
            else await resolve_catalogue_lock_keys(db_manager.session_factory, config.source_code)
        )
        async with lock_mgr.acquire(locks):
            repo = SqlAlchemyLocalizationSyncRepository(db_manager.session_factory)
            woo_client = HttpxWooCommerceClient(config)
            service = LocalizationSyncService(repo)
            report = await service.sync_from_woocommerce_rest(
                woo_client=woo_client,
                source_code=config.source_code,
                snapshot_id=effective_snapshot_id,
                snapshot_mode=snapshot_mode,
                allowed_hosts=allowed_hosts,
                primary_language=config.language_code,
                base_url=config.base_url,
                batch_size=batch_size,
                sample_limit=sample_limit,
                display_as_translated_languages=fallback_languages,
                dry_run=dry_run,
            )
        prefix = (
            "REST Localization DRY-RUN"
            if report.dry_run
            else (
                f"REST Localization sync #{report.sync_summary.run_id}"
                if report.sync_summary is not None
                else "REST Localization sync"
            )
        )
        summary_part = ""
        if report.sync_summary is not None:
            s = report.sync_summary
            summary_part = (
                f", aliases(created={s.records_created}, updated={s.records_updated}, "
                f"unchanged={s.records_unchanged}, deactivated={s.records_deactivated}, "
                f"skipped={s.records_skipped})"
            )
        print(
            f"{prefix} ({report.source_code}, primary_lang={report.primary_language}, "
            f"mode={report.snapshot_mode}, snapshot={report.snapshot_id}, "
            f"status={report.status}, complete={report.acquisition_complete}): "
            f"primary_inspected={report.primary_products_inspected}, "
            f"discovered={report.translation_relationships_discovered}, "
            f"requested={report.requested_translation_ids}, "
            f"returned={report.returned_translation_ids}, "
            f"batches={report.api_batches_executed} (failed={report.failed_batches}), "
            f"unresolved={len(report.missing_or_unresolved_ids)}, "
            f"unpublished={report.unpublished_translations}, "
            f"validated={report.validated_translations}, "
            f"conflicts={len(report.conflicting_relationships)}"
            f"{summary_part}, "
            f"acq_duration={report.acquisition_duration_seconds}s, "
            f"persist_duration={report.persistence_duration_seconds}s"
        )
        if report.conflicting_relationships:
            for item in report.conflicting_relationships[:10]:
                print(f"  conflict: {item}", file=sys.stderr)
        if report.error_summary:
            print(f"  error: {report.error_summary}", file=sys.stderr)
        return 0 if report.status == "succeeded" else 1
    except (
        GscValidationError,
        GscConflictError,
        GscNotFoundError,
        WooCommerceTransportError,
        SyncLockConflictError,
    ) as exc:
        print(f"REST localization sync failed: {exc}", file=sys.stderr)
        return 1
    finally:
        await db_manager.dispose()


def _build_zoca_ads_config(settings: Settings) -> AdsAccountConfig:
    login_cid = (
        normalize_customer_id(settings.google_ads_zoca_login_customer_id)
        if settings.google_ads_zoca_login_customer_id
        and settings.google_ads_zoca_login_customer_id.strip()
        else None
    )
    merchant = settings.google_ads_zoca_merchant_id.strip()
    return AdsAccountConfig(
        account_code=settings.google_ads_zoca_account_code.strip(),
        customer_id=normalize_customer_id(settings.google_ads_zoca_customer_id),
        display_name=settings.google_ads_zoca_display_name.strip(),
        currency_code=settings.google_ads_zoca_currency_code.strip().upper(),
        time_zone=settings.google_ads_zoca_time_zone.strip(),
        eligible_source_codes=("zoca_woocommerce",),
        merchant_ids=(merchant,) if merchant else (),
        item_id_strategy="sku",
        source_kind="google_ads_api",
        lifecycle_status="active",
        is_preferred=True,
        config_version=1,
        login_customer_id=login_cid,
    )


async def _run_configure_ads_account(
    *,
    account_code: str,
    customer_id: str,
    display_name: str,
    source_code: str,
    merchant_ids: list[str],
    currency_code: str,
    time_zone: str,
    lifecycle_status: AdsLifecycleStatus,
    is_preferred: bool,
) -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    db_manager = DatabaseManager(settings.database_url)
    try:
        repo = SqlAlchemyAdsIngestionRepository(db_manager.session_factory)
        saved = await repo.upsert_account(
            AdsAccountConfig(
                account_code=account_code.strip(),
                customer_id=normalize_customer_id(customer_id),
                display_name=display_name.strip(),
                currency_code=currency_code.strip().upper(),
                time_zone=time_zone.strip(),
                eligible_source_codes=(source_code.strip(),),
                merchant_ids=tuple(m.strip() for m in merchant_ids if m.strip()),
                item_id_strategy="sku",
                source_kind="google_ads_api",
                lifecycle_status=lifecycle_status,
                is_preferred=is_preferred,
                config_version=1,
            )
        )
        print(
            f"Configured Google Ads account '{saved.account_code}' "
            f"(customer_id={saved.customer_id}, currency={saved.currency_code}, "
            f"merchants={list(saved.merchant_ids)}, sources={list(saved.eligible_source_codes)})"
        )
        return 0
    except AdsValidationError as exc:
        print(f"Google Ads account configuration rejected: {exc}", file=sys.stderr)
        return 1
    finally:
        await db_manager.dispose()


async def _run_ads_live_import(
    *,
    source: str | None,
    account_code: str | None,
    report_type: AdsReportType,
    date_start: date,
    date_end: date,
    dry_run: bool = False,
    skip_customer_check: bool = False,
) -> int:
    from product_intelligence.infrastructure.ads.client import (
        HttpxGoogleAdsClient,
        ServiceAccountAdsTokenProvider,
    )

    settings = get_settings()
    configure_logging(settings.log_level)
    cred_path, cred_json = settings.resolve_google_ads_credentials()
    db_manager = DatabaseManager(settings.database_url)
    try:
        repo = SqlAlchemyAdsIngestionRepository(db_manager.session_factory)
        if account_code:
            config = await repo.get_account(account_code.strip())
            if config is None:
                raise AdsNotFoundError(
                    f"Google Ads account '{account_code}' is not registered in database."
                )
        elif source == "zoca":
            config = _build_zoca_ads_config(settings)
        else:
            raise AdsValidationError("Provide either --source zoca or --account-code.")

        lock_mgr = PostgresExecutionLockManager(settings.database_url)
        locks = (
            ()
            if dry_run
            else await resolve_ads_lock_keys(db_manager.session_factory, config.account_code)
        )
        async with lock_mgr.acquire(locks):
            token_provider = ServiceAccountAdsTokenProvider(
                credentials_path=cred_path,
                credentials_json=cred_json,
            )
            client = HttpxGoogleAdsClient(
                token_provider=token_provider,
                timeout_seconds=settings.google_ads_timeout_seconds,
                max_retries=settings.google_ads_max_retries,
            )
            sync_service = AdsSyncService(client=client, ingestion_repository=repo)
            result = await sync_service.sync_reports(
                config,
                date_start=date_start,
                date_end=date_end,
                report_type=report_type,
                dry_run=dry_run,
                skip_customer_check=skip_customer_check,
            )
        prefix = "Google Ads DRY-RUN" if result.dry_run else "Google Ads sync"
        print(
            f"{prefix} ({result.account_code} / customer {result.customer_id}, "
            f"{result.date_start}..{result.date_end}, report={result.report_type}):"
        )
        if result.campaign_summary is not None:
            cs = result.campaign_summary
            print(
                f"  campaign run={cs.run_id}: total={cs.records_total}, "
                f"created={cs.records_created}, updated={cs.records_updated}, "
                f"unchanged={cs.records_unchanged}, removed={cs.records_removed}"
            )
        if result.product_summary is not None:
            ps = result.product_summary
            print(
                f"  product  run={ps.run_id}: total={ps.records_total}, "
                f"created={ps.records_created}, updated={ps.records_updated}, "
                f"unchanged={ps.records_unchanged}, removed={ps.records_removed}"
            )
        if result.identity_coverage:
            cov = result.identity_coverage
            print(
                f"  identity coverage: distinct_ids={cov.get('distinct_product_item_ids')}, "
                f"matched={cov.get('exact_matched_ids')}, ambiguous={cov.get('ambiguous_ids')}, "
                f"unmatched={cov.get('unmatched_ids')}, "
                f"blank_rows={cov.get('blank_identifier_rows')}, "
                f"matched_cost_share={cov.get('matched_cost_share')}"
            )
        for warning in result.warnings:
            print(f"  warning: {warning}")
        return 0
    except (
        AdsConfigurationError,
        AdsTransportError,
        AdsValidationError,
        AdsNotFoundError,
        SyncLockConflictError,
    ) as exc:
        print(f"Google Ads sync failed: {exc}", file=sys.stderr)
        return 1
    finally:
        await db_manager.dispose()


async def _run_configure_source_hosts(
    *,
    source_code: str,
    canonical_hosts: list[str],
    local_hosts: list[str],
    media_delivery_host: str | None = None,
    clear_media_delivery_host: bool = False,
    use_configured_defaults: bool = False,
) -> int:
    from product_intelligence.domain.products import normalize_media_host

    settings = get_settings()
    configure_logging(settings.log_level)
    resolved_canon = list(dict.fromkeys(h.strip().lower() for h in canonical_hosts if h.strip()))
    resolved_local = list(dict.fromkeys(h.strip().lower() for h in local_hosts if h.strip()))
    try:
        resolved_media_host = (
            normalize_media_host(media_delivery_host) if media_delivery_host is not None else None
        )
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if use_configured_defaults:
        default_canon, default_local = settings.resolve_woo_hosts(source_code)
        for host in default_canon:
            if host not in resolved_canon:
                resolved_canon.append(host)
        for host in default_local:
            if host not in resolved_local:
                resolved_local.append(host)
        if resolved_media_host is None and not clear_media_delivery_host:
            resolved_media_host = settings.resolve_woo_media_delivery_host(source_code)

    db_manager = DatabaseManager(settings.database_url)
    try:
        async with db_manager.session_factory() as session, session.begin():
            row = await session.scalar(
                select(SourceSystemModel).where(SourceSystemModel.code == source_code)
            )
            if row is None:
                print(f"Source system '{source_code}' does not exist.", file=sys.stderr)
                return 1
            if resolved_canon:
                row.canonical_hosts = list(
                    dict.fromkeys([*(str(h).lower() for h in row.canonical_hosts), *resolved_canon])
                )
            if resolved_local:
                row.local_hosts = list(
                    dict.fromkeys([*(str(h).lower() for h in row.local_hosts), *resolved_local])
                )
            if clear_media_delivery_host:
                row.media_delivery_host = None
            elif resolved_media_host is not None:
                row.media_delivery_host = resolved_media_host
            print(
                f"Configured hosts for '{source_code}': "
                f"canonical_hosts={row.canonical_hosts}, "
                f"local_hosts={row.local_hosts}, "
                f"media_delivery_host={row.media_delivery_host}"
            )
        return 0
    finally:
        await db_manager.dispose()


async def _run_sanitize_woocommerce_payloads(
    *,
    source_code: str,
    execute: bool,
    batch_size: int,
) -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    db_manager = DatabaseManager(settings.database_url)
    lock_mgr = PostgresExecutionLockManager(settings.database_url)
    try:
        locks = (
            ()
            if not execute
            else await resolve_catalogue_lock_keys(db_manager.session_factory, source_code)
        )
        async with lock_mgr.acquire(locks):
            repo = SqlAlchemyProductIngestionRepository(db_manager.session_factory)
            report = await repo.sanitize_woocommerce_raw_payloads(
                source_code=source_code,
                dry_run=not execute,
                batch_size=batch_size,
            )
        print(
            json.dumps(
                {
                    "source_code": report.source_code,
                    "dry_run": report.dry_run,
                    "scanned_products": report.scanned_products,
                    "eligible_products": report.eligible_products,
                    "updated_products": report.updated_products,
                    "unchanged_products": report.unchanged_products,
                    "bytes_before": report.bytes_before,
                    "bytes_after": report.bytes_after,
                    "bytes_saved": report.bytes_saved,
                    "removed_top_level_key_count": len(report.removed_top_level_key_counts),
                    "removed_meta_key_count": len(report.removed_meta_key_counts),
                    "top_removed_meta_keys": list(report.removed_meta_key_counts.items())[:15],
                },
                indent=2,
            )
        )
        return 0
    except SyncLockConflictError as exc:
        print(f"WooCommerce payload sanitation blocked: {exc}", file=sys.stderr)
        return 1
    finally:
        await db_manager.dispose()


async def _run_backfill_product_images(
    *,
    source_code: str | None,
    dry_run: bool,
    batch_size: int,
) -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    db_manager = DatabaseManager(settings.database_url)
    lock_mgr = PostgresExecutionLockManager(settings.database_url)
    try:
        target_source = (
            None if (source_code is None or source_code.lower() == "all") else source_code
        )
        locks = (
            ()
            if dry_run
            else await resolve_catalogue_lock_keys(
                db_manager.session_factory, target_source or "all"
            )
        )
        async with lock_mgr.acquire(locks):
            repo = SqlAlchemyProductIngestionRepository(db_manager.session_factory)
            report = await repo.backfill_product_images(
                source_code=target_source,
                dry_run=dry_run,
                batch_size=batch_size,
            )
        print(
            json.dumps(
                {
                    "dry_run": report.dry_run,
                    "source_codes": list(report.source_codes),
                    "eligible": report.eligible_count,
                    "populated": report.populated_count,
                    "unchanged": report.unchanged_count,
                    "cleared": report.cleared_count,
                    "missing": report.missing_count,
                    "invalid": report.invalid_count,
                    "failed": report.failed_count,
                    "hashes_updated": report.hashes_updated_count,
                },
                indent=2,
            )
        )
        return 0 if report.failed_count == 0 else 1
    except (LookupError, ValueError, SyncLockConflictError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    finally:
        await db_manager.dispose()


def main(argv: list[str] | None = None) -> int:
    """Entrypoint for local administrative CLI tasks."""
    parser = argparse.ArgumentParser(prog="product-intelligence-cli")
    subparsers = parser.add_subparsers(dest="command", required=True)

    import_parser = subparsers.add_parser(
        "import-fixture",
        help="Import a synthetic product JSON fixture into PostgreSQL.",
    )
    import_parser.add_argument(
        "fixture",
        nargs="?",
        type=Path,
        default=DEFAULT_FIXTURE,
        help="Path to the JSON fixture file.",
    )

    reconcile_parser = subparsers.add_parser(
        "reconcile-candidates",
        help="Run deterministic cross-source candidate match generation.",
    )
    reconcile_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Analyze candidate generation and obsolete pruning counts without writing.",
    )

    accept_parser = subparsers.add_parser(
        "accept-candidate",
        help="Accept a pending match candidate and merge canonical links.",
    )
    accept_parser.add_argument("candidate_id", type=int)
    accept_parser.add_argument("--reason", type=str, default=None)

    reject_parser = subparsers.add_parser(
        "reject-candidate",
        help="Reject a match candidate.",
    )
    reject_parser.add_argument("candidate_id", type=int)
    reject_parser.add_argument("--reason", type=str, default=None)

    split_parser = subparsers.add_parser(
        "split-product",
        help="Detach a source product onto a fresh canonical product.",
    )
    split_parser.add_argument("source_product_id", type=int)
    split_parser.add_argument("--reason", type=str, default=None)

    subparsers.add_parser(
        "evaluate-reconciliation",
        help="Evaluate proposed candidates and confirmed links against ground truth.",
    )

    seed_analytics_parser = subparsers.add_parser(
        "seed-analytics-properties",
        help="Seed GA4 analytics property configurations from JSON.",
    )
    seed_analytics_parser.add_argument(
        "properties",
        nargs="?",
        type=Path,
        default=DEFAULT_GA4_PROPERTIES,
        help="Path to the GA4 properties JSON file.",
    )

    import_ga4_parser = subparsers.add_parser(
        "import-ga4-report",
        help="Import a normalized synthetic GA4 daily item report JSON into PostgreSQL.",
    )
    import_ga4_parser.add_argument(
        "report",
        nargs="?",
        type=Path,
        default=DEFAULT_GA4_EU_FIXTURE,
        help="Path to the GA4 daily item report JSON fixture.",
    )

    eval_ga4_parser = subparsers.add_parser(
        "evaluate-analytics-attribution",
        help="Evaluate GA4 item attribution precision, recall, F1, and coverage.",
    )
    eval_ga4_parser.add_argument(
        "ground_truth",
        nargs="?",
        type=Path,
        default=DEFAULT_GA4_GROUND_TRUTH,
        help="Path to the GA4 attribution ground truth JSON.",
    )

    woo_parser = subparsers.add_parser(
        "import-woocommerce",
        help="Import Spanish-language simple products from a configured WooCommerce store.",
    )
    woo_parser.add_argument(
        "--source",
        required=True,
        choices=["zoca", "digalco"],
        help="Configured WooCommerce source store.",
    )
    woo_parser.add_argument(
        "--mode",
        default="sample",
        choices=["sample", "complete", "modified_since"],
        help="Import mode: bounded sample, complete scan, or bounded modified_since scan.",
    )
    woo_parser.add_argument(
        "--modified-after",
        type=datetime.fromisoformat,
        default=None,
        help="UTC ISO-8601 lower bound for modified_since mode (e.g. 2026-12-01T00:00:00+00:00).",
    )
    woo_parser.add_argument(
        "--modified-before",
        type=datetime.fromisoformat,
        default=None,
        help="UTC ISO-8601 upper bound for modified_since mode (e.g. 2026-12-03T00:00:00+00:00).",
    )
    woo_parser.add_argument(
        "--sample-limit",
        type=int,
        default=25,
        help="Maximum simple products to import in sample mode.",
    )
    woo_parser.add_argument(
        "--per-page",
        type=int,
        default=None,
        help="REST API page size (1..100).",
    )
    woo_parser.add_argument(
        "--insecure",
        action="store_true",
        help="Disable TLS certificate verification (for local self-signed DDEV only).",
    )
    woo_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Compute created/changed/unchanged/deactivated diff without writing to DB.",
    )

    ga4_live_parser = subparsers.add_parser(
        "import-ga4-live",
        help="Fetch and import live GA4 item analytics via Google Analytics Data API v1beta.",
    )
    ga4_live_parser.add_argument(
        "--source",
        required=True,
        choices=["zoca", "digalco"],
        help="Configured GA4 store property.",
    )
    ga4_live_parser.add_argument(
        "--date-start",
        required=True,
        type=date.fromisoformat,
        help="Start date (YYYY-MM-DD).",
    )
    ga4_live_parser.add_argument(
        "--date-end",
        required=True,
        type=date.fromisoformat,
        help="End date (YYYY-MM-DD).",
    )
    ga4_live_parser.add_argument(
        "--skip-compatibility-check",
        action="store_true",
        help="Skip GA4 checkCompatibility preflight request.",
    )

    cfg_ga4_parser = subparsers.add_parser(
        "configure-ga4-property",
        help="Register or update a live GA4 property's metadata, lifecycle, and default status.",
    )
    cfg_ga4_parser.add_argument("--property-code", required=True)
    cfg_ga4_parser.add_argument("--ga4-property-id", required=True)
    cfg_ga4_parser.add_argument("--display-name", required=True)
    cfg_ga4_parser.add_argument("--source-code", required=True)
    cfg_ga4_parser.add_argument("--time-zone", default="Europe/Madrid")
    cfg_ga4_parser.add_argument("--currency-code", default="EUR")
    cfg_ga4_parser.add_argument(
        "--lifecycle-status",
        choices=["active", "legacy"],
        default="active",
    )
    cfg_ga4_parser.add_argument("--preferred", action="store_true")

    gsc_auth_parser = subparsers.add_parser(
        "gsc-auth",
        help="Run interactive desktop OAuth2 authorization for Google Search Console (read-only).",
    )
    gsc_auth_parser.add_argument(
        "--port",
        type=int,
        default=0,
        help="Localhost callback port (0 selects an available ephemeral port).",
    )
    gsc_auth_parser.add_argument(
        "--open-browser",
        action="store_true",
        help="Attempt to open the browser automatically in addition to printing the URL.",
    )

    subparsers.add_parser(
        "gsc-sites",
        help="List accessible Google Search Console properties via GET /webmasters/v3/sites.",
    )

    gsc_live_parser = subparsers.add_parser(
        "import-gsc-live",
        help="Fetch and import live GSC daily page analytics (type=web, dataState=final).",
    )
    gsc_live_parser.add_argument(
        "--source",
        required=True,
        choices=["zoca"],
        help="Configured GSC store property.",
    )
    gsc_live_parser.add_argument(
        "--date-start",
        required=True,
        type=date.fromisoformat,
        help="Start date (YYYY-MM-DD).",
    )
    gsc_live_parser.add_argument(
        "--date-end",
        required=True,
        type=date.fromisoformat,
        help="End date (YYYY-MM-DD).",
    )

    gsc_alias_parser = subparsers.add_parser(
        "import-gsc-wpml-aliases",
        help="Import verified WPML translation URL aliases from a read-only TSV export.",
    )
    gsc_alias_parser.add_argument(
        "--source-code",
        required=True,
        help="Target SourceSystem code (e.g. zoca_woocommerce).",
    )
    gsc_alias_parser.add_argument(
        "--tsv-path",
        required=True,
        type=Path,
        help="Path to the read-only WPML translation TSV export.",
    )
    gsc_alias_parser.add_argument(
        "--base-url",
        required=True,
        help="Canonical storefront base URL for reference_url (e.g. https://store.example).",
    )

    loc_parser = subparsers.add_parser(
        "sync-localization-snapshot",
        help="Run safe, transactional WPML localization snapshot synchronization.",
    )
    loc_parser.add_argument("--source-code", required=True)
    loc_parser.add_argument("--snapshot-id", required=True)
    loc_parser.add_argument(
        "--mode",
        default="partial",
        choices=["complete", "partial"],
    )
    loc_parser.add_argument("--translations-tsv", required=True, type=Path)
    loc_parser.add_argument("--primary-tsv", default=None, type=Path)
    loc_parser.add_argument(
        "--base-url",
        required=True,
        help="Canonical storefront base URL (e.g. https://store.example).",
    )
    loc_parser.add_argument(
        "--allowed-host",
        action="append",
        required=True,
        help="Permitted hostname for this store (repeat per canonical/mirror host).",
    )
    loc_parser.add_argument("--fallback-lang", action="append", default=[])
    loc_parser.add_argument("--dry-run", action="store_true")

    loc_rest_parser = subparsers.add_parser(
        "sync-localization-rest",
        help="Acquire and sync WPML localized product URLs via batched WooCommerce REST API.",
    )
    loc_rest_parser.add_argument(
        "--source",
        required=True,
        choices=["zoca", "digalco"],
        help="Configured WooCommerce source store.",
    )
    loc_rest_parser.add_argument(
        "--mode",
        default="partial",
        choices=["complete", "partial"],
        help="Snapshot mode: partial (no stale-alias deactivation) or complete.",
    )
    loc_rest_parser.add_argument(
        "--snapshot-id",
        default=None,
        help="Explicit snapshot identifier (defaults to UTC timestamped REST snapshot ID).",
    )
    loc_rest_parser.add_argument(
        "--batch-size",
        type=int,
        default=100,
        help="WooCommerce REST include batch size (1..100, default: 100).",
    )
    loc_rest_parser.add_argument(
        "--sample-limit",
        type=int,
        default=None,
        help="Optional maximum number of primary products to inspect in partial mode.",
    )
    loc_rest_parser.add_argument(
        "--fallback-lang",
        action="append",
        default=[],
        help="Explicitly configured display-as-translated fallback language (repeatable).",
    )
    loc_rest_parser.add_argument(
        "--insecure",
        action="store_true",
        help="Disable TLS certificate verification (for local self-signed DDEV only).",
    )
    loc_rest_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Acquire and validate without writing aliases or runs to PostgreSQL.",
    )

    cfg_ads_parser = subparsers.add_parser(
        "configure-ads-account",
        help="Register or update a Google Ads customer account configuration.",
    )
    cfg_ads_parser.add_argument("--account-code", required=True)
    cfg_ads_parser.add_argument("--customer-id", required=True)
    cfg_ads_parser.add_argument("--display-name", required=True)
    cfg_ads_parser.add_argument("--source-code", required=True)
    cfg_ads_parser.add_argument("--merchant-id", action="append", default=[])
    cfg_ads_parser.add_argument("--currency-code", default="EUR")
    cfg_ads_parser.add_argument("--time-zone", default="Europe/Madrid")
    cfg_ads_parser.add_argument(
        "--lifecycle-status",
        choices=["active", "legacy"],
        default="active",
    )
    cfg_ads_parser.add_argument("--preferred", action="store_true")

    ads_live_parser = subparsers.add_parser(
        "import-ads-live",
        help="Fetch and transactionally import Google Ads API v26 campaign and product facts.",
    )
    ads_live_parser.add_argument(
        "--source",
        choices=["zoca"],
        default=None,
        help="Configured Google Ads store shortcut.",
    )
    ads_live_parser.add_argument(
        "--account-code",
        default=None,
        help="Registered Google Ads account code (e.g. zoca-ads).",
    )
    ads_live_parser.add_argument(
        "--report",
        choices=["all", "campaign", "product"],
        default="all",
        help="Which Google Ads report(s) to fetch and import.",
    )
    ads_live_parser.add_argument(
        "--date-start",
        required=True,
        type=date.fromisoformat,
        help="Start date (YYYY-MM-DD).",
    )
    ads_live_parser.add_argument(
        "--date-end",
        required=True,
        type=date.fromisoformat,
        help="End date (YYYY-MM-DD).",
    )
    ads_live_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch, reconcile, and preview diff counts without persisting changes.",
    )
    ads_live_parser.add_argument(
        "--skip-customer-check",
        action="store_true",
        help="Skip live customer metadata check before report fetch.",
    )

    seed_demo_parser = subparsers.add_parser(
        "seed-demo",
        help="Idempotently seed the offline synthetic multi-store demonstration dataset.",
    )
    seed_demo_parser.add_argument(
        "--allow-non-dev",
        action="store_true",
        help="Explicitly allow demo seeding when APP_ENV is not development/test.",
    )

    cfg_hosts_parser = subparsers.add_parser(
        "configure-source-hosts",
        help="Update canonical/local/media host configuration on an existing source_systems row.",
    )
    cfg_hosts_parser.add_argument("--source-code", required=True)
    cfg_hosts_parser.add_argument("--canonical-host", action="append", default=[])
    cfg_hosts_parser.add_argument("--local-host", action="append", default=[])
    cfg_hosts_parser.add_argument(
        "--media-delivery-host",
        default=None,
        help="Explicit bare host[:port] used to rewrite local_hosts media URLs.",
    )
    cfg_hosts_parser.add_argument(
        "--clear-media-delivery-host",
        action="store_true",
        help="Clear media_delivery_host so local media URLs are preserved without rewriting.",
    )
    cfg_hosts_parser.add_argument(
        "--use-configured-defaults",
        action="store_true",
        help="Merge hosts configured in Settings for supported store codes.",
    )

    backfill_images_parser = subparsers.add_parser(
        "backfill-product-images",
        help="Idempotently backfill normalized primary image columns from stored raw_payloads.",
    )
    sanitize_payloads_parser = subparsers.add_parser(
        "sanitize-woocommerce-payloads",
        help=(
            "Sanitize stored WooCommerce source_products.raw_payload JSON using the explicit "
            "allowlist (dry-run by default; pass --execute to persist)."
        ),
    )
    sanitize_payloads_parser.add_argument(
        "--source-code",
        required=True,
        help="Explicit target WooCommerce source_systems.code.",
    )
    sanitize_payloads_parser.add_argument(
        "--execute",
        action="store_true",
        help="Persist sanitized raw_payload JSON (default is read-only dry-run).",
    )
    sanitize_payloads_parser.add_argument(
        "--batch-size",
        type=int,
        default=200,
        help="Bounded batch size per transaction (1..1000, default: 200).",
    )
    sync_meta_parser = subparsers.add_parser(
        "sync-woocommerce-metadata",
        help=(
            "Acquire authoritative WooCommerce category hierarchy and verified catalogue price "
            "tax basis without running a product import (dry-run by default; pass --execute)."
        ),
    )
    sync_meta_parser.add_argument(
        "--source",
        required=True,
        choices=["zoca", "digalco"],
        help="Target WooCommerce store key.",
    )
    sync_meta_parser.add_argument(
        "--execute",
        action="store_true",
        help="Persist acquired category hierarchy and tax basis (default is read-only dry-run).",
    )
    sync_meta_parser.add_argument(
        "--per-page",
        type=int,
        default=100,
        help="WooCommerce category page size (1..100, default: 100).",
    )
    sync_meta_parser.add_argument(
        "--max-pages",
        type=int,
        default=None,
        help="Optional bounded page cap for partial acquisition testing.",
    )
    sync_meta_parser.add_argument(
        "--skip-categories",
        action="store_true",
        help="Skip category hierarchy acquisition.",
    )
    sync_meta_parser.add_argument(
        "--skip-tax-basis",
        action="store_true",
        help="Skip catalogue price tax-basis verification.",
    )
    sync_meta_parser.add_argument(
        "--insecure",
        action="store_true",
        help="Disable TLS verification (local DDEV / self-signed only).",
    )
    backfill_images_parser.add_argument(
        "--source-code",
        default="all",
        help="Target source_systems.code or 'all' (default: all).",
    )
    backfill_images_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Read-only preview without writing to PostgreSQL.",
    )
    backfill_images_parser.add_argument(
        "--batch-size",
        type=int,
        default=500,
        help="Bounded transaction batch size (default: 500).",
    )

    sync_bootstrap_parser = subparsers.add_parser(
        "sync-bootstrap",
        help=(
            "Idempotently bootstrap sync_dataset_states from existing native import history "
            "(schedules remain disabled by default; never fabricates WooCommerce watermarks)."
        ),
    )
    sync_bootstrap_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Read-only preview without writing to PostgreSQL.",
    )

    sync_status_parser = subparsers.add_parser(
        "sync-status",
        help="Display durable sync_dataset_states, watermarks, derived coverage, and recent jobs.",
    )
    sync_status_parser.add_argument("--source-code", default=None)
    sync_status_parser.add_argument(
        "--dataset-kind",
        choices=sorted(VALID_SYNC_DATASET_KINDS),
        default=None,
    )
    sync_status_parser.add_argument("--limit", type=int, default=15)

    sync_plan_parser = subparsers.add_parser(
        "sync-plan",
        help="Compute read-only next windows, catch-up, and internal gap recovery plan.",
    )
    sync_plan_parser.add_argument("--source-code", default=None)
    sync_plan_parser.add_argument(
        "--dataset-kind",
        choices=sorted(VALID_SYNC_DATASET_KINDS),
        default=None,
    )

    sync_enqueue_parser = subparsers.add_parser(
        "sync-enqueue",
        help="Enqueue a synchronization job with deduplication and superseding (no worker run).",
    )
    sync_enqueue_parser.add_argument(
        "--dataset-kind",
        required=True,
        choices=sorted(VALID_SYNC_DATASET_KINDS),
    )
    sync_enqueue_parser.add_argument("--target-code", required=True)
    sync_enqueue_parser.add_argument("--source-code", required=True)
    sync_enqueue_parser.add_argument(
        "--mode",
        required=True,
        choices=sorted(VALID_SYNC_JOB_MODES),
    )
    sync_enqueue_parser.add_argument("--date-start", default=None)
    sync_enqueue_parser.add_argument("--date-end", default=None)
    sync_enqueue_parser.add_argument(
        "--report-type",
        choices=["all", "campaign", "product"],
        default=None,
        help="Google Ads report scope (defaults to 'all' for ads jobs).",
    )
    sync_enqueue_parser.add_argument("--priority", type=int, default=0)

    sync_worker_parser = subparsers.add_parser(
        "sync-worker",
        help="Run the dedicated single-worker PostgreSQL synchronization executor & scheduler.",
    )
    sync_worker_parser.add_argument(
        "--once",
        action="store_true",
        help="Run recovery, optional scheduler tick, and process at most one ready job.",
    )
    sync_worker_parser.add_argument(
        "--drain",
        action="store_true",
        help="Drain currently ready jobs sequentially (up to --max-jobs) and exit cleanly.",
    )
    sync_worker_parser.add_argument("--max-jobs", type=int, default=50)
    sync_worker_parser.add_argument(
        "--no-scheduler",
        action="store_true",
        help="Disable automatic scheduler ticks inside this worker invocation.",
    )
    sync_worker_parser.add_argument("--lease-seconds", type=int, default=180)
    sync_worker_parser.add_argument("--heartbeat-seconds", type=int, default=30)
    sync_worker_parser.add_argument("--recovery-sweep-seconds", type=int, default=60)
    sync_worker_parser.add_argument("--poll-interval-seconds", type=float, default=5.0)
    sync_worker_parser.add_argument("--scheduler-interval-seconds", type=float, default=30.0)
    sync_worker_parser.add_argument("--worker-id", default=None)

    sync_enable_parser = subparsers.add_parser(
        "sync-enable",
        help="Enable automatic scheduled synchronization for one registered dataset target.",
    )
    sync_enable_parser.add_argument(
        "--dataset-kind",
        required=True,
        choices=sorted(VALID_SYNC_DATASET_KINDS),
    )
    sync_enable_parser.add_argument("--target-code", required=True)

    sync_disable_parser = subparsers.add_parser(
        "sync-disable",
        help="Disable automatic scheduled synchronization for one dataset target or --all.",
    )
    sync_disable_parser.add_argument(
        "--dataset-kind",
        choices=sorted(VALID_SYNC_DATASET_KINDS),
        default=None,
    )
    sync_disable_parser.add_argument("--target-code", default=None)
    sync_disable_parser.add_argument("--all", action="store_true")

    revoke_sessions_parser = subparsers.add_parser(
        "revoke-user-sessions",
        help="Immediately revoke all active browser sessions for a canonical principal_id.",
    )
    revoke_sessions_parser.add_argument("--principal-id", required=True)
    revoke_sessions_parser.add_argument("--reason", default="admin_revoke")

    subparsers.add_parser(
        "purge-auth-sessions",
        help="Purge all stored browser sessions and OIDC login flows (e.g., after DB restore).",
    )

    sync_config_parser = subparsers.add_parser(
        "sync-configure",
        help="Validate and update durable synchronization schedule policy for a dataset target.",
    )
    sync_config_parser.add_argument(
        "--dataset-kind",
        required=True,
        choices=sorted(VALID_SYNC_DATASET_KINDS),
    )
    sync_config_parser.add_argument("--target-code", required=True)
    sync_config_parser.add_argument("--interval-minutes", type=int, default=None)
    sync_config_parser.add_argument("--daily-hour", type=int, default=None)
    sync_config_parser.add_argument("--daily-minute", type=int, default=None)
    sync_config_parser.add_argument("--overlap-minutes", type=int, default=None)
    sync_config_parser.add_argument("--rolling-window-days", type=int, default=None)
    sync_config_parser.add_argument("--availability-lag-days", type=int, default=None)
    sync_config_parser.add_argument("--max-window-days", type=int, default=None)
    sync_config_parser.add_argument("--max-catchup-days", type=int, default=None)
    sync_config_parser.add_argument("--max-attempts", type=int, default=None)
    sync_config_parser.add_argument(
        "--managed-history-start",
        type=date.fromisoformat,
        default=None,
    )

    eval_ai_parser = subparsers.add_parser(
        "evaluate-ai-analyst",
        help="Run AI analyst offline benchmark harness (scripted_fake, local, or remote).",
    )
    eval_ai_parser.add_argument(
        "--mode",
        choices=["scripted_fake", "local_llama_cpp", "remote_api"],
        default="scripted_fake",
    )
    eval_ai_parser.add_argument("--dataset", type=Path, default=None)
    eval_ai_parser.add_argument("--case", action="append", default=[])
    eval_ai_parser.add_argument("--repeats", type=int, default=1)
    eval_ai_parser.add_argument("--max-cost-usd", type=Decimal, default=None)
    eval_ai_parser.add_argument("--allow-remote", action="store_true")
    eval_ai_parser.add_argument("--pricing-override-json", type=Path, default=None)
    eval_ai_parser.add_argument("--output-json", type=Path, default=None)

    subparsers.add_parser(
        "serve-mcp",
        help="Run the read-only local stdio MCP server exposing PIP analytical tools.",
    )

    args = parser.parse_args(argv)
    if args.command == "import-fixture":
        return asyncio.run(_run_import(args.fixture))
    if args.command == "reconcile-candidates":
        return asyncio.run(_run_reconcile("generate", dry_run=args.dry_run))
    if args.command == "accept-candidate":
        return asyncio.run(
            _run_reconcile("accept", target_id=args.candidate_id, reason=args.reason)
        )
    if args.command == "reject-candidate":
        return asyncio.run(
            _run_reconcile("reject", target_id=args.candidate_id, reason=args.reason)
        )
    if args.command == "split-product":
        return asyncio.run(
            _run_reconcile("split", target_id=args.source_product_id, reason=args.reason)
        )
    if args.command == "evaluate-reconciliation":
        return asyncio.run(_run_reconcile("evaluate"))
    if args.command == "seed-analytics-properties":
        return asyncio.run(_run_analytics_seed(args.properties))
    if args.command == "import-ga4-report":
        return asyncio.run(_run_analytics_import(args.report))
    if args.command == "evaluate-analytics-attribution":
        return asyncio.run(_run_analytics_evaluate(args.ground_truth))
    if args.command == "import-woocommerce":
        return asyncio.run(
            _run_woocommerce_import(
                source=args.source,
                mode=args.mode,
                sample_limit=args.sample_limit,
                per_page=args.per_page,
                verify_ssl=False if args.insecure else None,
                dry_run=args.dry_run,
                modified_after=args.modified_after,
                modified_before=args.modified_before,
            )
        )
    if args.command == "import-ga4-live":
        return asyncio.run(
            _run_ga4_live_import(
                source=args.source,
                date_start=args.date_start,
                date_end=args.date_end,
                skip_compatibility_check=args.skip_compatibility_check,
            )
        )
    if args.command == "configure-ga4-property":
        return asyncio.run(
            _run_configure_ga4_property(
                property_code=args.property_code,
                ga4_property_id=args.ga4_property_id,
                display_name=args.display_name,
                source_code=args.source_code,
                time_zone=args.time_zone,
                currency_code=args.currency_code,
                lifecycle_status=args.lifecycle_status,
                is_preferred=args.preferred,
            )
        )
    if args.command == "gsc-auth":
        return asyncio.run(_run_gsc_auth(port=args.port, open_browser=args.open_browser))
    if args.command == "gsc-sites":
        return asyncio.run(_run_gsc_sites())
    if args.command == "import-gsc-live":
        return asyncio.run(
            _run_gsc_live_import(
                source=args.source,
                date_start=args.date_start,
                date_end=args.date_end,
            )
        )
    if args.command == "import-gsc-wpml-aliases":
        return asyncio.run(
            _run_gsc_wpml_alias_import(
                source_code=args.source_code,
                tsv_path=args.tsv_path,
                base_url=args.base_url,
            )
        )
    if args.command == "sync-localization-snapshot":
        return asyncio.run(
            _run_sync_localization_snapshot(
                source_code=args.source_code,
                snapshot_id=args.snapshot_id,
                snapshot_mode=args.mode,
                translations_tsv=args.translations_tsv,
                primary_tsv=args.primary_tsv,
                base_url=args.base_url,
                allowed_hosts=args.allowed_host,
                fallback_languages=args.fallback_lang,
                dry_run=args.dry_run,
            )
        )
    if args.command == "sync-localization-rest":
        return asyncio.run(
            _run_sync_localization_rest(
                source=args.source,
                snapshot_mode=args.mode,
                snapshot_id=args.snapshot_id,
                batch_size=args.batch_size,
                sample_limit=args.sample_limit,
                fallback_languages=args.fallback_lang,
                verify_ssl=False if args.insecure else None,
                dry_run=args.dry_run,
            )
        )
    if args.command == "configure-ads-account":
        return asyncio.run(
            _run_configure_ads_account(
                account_code=args.account_code,
                customer_id=args.customer_id,
                display_name=args.display_name,
                source_code=args.source_code,
                merchant_ids=args.merchant_id,
                currency_code=args.currency_code,
                time_zone=args.time_zone,
                lifecycle_status=args.lifecycle_status,
                is_preferred=args.preferred,
            )
        )
    if args.command == "import-ads-live":
        return asyncio.run(
            _run_ads_live_import(
                source=args.source,
                account_code=args.account_code,
                report_type=args.report,
                date_start=args.date_start,
                date_end=args.date_end,
                dry_run=args.dry_run,
                skip_customer_check=args.skip_customer_check,
            )
        )
    if args.command == "seed-demo":
        return asyncio.run(_run_seed_demo(allow_non_dev=args.allow_non_dev))
    if args.command == "configure-source-hosts":
        return asyncio.run(
            _run_configure_source_hosts(
                source_code=args.source_code,
                canonical_hosts=args.canonical_host,
                local_hosts=args.local_host,
                media_delivery_host=args.media_delivery_host,
                clear_media_delivery_host=args.clear_media_delivery_host,
                use_configured_defaults=args.use_configured_defaults,
            )
        )
    if args.command == "backfill-product-images":
        return asyncio.run(
            _run_backfill_product_images(
                source_code=args.source_code,
                dry_run=args.dry_run,
                batch_size=args.batch_size,
            )
        )
    if args.command == "sanitize-woocommerce-payloads":
        return asyncio.run(
            _run_sanitize_woocommerce_payloads(
                source_code=args.source_code,
                execute=args.execute,
                batch_size=args.batch_size,
            )
        )
    if args.command == "sync-woocommerce-metadata":
        return asyncio.run(
            _run_sync_woocommerce_metadata(
                source=args.source,
                execute=args.execute,
                per_page=args.per_page,
                max_pages=args.max_pages,
                sync_categories=not args.skip_categories,
                sync_tax_basis=not args.skip_tax_basis,
                verify_ssl=False if args.insecure else None,
            )
        )
    if args.command == "sync-bootstrap":
        return asyncio.run(_run_sync_bootstrap(dry_run=args.dry_run))
    if args.command == "sync-status":
        return asyncio.run(
            _run_sync_status(
                source_code=args.source_code,
                dataset_kind=args.dataset_kind,
                limit=args.limit,
            )
        )
    if args.command == "sync-plan":
        return asyncio.run(
            _run_sync_plan(
                source_code=args.source_code,
                dataset_kind=args.dataset_kind,
            )
        )
    if args.command == "sync-enqueue":
        return asyncio.run(
            _run_sync_enqueue(
                dataset_kind=args.dataset_kind,
                target_code=args.target_code,
                source_code=args.source_code,
                mode=args.mode,
                date_start=args.date_start,
                date_end=args.date_end,
                report_type=args.report_type,
                priority=args.priority,
            )
        )
    if args.command == "sync-worker":
        return asyncio.run(
            _run_sync_worker(
                once=args.once,
                drain=args.drain,
                max_jobs=args.max_jobs,
                run_scheduler=not args.no_scheduler,
                lease_seconds=args.lease_seconds,
                heartbeat_seconds=args.heartbeat_seconds,
                recovery_sweep_seconds=args.recovery_sweep_seconds,
                poll_interval_seconds=args.poll_interval_seconds,
                scheduler_interval_seconds=args.scheduler_interval_seconds,
                worker_id=args.worker_id,
            )
        )
    if args.command == "sync-enable":
        return asyncio.run(
            _run_sync_set_enabled(
                dataset_kind=args.dataset_kind,
                target_code=args.target_code,
                enabled=True,
                disable_all=False,
            )
        )
    if args.command == "sync-disable":
        return asyncio.run(
            _run_sync_set_enabled(
                dataset_kind=args.dataset_kind,
                target_code=args.target_code,
                enabled=False,
                disable_all=args.all,
            )
        )
    if args.command == "revoke-user-sessions":
        return asyncio.run(
            _run_revoke_user_sessions(
                principal_id=args.principal_id,
                reason=args.reason,
            )
        )
    if args.command == "purge-auth-sessions":
        return asyncio.run(_run_purge_auth_sessions())
    if args.command == "sync-configure":
        return asyncio.run(
            _run_sync_configure(
                dataset_kind=args.dataset_kind,
                target_code=args.target_code,
                interval_minutes=args.interval_minutes,
                daily_hour=args.daily_hour,
                daily_minute=args.daily_minute,
                overlap_minutes=args.overlap_minutes,
                rolling_window_days=args.rolling_window_days,
                availability_lag_days=args.availability_lag_days,
                max_window_days=args.max_window_days,
                max_catchup_days=args.max_catchup_days,
                max_attempts=args.max_attempts,
                managed_history_start=args.managed_history_start,
            )
        )
    if args.command == "evaluate-ai-analyst":
        return asyncio.run(
            _run_evaluate_ai_analyst(
                mode=args.mode,
                dataset_path=args.dataset,
                case_ids=args.case,
                repeats=args.repeats,
                max_cost_usd=args.max_cost_usd,
                allow_remote=args.allow_remote,
                pricing_override_json=args.pricing_override_json,
                output_json=args.output_json,
            )
        )
    if args.command == "serve-mcp":
        return asyncio.run(_run_serve_mcp())
    return 1


async def _run_sync_woocommerce_metadata(
    *,
    source: str,
    execute: bool,
    per_page: int,
    max_pages: int | None,
    sync_categories: bool,
    sync_tax_basis: bool,
    verify_ssl: bool | None,
) -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    config = _build_woo_config(
        settings,
        source=source,
        per_page=per_page,
        verify_ssl=verify_ssl,
    )
    explicit_basis, explicit_prov = settings.resolve_woo_price_tax_basis(source)
    db_manager = DatabaseManager(settings.database_url)
    lock_mgr = PostgresExecutionLockManager(settings.database_url)
    try:
        locks = (
            ()
            if not execute
            else await resolve_catalogue_lock_keys(db_manager.session_factory, config.source_code)
        )
        async with lock_mgr.acquire(locks):
            repo = SqlAlchemyProductIngestionRepository(db_manager.session_factory)
            client = HttpxWooCommerceClient(config)
            service = WooCommerceMetadataSyncService(repo, client)
            report = await service.sync_metadata(
                config,
                dry_run=not execute,
                sync_categories=sync_categories,
                sync_tax_basis=sync_tax_basis,
                per_page=per_page,
                max_pages=max_pages,
                explicit_price_tax_basis=explicit_basis,
                explicit_price_tax_basis_provenance=explicit_prov,
            )
    except SyncLockConflictError as exc:
        print(f"WooCommerce metadata sync blocked: {exc}", file=sys.stderr)
        return 1
    finally:
        await db_manager.dispose()

    mode_label = "EXECUTE" if execute else "DRY-RUN"
    print(f"WooCommerce metadata sync ({mode_label}) for source={report.source_code}")
    if report.sync_categories:
        print(
            f"  categories (language={report.language_code}): pages={report.pages_fetched} "
            f"(expected_pages={report.expected_total_pages}, "
            f"complete_for_language={report.pagination_complete}) "
            f"fetched={report.categories_fetched} skipped={report.categories_skipped} "
            f"created={report.categories_created} updated={report.categories_updated} "
            f"unchanged={report.categories_unchanged}"
        )
        print(
            f"  hierarchy: roots={report.root_count} resolved={report.resolved_count} "
            f"unresolved_parents={len(report.unresolved_parent_category_ids)} "
            f"missing_referenced={len(report.missing_referenced_category_ids)} "
            f"self_parents={len(report.self_parent_category_ids)} "
            f"cycles={len(report.cycle_category_ids)}"
        )
        if report.unresolved_parent_category_ids:
            print(
                f"  unresolved_parent_category_ids: "
                f"{', '.join(report.unresolved_parent_category_ids[:20])}"
            )
        if report.missing_referenced_category_ids:
            print(
                f"  missing_referenced_category_ids: "
                f"{', '.join(report.missing_referenced_category_ids[:20])}"
            )
    if report.sync_tax_basis:
        print(
            f"  price_tax_basis: {report.price_tax_basis} "
            f"(updated={report.tax_basis_updated}, "
            f"preserved_previous={report.tax_basis_preserved_previous}, "
            f"provenance={report.price_tax_basis_provenance})"
        )
        if report.tax_basis_changed_from is not None:
            print(
                f"  WARNING: source price_tax_basis changed from "
                f"{report.tax_basis_changed_from} to {report.price_tax_basis}; "
                f"refresh product price snapshots before relying on historical snapshot prices."
            )
    return 0


async def _run_sync_bootstrap(*, dry_run: bool) -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    db_manager = DatabaseManager(settings.database_url)
    try:
        repo = SqlAlchemySyncStateRepository(db_manager.session_factory)
        summary = await repo.bootstrap_dataset_states(dry_run=dry_run)
        mode = "DRY-RUN" if dry_run else "EXECUTE"
        print(
            f"Sync bootstrap ({mode}): created={summary.created_count}, "
            f"updated={summary.updated_count}, total_states={len(summary.states)}"
        )
        for st in summary.states:
            ivs = ", ".join(f"{iv.start}..{iv.end}" for iv in st.derived_coverage_intervals) or "-"
            print(
                f"  {st.dataset_kind:21s} target={st.target_code:18s} "
                f"enabled={st.enabled} watermark={st.watermark_at} "
                f"managed_start={st.managed_history_start_date} coverage=[{ivs}]"
            )
        return 0
    finally:
        await db_manager.dispose()


async def _run_sync_status(
    *,
    source_code: str | None,
    dataset_kind: str | None,
    limit: int,
) -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    db_manager = DatabaseManager(settings.database_url)
    try:
        repo = SqlAlchemySyncStateRepository(db_manager.session_factory)
        kind_filter = cast(SyncDatasetKind, dataset_kind) if dataset_kind is not None else None
        states = await repo.list_dataset_states(source_code=source_code, dataset_kind=kind_filter)
        jobs = await repo.list_jobs(
            source_code=source_code,
            dataset_kind=kind_filter,
            limit=limit,
        )
        print(f"=== Sync Dataset States ({len(states)}) ===")
        for st in states:
            ivs = ", ".join(f"{iv.start}..{iv.end}" for iv in st.derived_coverage_intervals) or "-"
            print(
                f"  {st.dataset_kind:21s} target={st.target_code:18s} enabled={st.enabled} "
                f"last_ok={st.last_succeeded_at} watermark={st.watermark_at} "
                f"max_fact={st.max_observed_fact_date} coverage=[{ivs}]"
            )
        print(f"=== Recent Sync Jobs ({len(jobs)}) ===")
        for j in jobs:
            print(
                f"  #{j.id} {j.dataset_kind}:{j.target_code} mode={j.mode} "
                f"status={j.status} attempt={j.attempt}/{j.max_attempts} "
                f"trigger={j.trigger_kind} duration={j.duration_seconds}s"
            )
        return 0
    finally:
        await db_manager.dispose()


async def _run_sync_plan(
    *,
    source_code: str | None,
    dataset_kind: str | None,
) -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    db_manager = DatabaseManager(settings.database_url)
    try:
        repo = SqlAlchemySyncStateRepository(db_manager.session_factory)
        kind_filter = cast(SyncDatasetKind, dataset_kind) if dataset_kind is not None else None
        states = await repo.list_dataset_states(source_code=source_code, dataset_kind=kind_filter)
        now_utc = datetime.now(UTC)
        print(f"=== Sync Plan (as of {now_utc.isoformat()}) ===")
        for st in states:
            policy = SyncSchedulePolicy.from_dict(st.schedule_policy)
            if st.dataset_kind == "woocommerce_products":
                plan = plan_woocommerce_acquisition(
                    now_utc=now_utc,
                    watermark_at=st.watermark_at,
                    policy=policy,
                )
                print(
                    f"  {st.dataset_kind:21s} target={st.target_code:18s} "
                    f"mode={plan.mode} reason={plan.reason}"
                )
            elif st.dataset_kind in ("gsc", "ga4", "ads"):
                tz_name = str(
                    st.state_metadata.get("reporting_timezone")
                    or (GSC_REPORTING_TIMEZONE if st.dataset_kind == "gsc" else "Europe/Madrid")
                )
                aplan = plan_analytical_sync_windows(
                    now_utc=now_utc,
                    reporting_timezone=tz_name,
                    policy=policy,
                    covered_intervals=st.derived_coverage_intervals,
                    managed_history_start=st.managed_history_start_date,
                )
                wins = ", ".join(
                    f"{a.mode}:{a.window.start}..{a.window.end}" for a in aplan.planned_acquisitions
                )
                gaps = ", ".join(f"{g.start}..{g.end}" for g in aplan.internal_gaps) or "none"
                print(
                    f"  {st.dataset_kind:21s} target={st.target_code:18s} tz={tz_name} "
                    f"target_end={aplan.target_available_end} gaps=[{gaps}] "
                    f"planned=[{wins}] truncated={aplan.truncated_by_catchup_cap}"
                )
            else:
                print(
                    f"  {st.dataset_kind:21s} target={st.target_code:18s} "
                    f"mode=complete/metadata (chained after catalogue reconciliation)"
                )
        return 0
    finally:
        await db_manager.dispose()


async def _run_sync_enqueue(
    *,
    dataset_kind: str,
    target_code: str,
    source_code: str,
    mode: str,
    date_start: str | None,
    date_end: str | None,
    report_type: str | None = None,
    priority: int = 0,
) -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    params: dict[str, object] = {}
    if date_start is not None:
        params["date_start"] = date_start
    if date_end is not None:
        params["date_end"] = date_end
    if report_type is not None:
        params["report_type"] = report_type
    db_manager = DatabaseManager(settings.database_url)
    try:
        repo = SqlAlchemySyncStateRepository(db_manager.session_factory)
        outcome = await repo.enqueue_job(
            dataset_kind=cast(SyncDatasetKind, dataset_kind),
            target_code=target_code,
            source_code=source_code,
            mode=cast(SyncJobMode, mode),
            params=params,
            trigger_kind="cli",
            priority=priority,
        )
        print(
            f"Sync job #{outcome.job.id} ({outcome.action}): "
            f"{outcome.job.dataset_kind}:{outcome.job.target_code} "
            f"mode={outcome.job.mode} status={outcome.job.status} "
            f"superseded={list(outcome.superseded_job_ids)}"
        )
        return 0
    except SyncValidationError as exc:
        print(f"Sync enqueue error: {exc}", file=sys.stderr)
        return 1
    finally:
        await db_manager.dispose()


async def _run_sync_worker(
    *,
    once: bool,
    drain: bool,
    max_jobs: int,
    run_scheduler: bool,
    lease_seconds: int,
    heartbeat_seconds: int,
    recovery_sweep_seconds: int,
    poll_interval_seconds: float,
    scheduler_interval_seconds: float,
    worker_id: str | None,
) -> int:
    import signal

    from product_intelligence.application.sync_scheduler import SyncSchedulerService
    from product_intelligence.application.sync_worker import (
        SyncWorkerConfig,
        SyncWorkerService,
    )
    from product_intelligence.infrastructure.sync_executor import (
        DefaultSyncDatasetExecutor,
        SqlAlchemySyncMetadataLookup,
    )

    settings = get_settings()
    configure_logging(settings.log_level)
    db_manager = DatabaseManager(settings.database_url)
    try:
        sync_repo = SqlAlchemySyncStateRepository(db_manager.session_factory)
        lock_mgr = PostgresExecutionLockManager(settings.database_url)
        meta_lookup = SqlAlchemySyncMetadataLookup(db_manager.session_factory)
        scheduler = SyncSchedulerService(
            sync_repository=sync_repo,
            metadata_lookup=meta_lookup,
        )
        executor = DefaultSyncDatasetExecutor(
            session_factory=db_manager.session_factory,
            settings=settings,
        )
        cfg_kwargs: dict[str, object] = {
            "lease_seconds": lease_seconds,
            "heartbeat_seconds": heartbeat_seconds,
            "recovery_sweep_seconds": recovery_sweep_seconds,
            "poll_interval_seconds": poll_interval_seconds,
            "scheduler_interval_seconds": scheduler_interval_seconds,
        }
        if worker_id is not None:
            cfg_kwargs["worker_id"] = worker_id
        worker_cfg = SyncWorkerConfig(
            worker_id=worker_id or SyncWorkerConfig().worker_id,
            lease_seconds=lease_seconds,
            heartbeat_seconds=heartbeat_seconds,
            runtime_heartbeat_seconds=float(settings.sync_worker_runtime_heartbeat_seconds),
            recovery_sweep_seconds=recovery_sweep_seconds,
            poll_interval_seconds=poll_interval_seconds,
            scheduler_interval_seconds=scheduler_interval_seconds,
            app_revision=settings.app_revision or os.environ.get("PIP_IMAGE_TAG"),
        )
        worker = SyncWorkerService(
            sync_repository=sync_repo,
            lock_manager=lock_mgr,
            executor=executor,
            scheduler=scheduler,
            config=worker_cfg,
        )

        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            with contextlib.suppress(NotImplementedError):
                loop.add_signal_handler(sig, worker.request_shutdown)

        if once:
            res = await worker.run_once(run_scheduler=run_scheduler, run_recovery=True)
            print(
                f"Sync worker --once: disposition={res.disposition} "
                f"job_id={res.job_id} target={res.dataset_kind}:{res.target_code} "
                f"chained={list(res.chained_job_ids)}"
            )
            return 0 if res.disposition in ("idle", "succeeded", "deferred_lock_conflict") else 1

        if drain:
            results = await worker.drain_ready_jobs(
                max_jobs=max_jobs,
                run_scheduler=run_scheduler,
                run_recovery=True,
            )
            print(f"Sync worker --drain processed {len(results)} job(s):")
            any_failed = False
            for r in results:
                print(
                    f"  job #{r.job_id}: {r.dataset_kind}:{r.target_code} "
                    f"mode={r.mode} disposition={r.disposition} "
                    f"chained={list(r.chained_job_ids)} error={r.error_code}"
                )
                if r.disposition == "failed":
                    any_failed = True
            return 1 if any_failed else 0

        await worker.run_forever(run_scheduler=run_scheduler)
        return 0
    except (ValueError, SyncValidationError) as exc:
        print(f"Sync worker configuration error: {exc}", file=sys.stderr)
        return 1
    finally:
        await db_manager.dispose()


async def _run_sync_set_enabled(
    *,
    dataset_kind: str | None,
    target_code: str | None,
    enabled: bool,
    disable_all: bool,
) -> int:
    from product_intelligence.domain.sync_planning import (
        SyncSchedulePolicy,
        compute_next_scheduled_at,
    )

    settings = get_settings()
    configure_logging(settings.log_level)
    db_manager = DatabaseManager(settings.database_url)
    try:
        repo = SqlAlchemySyncStateRepository(db_manager.session_factory)
        now = datetime.now(UTC)
        if disable_all:
            states = await repo.list_dataset_states()
            for st in states:
                await repo.update_dataset_schedule(
                    dataset_kind=st.dataset_kind,
                    target_code=st.target_code,
                    enabled=False,
                    clear_next_scheduled_at=True,
                    now=now,
                )
            print(
                f"Disabled automatic synchronization for all {len(states)} dataset state(s). "
                "Existing queued jobs and running worker processes are unaffected; "
                "use 'pip-ops.sh worker-down' to stop execution."
            )
            return 0

        if not dataset_kind or not target_code:
            print(
                "Error: --dataset-kind and --target-code are required (or --all for sync-disable).",
                file=sys.stderr,
            )
            return 1

        kind = cast(SyncDatasetKind, dataset_kind)
        current = await repo.get_dataset_state(dataset_kind=kind, target_code=target_code)
        if current is None:
            print(
                f"Sync dataset state '{kind}:{target_code}' does not exist. Run sync-bootstrap.",
                file=sys.stderr,
            )
            return 1
        policy = SyncSchedulePolicy.from_dict(current.schedule_policy)
        next_due = compute_next_scheduled_at(policy=policy, now_utc=now) if enabled else None
        updated = await repo.update_dataset_schedule(
            dataset_kind=kind,
            target_code=target_code,
            enabled=enabled,
            next_scheduled_at=next_due,
            clear_next_scheduled_at=not enabled,
            now=now,
        )
        action = "Enabled" if enabled else "Disabled"
        print(
            f"{action} automatic sync for {updated.dataset_kind}:{updated.target_code} "
            f"(next_scheduled_at={updated.next_scheduled_at})"
        )
        return 0
    except SyncValidationError as exc:
        print(f"Sync schedule update error: {exc}", file=sys.stderr)
        return 1
    finally:
        await db_manager.dispose()


async def _run_sync_configure(
    *,
    dataset_kind: str,
    target_code: str,
    interval_minutes: int | None,
    daily_hour: int | None,
    daily_minute: int | None,
    overlap_minutes: int | None,
    rolling_window_days: int | None,
    availability_lag_days: int | None,
    max_window_days: int | None,
    max_catchup_days: int | None,
    max_attempts: int | None,
    managed_history_start: date | None,
) -> int:
    from product_intelligence.domain.sync_planning import (
        SyncSchedulePolicy,
        compute_next_scheduled_at,
    )

    settings = get_settings()
    configure_logging(settings.log_level)
    db_manager = DatabaseManager(settings.database_url)
    try:
        repo = SqlAlchemySyncStateRepository(db_manager.session_factory)
        kind = cast(SyncDatasetKind, dataset_kind)
        current = await repo.get_dataset_state(dataset_kind=kind, target_code=target_code)
        if current is None:
            print(
                f"Sync dataset state '{kind}:{target_code}' does not exist. Run sync-bootstrap.",
                file=sys.stderr,
            )
            return 1
        merged = dict(current.schedule_policy)
        overrides: dict[str, object] = {
            "interval_minutes": interval_minutes,
            "daily_hour": daily_hour,
            "daily_minute": daily_minute,
            "overlap_minutes": overlap_minutes,
            "rolling_window_days": rolling_window_days,
            "availability_lag_days": availability_lag_days,
            "max_window_days": max_window_days,
            "max_catchup_days": max_catchup_days,
            "max_attempts": max_attempts,
        }
        for key, val in overrides.items():
            if val is not None:
                merged[key] = val

        validated = SyncSchedulePolicy.from_dict(merged)
        now = datetime.now(UTC)
        next_due = (
            compute_next_scheduled_at(policy=validated, now_utc=now) if current.enabled else None
        )
        updated = await repo.update_dataset_schedule(
            dataset_kind=kind,
            target_code=target_code,
            schedule_policy=validated.to_dict(),
            next_scheduled_at=next_due,
            managed_history_start_date=managed_history_start,
            now=now,
        )
        print(
            f"Updated sync policy for {updated.dataset_kind}:{updated.target_code}: "
            f"enabled={updated.enabled} managed_start={updated.managed_history_start_date} "
            f"next_scheduled_at={updated.next_scheduled_at} policy={updated.schedule_policy}"
        )
        return 0
    except SyncValidationError as exc:
        print(f"Sync policy validation error: {exc}", file=sys.stderr)
        return 1
    finally:
        await db_manager.dispose()


async def _run_evaluate_ai_analyst(
    *,
    mode: EvalMode,
    dataset_path: Path | None,
    case_ids: list[str],
    repeats: int,
    max_cost_usd: Decimal | None,
    allow_remote: bool,
    pricing_override_json: Path | None,
    output_json: Path | None,
) -> int:
    import json

    from product_intelligence.domain.ai_analyst import AiAnalystLimits, LlmClient

    settings = get_settings()
    configure_logging(settings.log_level)

    custom_table = (
        load_pricing_table_from_json(pricing_override_json.read_text(encoding="utf-8"))
        if pricing_override_json is not None
        else None
    )
    llm_client: LlmClient | None = None
    if mode == "local_llama_cpp":
        llm_client = LlamaCppHttpClient(
            LlamaCppClientConfig(
                base_url=settings.ai_analyst_llm_base_url,
                model_id=settings.ai_analyst_model_id,
                timeout_seconds=settings.ai_analyst_timeout_seconds,
                seed=settings.ai_analyst_seed,
            )
        )
    elif mode == "remote_api":
        if not (allow_remote and settings.ai_analyst_allow_remote):
            print(
                "Remote evaluation requires both --allow-remote and AI_ANALYST_ALLOW_REMOTE=true.",
                file=sys.stderr,
            )
            return 2
        if (
            not settings.ai_analyst_remote_api_key
            or not settings.ai_analyst_remote_model_id
            or settings.ai_analyst_remote_max_context_tokens is None
        ):
            print("Remote API settings are incomplete.", file=sys.stderr)
            return 2
        llm_client = OpenAiResponsesHttpClient(
            OpenAiResponsesClientConfig(
                api_key=settings.ai_analyst_remote_api_key,
                model_id=settings.ai_analyst_remote_model_id,
                base_url=settings.ai_analyst_remote_api_base_url,
                max_context_tokens=settings.ai_analyst_remote_max_context_tokens,
                timeout_seconds=settings.ai_analyst_timeout_seconds,
                max_retries=settings.ai_analyst_remote_max_retries,
                store_responses=settings.ai_analyst_remote_store_responses,
            )
        )

    limits = AiAnalystLimits(
        max_tool_calls=settings.ai_analyst_max_tool_calls,
        max_question_chars=settings.ai_analyst_max_question_chars,
        max_evidence_payload_bytes=settings.ai_analyst_max_evidence_payload_bytes,
        max_cumulative_evidence_tokens=settings.ai_analyst_max_cumulative_evidence_tokens,
        max_prompt_tokens=settings.ai_analyst_max_prompt_tokens,
        max_completion_tokens=settings.ai_analyst_max_completion_tokens,
        max_execution_seconds=settings.ai_analyst_timeout_seconds,
    )
    report = await run_ai_analyst_eval(
        mode=mode,
        dataset_path=dataset_path,
        case_ids=case_ids or None,
        repeats=repeats,
        llm_client=llm_client,
        limits=limits,
        allow_remote=bool(allow_remote and settings.ai_analyst_allow_remote),
        allow_real_data_remote=False,
        data_origin="synthetic_eval_fixtures",
        max_total_cost_usd=max_cost_usd,
        custom_pricing_table=custom_table,
    )
    rendered = json.dumps(report.to_dict(), indent=2, ensure_ascii=False)
    if output_json is not None:
        output_json.parent.mkdir(parents=True, exist_ok=True)
        output_json.write_text(rendered + "\n", encoding="utf-8")
    print(
        f"AI Analyst Eval [{report.mode}] provider={report.provider_name} "
        f"model={report.model_id} real_eval={report.is_real_model_evaluation} "
        f"passed={report.passed_runs}/{report.total_runs} ({report.pass_rate:.1%}) "
        f"cost={report.total_cost_usd} {report.cost_status}"
    )
    return (
        0 if report.passed_runs == report.total_runs and not report.aborted_due_to_budget_cap else 1
    )


async def _run_serve_mcp() -> int:
    settings = get_settings()
    configure_logging(settings.log_level, stream=sys.stderr)
    try:
        return await run_mcp_stdio(settings)
    except (AnalyticalAuthenticationError, AnalyticalAuthorizationError) as exc:
        print(f"MCP configuration authorization error: {exc}", file=sys.stderr)
        return 2


async def _run_seed_demo(*, allow_non_dev: bool) -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    if settings.app_env == "production" and not allow_non_dev:
        print(
            "Refusing to seed demo dataset when APP_ENV=production without --allow-non-dev.",
            file=sys.stderr,
        )
        return 1
    db_manager = DatabaseManager(settings.database_url)
    try:
        summary = await seed_offline_demo_dataset(db_manager.session_factory)
        print(
            "Seeded offline demo dataset: "
            f"sources={summary.sources}, products={summary.products}, "
            f"categories={summary.categories}, url_aliases={summary.url_aliases}, "
            f"identifier_history={summary.identifier_history_rows}, "
            f"match_candidates={summary.match_candidates}, "
            f"gsc_facts={summary.gsc_facts}, ga4_facts={summary.ga4_facts}, "
            f"ads_campaign_facts={summary.ads_campaign_facts}, "
            f"ads_product_facts={summary.ads_product_facts} "
            f"({summary.date_start}..{summary.date_end})"
        )
        return 0
    finally:
        await db_manager.dispose()


async def _run_revoke_user_sessions(*, principal_id: str, reason: str) -> int:
    from product_intelligence.infrastructure.db.auth_repository import (
        SqlAlchemyAuthSessionRepository,
    )

    settings = get_settings()
    configure_logging(settings.log_level)
    db_manager = DatabaseManager(settings.database_url)
    try:
        repo = SqlAlchemyAuthSessionRepository(db_manager.session_factory)
        count = await repo.revoke_principal_sessions(
            principal_id=principal_id.strip(),
            revoked_at=datetime.now(UTC),
            reason=reason.strip() or "admin_revoke",
        )
        print(f"Revoked {count} active session(s) for principal_id={principal_id.strip()}")
        return 0
    finally:
        await db_manager.dispose()


async def _run_purge_auth_sessions() -> int:
    from product_intelligence.infrastructure.db.auth_repository import (
        SqlAlchemyAuthSessionRepository,
    )

    settings = get_settings()
    configure_logging(settings.log_level)
    db_manager = DatabaseManager(settings.database_url)
    try:
        repo = SqlAlchemyAuthSessionRepository(db_manager.session_factory)
        sessions_deleted, flows_deleted = await repo.purge_all_auth_state()
        print(f"Purged auth state: sessions={sessions_deleted}, oidc_flows={flows_deleted}")
        return 0
    finally:
        await db_manager.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
