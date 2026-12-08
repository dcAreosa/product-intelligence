"""Concrete infrastructure executor and metadata lookup for the Phase 3B sync worker."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Literal, cast
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from product_intelligence.application.ads_sync import AdsSyncService
from product_intelligence.application.analytics_ingestion import AnalyticsIngestionService
from product_intelligence.application.ga4_sync import Ga4ReportSyncService
from product_intelligence.application.gsc_sync import GscReportSyncService
from product_intelligence.application.localization_sync import LocalizationSyncService
from product_intelligence.application.sync_scheduler import SyncSchedulingMetadataLookup
from product_intelligence.application.sync_worker import (
    SyncDatasetExecutor,
    SyncExecutionOutcome,
)
from product_intelligence.application.woocommerce_metadata_sync import (
    WooCommerceMetadataSyncService,
)
from product_intelligence.application.woocommerce_sync import WooCommerceSyncService
from product_intelligence.domain.ads import (
    AdsAccountConfig,
    AdsConfigurationError,
    AdsReportType,
    GoogleAdsApiClient,
)
from product_intelligence.domain.categories import PriceTaxBasis
from product_intelligence.domain.ga4_connector import Ga4ConnectorConfig, Ga4DataApiClient
from product_intelligence.domain.gsc import GscPropertyConfig, GscSearchAnalyticsClient
from product_intelligence.domain.sync import (
    DateInterval,
    ExecutionLockKey,
    NativeRunRef,
    SyncDatasetKind,
    SyncDatasetState,
    SyncExecutionFence,
    SyncJobRecord,
    SyncValidationError,
)
from product_intelligence.domain.sync_planning import (
    GSC_REPORTING_TIMEZONE,
    OPERATIONAL_SCHEDULE_TIMEZONE,
    SyncSchedulePolicy,
    plan_analytical_sync_windows,
)
from product_intelligence.domain.woocommerce import (
    WooCommerceBatchProductClient,
    WooCommerceMetadataClient,
    WooCommerceRestClient,
    WooCommerceSourceConfig,
)
from product_intelligence.infrastructure.ads.client import (
    HttpxGoogleAdsClient,
    ServiceAccountAdsTokenProvider,
)
from product_intelligence.infrastructure.config import Settings
from product_intelligence.infrastructure.db.ads_repository import (
    SqlAlchemyAdsIngestionRepository,
)
from product_intelligence.infrastructure.db.analytics_repository import (
    SqlAlchemyAnalyticsIngestionRepository,
)
from product_intelligence.infrastructure.db.gsc_repository import (
    SqlAlchemyGscIngestionRepository,
)
from product_intelligence.infrastructure.db.localization_repository import (
    SqlAlchemyLocalizationSyncRepository,
)
from product_intelligence.infrastructure.db.models import (
    AdsAccountModel,
    AnalyticsPropertyModel,
    GscPropertyModel,
    SourceSystemModel,
)
from product_intelligence.infrastructure.db.product_repository import (
    SqlAlchemyProductIngestionRepository,
)
from product_intelligence.infrastructure.db.sync_lock_resolver import (
    resolve_ads_lock_keys,
    resolve_catalogue_lock_keys,
    resolve_ga4_lock_keys,
    resolve_gsc_lock_keys,
)
from product_intelligence.infrastructure.ga4.client import (
    HttpxGa4DataApiClient,
    ServiceAccountTokenProvider,
)
from product_intelligence.infrastructure.gsc.auth import InstalledAppGscTokenProvider
from product_intelligence.infrastructure.gsc.client import HttpxGscSearchAnalyticsClient
from product_intelligence.infrastructure.woocommerce.client import HttpxWooCommerceClient


def _source_short_name(source_code: str) -> Literal["zoca", "digalco"]:
    if source_code == "zoca_woocommerce":
        return "zoca"
    if source_code == "digalco_woocommerce":
        return "digalco"
    raise SyncValidationError(f"Unsupported WooCommerce source_code '{source_code}'.")


def _build_woo_source_config(settings: Settings, source_code: str) -> WooCommerceSourceConfig:
    short = _source_short_name(source_code)
    if short == "zoca":
        base_url = settings.woo_zoca_base_url
        key = settings.woo_zoca_consumer_key
        secret = settings.woo_zoca_consumer_secret
        display_name = "Zoca WooCommerce"
    else:
        base_url = settings.woo_digalco_base_url
        key = settings.woo_digalco_consumer_key
        secret = settings.woo_digalco_consumer_secret
        display_name = "Digalco WooCommerce"

    if not base_url or not key or not secret:
        raise SyncValidationError(
            f"Missing WooCommerce credentials/base URL configuration for '{source_code}'."
        )
    canon_hosts, local_hosts = settings.resolve_woo_hosts(source_code)
    media_host = settings.resolve_woo_media_delivery_host(source_code)
    return WooCommerceSourceConfig(
        source_code=source_code,
        source_name=display_name,
        base_url=base_url,
        consumer_key=key,
        consumer_secret=secret,
        canonical_hosts=canon_hosts,
        local_hosts=local_hosts,
        media_delivery_host=media_host,
        currency="EUR",
        language_code="es",
        per_page=settings.woo_per_page,
        timeout_seconds=settings.woo_timeout_seconds,
        verify_ssl=settings.woo_verify_ssl,
    )


class SqlAlchemySyncMetadataLookup(SyncSchedulingMetadataLookup):
    """PostgreSQL read-only lookup for source tax basis and reporting timezones."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def get_source_price_tax_basis(self, source_code: str) -> PriceTaxBasis:
        async with self._session_factory() as session:
            val = await session.scalar(
                select(SourceSystemModel.price_tax_basis).where(
                    SourceSystemModel.code == source_code
                )
            )
            if val in (
                "tax_inclusive",
                "tax_exclusive",
                "unspecified",
                "uncertain_pending_reconciliation",
            ):
                return val
            return "unspecified"

    async def get_reporting_timezone(
        self,
        *,
        dataset_kind: SyncDatasetKind,
        target_code: str,
    ) -> str:
        if dataset_kind == "gsc":
            return GSC_REPORTING_TIMEZONE
        async with self._session_factory() as session:
            if dataset_kind == "ga4":
                tz = await session.scalar(
                    select(AnalyticsPropertyModel.time_zone).where(
                        AnalyticsPropertyModel.property_code == target_code
                    )
                )
                return str(tz) if tz else OPERATIONAL_SCHEDULE_TIMEZONE
            if dataset_kind == "ads":
                tz = await session.scalar(
                    select(AdsAccountModel.time_zone).where(
                        AdsAccountModel.account_code == target_code
                    )
                )
                return str(tz) if tz else OPERATIONAL_SCHEDULE_TIMEZONE
        return OPERATIONAL_SCHEDULE_TIMEZONE


class DefaultSyncDatasetExecutor(SyncDatasetExecutor):
    """Explicit dataset-to-service execution dispatcher propagating SyncExecutionFence."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        woo_client_factory: Callable[[WooCommerceSourceConfig], WooCommerceRestClient]
        | None = None,
        woo_meta_client_factory: Callable[[WooCommerceSourceConfig], WooCommerceMetadataClient]
        | None = None,
        woo_batch_client_factory: Callable[[WooCommerceSourceConfig], WooCommerceBatchProductClient]
        | None = None,
        gsc_client_factory: Callable[[], GscSearchAnalyticsClient] | None = None,
        ga4_client_factory: Callable[[Ga4ConnectorConfig], Ga4DataApiClient] | None = None,
        ads_client_factory: Callable[[], GoogleAdsApiClient] | None = None,
        now_provider: Callable[[], datetime] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._woo_client_factory = woo_client_factory
        self._woo_meta_client_factory = woo_meta_client_factory
        self._woo_batch_client_factory = woo_batch_client_factory
        self._gsc_client_factory = gsc_client_factory
        self._ga4_client_factory = ga4_client_factory
        self._ads_client_factory = ads_client_factory
        self._now = now_provider or (lambda: datetime.now(UTC))
        self._metadata_lookup = SqlAlchemySyncMetadataLookup(session_factory)

    async def resolve_lock_keys(self, job: SyncJobRecord) -> tuple[ExecutionLockKey, ...]:
        if job.dataset_kind in (
            "woocommerce_products",
            "woocommerce_metadata",
            "wpml_localization",
        ):
            return await resolve_catalogue_lock_keys(self._session_factory, job.source_code)
        if job.dataset_kind == "gsc":
            return await resolve_gsc_lock_keys(
                self._session_factory,
                job.target_code,
                token_path=self._settings.gsc_oauth_token_path,
            )
        if job.dataset_kind == "ga4":
            return await resolve_ga4_lock_keys(self._session_factory, job.target_code)
        if job.dataset_kind == "ads":
            return await resolve_ads_lock_keys(self._session_factory, job.target_code)
        raise SyncValidationError(f"Unsupported dataset_kind '{job.dataset_kind}'.")

    async def execute(
        self,
        job: SyncJobRecord,
        *,
        fence: SyncExecutionFence,
        state: SyncDatasetState | None,
    ) -> SyncExecutionOutcome:
        if job.dataset_kind == "woocommerce_products":
            return await self._execute_woocommerce_products(job, fence=fence, state=state)
        if job.dataset_kind == "woocommerce_metadata":
            return await self._execute_woocommerce_metadata(job, fence=fence)
        if job.dataset_kind == "wpml_localization":
            return await self._execute_wpml_localization(job, fence=fence)
        if job.dataset_kind == "gsc":
            return await self._execute_gsc(job, fence=fence, state=state)
        if job.dataset_kind == "ga4":
            return await self._execute_ga4(job, fence=fence, state=state)
        if job.dataset_kind == "ads":
            return await self._execute_ads(job, fence=fence, state=state)
        raise SyncValidationError(f"Unsupported dataset_kind '{job.dataset_kind}'.")

    def _make_woo_client(self, config: WooCommerceSourceConfig) -> WooCommerceRestClient:
        if self._woo_client_factory is not None:
            return self._woo_client_factory(config)
        return HttpxWooCommerceClient(config)

    def _make_woo_meta_client(self, config: WooCommerceSourceConfig) -> WooCommerceMetadataClient:
        if self._woo_meta_client_factory is not None:
            return self._woo_meta_client_factory(config)
        return HttpxWooCommerceClient(config)

    def _make_woo_batch_client(
        self, config: WooCommerceSourceConfig
    ) -> WooCommerceBatchProductClient:
        if self._woo_batch_client_factory is not None:
            return self._woo_batch_client_factory(config)
        return HttpxWooCommerceClient(config)

    async def _execute_woocommerce_products(
        self,
        job: SyncJobRecord,
        *,
        fence: SyncExecutionFence,
        state: SyncDatasetState | None,
    ) -> SyncExecutionOutcome:
        config = _build_woo_source_config(self._settings, job.source_code)
        repo = SqlAlchemyProductIngestionRepository(self._session_factory)
        woo_client = self._make_woo_client(config)
        product_sync = WooCommerceSyncService(repo, woo_client)

        current_tax_basis = await self._metadata_lookup.get_source_price_tax_basis(job.source_code)
        policy = SyncSchedulePolicy.from_dict(state.schedule_policy if state is not None else None)
        watermark = state.watermark_at if state is not None else None

        # Incremental acquisition must NEVER bypass a required tax-basis reconciliation
        # or an uninitialized durable watermark.
        if job.mode == "tax_reconcile" or current_tax_basis == "uncertain_pending_reconciliation":
            meta_client = self._make_woo_meta_client(config)
            meta_sync = WooCommerceMetadataSyncService(repo, meta_client)
            acquisition_started_at = self._now()
            sync_res, verified_basis = await meta_sync.reconcile_catalogue_with_tax_basis(
                config,
                product_sync_service=product_sync,
                fence=fence,
            )
            return SyncExecutionOutcome(
                native_run_refs=(NativeRunRef(table="ingestion_runs", run_id=sync_res.run_id),),
                result_summary={
                    "effective_mode": "tax_reconcile",
                    "fetched": sync_res.fetched_count,
                    "imported": sync_res.imported_count,
                    "created": sync_res.created_count,
                    "updated": sync_res.updated_count,
                    "unchanged": sync_res.unchanged_count,
                    "deactivated": sync_res.deactivated_count,
                    "verified_price_tax_basis": verified_basis,
                },
                watermark_at=acquisition_started_at,
                is_complete_reconciliation=True,
                state_metadata_patch={"last_verified_price_tax_basis": verified_basis},
            )

        if job.mode == "complete" or watermark is None:
            acquisition_started_at = self._now()
            sync_res = await product_sync.sync(
                config,
                mode="complete",
                dry_run=False,
                fence=fence,
            )
            return SyncExecutionOutcome(
                native_run_refs=(NativeRunRef(table="ingestion_runs", run_id=sync_res.run_id),),
                result_summary={
                    "effective_mode": "complete",
                    "fetched": sync_res.fetched_count,
                    "imported": sync_res.imported_count,
                    "created": sync_res.created_count,
                    "updated": sync_res.updated_count,
                    "unchanged": sync_res.unchanged_count,
                    "deactivated": sync_res.deactivated_count,
                },
                watermark_at=acquisition_started_at,
                is_complete_reconciliation=True,
            )

        # Bounded incremental acquisition: fixed [watermark - overlap, upper_bound] UTC window
        upper_bound = self._now()
        wm_utc = (
            watermark.replace(tzinfo=UTC) if watermark.tzinfo is None else watermark.astimezone(UTC)
        )
        lower_bound = wm_utc - timedelta(minutes=policy.overlap_minutes)
        if lower_bound >= upper_bound:
            lower_bound = upper_bound - timedelta(minutes=max(1, policy.overlap_minutes))

        sync_res = await product_sync.sync(
            config,
            mode="modified_since",
            modified_after=lower_bound,
            modified_before=upper_bound,
            dry_run=False,
            fence=fence,
        )
        return SyncExecutionOutcome(
            native_run_refs=(NativeRunRef(table="ingestion_runs", run_id=sync_res.run_id),),
            result_summary={
                "effective_mode": "incremental",
                "modified_after": lower_bound.isoformat(),
                "modified_before": upper_bound.isoformat(),
                "fetched": sync_res.fetched_count,
                "imported": sync_res.imported_count,
                "created": sync_res.created_count,
                "updated": sync_res.updated_count,
                "unchanged": sync_res.unchanged_count,
            },
            watermark_at=upper_bound,
            is_incremental_success=True,
        )

    async def _execute_woocommerce_metadata(
        self,
        job: SyncJobRecord,
        *,
        fence: SyncExecutionFence,
    ) -> SyncExecutionOutcome:
        config = _build_woo_source_config(self._settings, job.source_code)
        repo = SqlAlchemyProductIngestionRepository(self._session_factory)
        meta_client = self._make_woo_meta_client(config)
        meta_sync = WooCommerceMetadataSyncService(repo, meta_client)
        explicit_basis, explicit_prov = self._settings.resolve_woo_price_tax_basis(job.source_code)
        report = await meta_sync.sync_metadata(
            config,
            dry_run=False,
            sync_categories=True,
            sync_tax_basis=True,
            explicit_price_tax_basis=explicit_basis,
            explicit_price_tax_basis_provenance=explicit_prov,
            fence=fence,
            allow_verified_flip=False,
        )
        needs_tax_reconcile = report.price_tax_basis == "uncertain_pending_reconciliation"
        return SyncExecutionOutcome(
            result_summary={
                "categories_fetched": report.categories_fetched,
                "categories_created": report.categories_created,
                "categories_updated": report.categories_updated,
                "categories_unchanged": report.categories_unchanged,
                "price_tax_basis": report.price_tax_basis,
                "tax_basis_updated": report.tax_basis_updated,
            },
            requires_tax_reconciliation=needs_tax_reconcile,
            state_metadata_patch={"last_observed_price_tax_basis": report.price_tax_basis},
        )

    async def _execute_wpml_localization(
        self,
        job: SyncJobRecord,
        *,
        fence: SyncExecutionFence,
    ) -> SyncExecutionOutcome:
        config = _build_woo_source_config(self._settings, job.source_code)
        repo = SqlAlchemyLocalizationSyncRepository(self._session_factory)
        batch_client = self._make_woo_batch_client(config)
        service = LocalizationSyncService(repo)
        allowed_hosts = list(config.canonical_hosts) + list(config.local_hosts)
        parsed_host = (urlparse(config.base_url).hostname or "").strip().lower()
        if parsed_host and parsed_host not in {h.lower() for h in allowed_hosts}:
            allowed_hosts.append(parsed_host)
        snapshot_id = f"{config.source_code}-worker-{self._now().strftime('%Y%m%dT%H%M%SZ')}"
        report = await service.sync_from_woocommerce_rest(
            woo_client=batch_client,
            source_code=config.source_code,
            snapshot_id=snapshot_id,
            snapshot_mode="complete",
            allowed_hosts=allowed_hosts,
            primary_language=config.language_code,
            base_url=config.base_url,
            dry_run=False,
            fence=fence,
        )
        if report.status != "succeeded" or report.sync_summary is None:
            raise SyncValidationError(
                report.error_summary
                or f"WPML localization sync aborted with status={report.status}."
            )
        return SyncExecutionOutcome(
            native_run_refs=(
                NativeRunRef(table="localization_sync_runs", run_id=report.sync_summary.run_id),
            ),
            result_summary={
                "snapshot_id": report.snapshot_id,
                "validated_translations": report.validated_translations,
                "created": report.sync_summary.records_created,
                "updated": report.sync_summary.records_updated,
                "unchanged": report.sync_summary.records_unchanged,
                "deactivated": report.sync_summary.records_deactivated,
            },
            is_complete_reconciliation=True,
        )

    async def _resolve_analytical_window(
        self,
        job: SyncJobRecord,
        *,
        state: SyncDatasetState | None,
    ) -> DateInterval:
        raw_start = job.params.get("date_start")
        raw_end = job.params.get("date_end")
        if raw_start is not None and raw_end is not None:
            return DateInterval(
                start=date.fromisoformat(str(raw_start)),
                end=date.fromisoformat(str(raw_end)),
            )
        if job.mode == "backfill":
            raise SyncValidationError("Explicit backfill jobs require date_start and date_end.")
        policy = SyncSchedulePolicy.from_dict(state.schedule_policy if state is not None else None)
        tz = await self._metadata_lookup.get_reporting_timezone(
            dataset_kind=job.dataset_kind,
            target_code=job.target_code,
        )
        plan = plan_analytical_sync_windows(
            now_utc=self._now(),
            reporting_timezone=tz,
            policy=policy,
            covered_intervals=state.derived_coverage_intervals if state is not None else (),
            managed_history_start=state.managed_history_start_date if state is not None else None,
        )
        if not plan.planned_acquisitions:
            raise SyncValidationError(
                f"No analytical window planned for {job.dataset_kind}:{job.target_code}."
            )
        return plan.planned_acquisitions[0].window

    async def _execute_gsc(
        self,
        job: SyncJobRecord,
        *,
        fence: SyncExecutionFence,
        state: SyncDatasetState | None,
    ) -> SyncExecutionOutcome:
        window = await self._resolve_analytical_window(job, state=state)
        async with self._session_factory() as session:
            prop_row = await session.scalar(
                select(GscPropertyModel).where(GscPropertyModel.property_code == job.target_code)
            )
            if prop_row is None:
                raise SyncValidationError(f"GSC property '{job.target_code}' is not registered.")
            config = GscPropertyConfig(
                property_code=prop_row.property_code,
                display_name=prop_row.display_name,
                site_url=prop_row.site_url,
                canonical_hosts=tuple(str(h) for h in prop_row.canonical_hosts),
                snapshot_hosts=tuple(str(h) for h in prop_row.snapshot_hosts),
                eligible_source_codes=tuple(str(s) for s in prop_row.eligible_source_codes),
                search_type=cast(Literal["web"], prop_row.search_type),
                source_kind="gsc_api",
            )

        if self._gsc_client_factory is not None:
            client = self._gsc_client_factory()
        else:
            token_provider = InstalledAppGscTokenProvider(
                client_secrets_path=self._settings.gsc_oauth_client_path,
                token_path=self._settings.gsc_oauth_token_path,
            )
            client = HttpxGscSearchAnalyticsClient(
                token_provider=token_provider,
                timeout_seconds=self._settings.gsc_timeout_seconds,
            )
        repo = SqlAlchemyGscIngestionRepository(self._session_factory)
        service = GscReportSyncService(client=client, ingestion_repository=repo)
        res = await service.sync_report(
            config,
            date_start=window.start,
            date_end=window.end,
            fence=fence,
        )
        summary = res.import_summary
        return SyncExecutionOutcome(
            native_run_refs=(NativeRunRef(table="gsc_import_runs", run_id=summary.run_id),),
            result_summary={
                "date_start": window.start.isoformat(),
                "date_end": window.end.isoformat(),
                "rows_fetched": res.rows_fetched,
                "created": summary.records_created,
                "updated": summary.records_updated,
                "unchanged": summary.records_unchanged,
                "removed": summary.records_removed,
            },
            requested_window=window,
            completed_window=window,
        )

    async def _execute_ga4(
        self,
        job: SyncJobRecord,
        *,
        fence: SyncExecutionFence,
        state: SyncDatasetState | None,
    ) -> SyncExecutionOutcome:
        window = await self._resolve_analytical_window(job, state=state)
        async with self._session_factory() as session:
            prop_row = await session.scalar(
                select(AnalyticsPropertyModel).where(
                    AnalyticsPropertyModel.property_code == job.target_code
                )
            )
            if prop_row is None:
                raise SyncValidationError(f"GA4 property '{job.target_code}' is not registered.")
            if not prop_row.ga4_property_id:
                raise SyncValidationError(
                    f"GA4 property '{job.target_code}' is missing ga4_property_id."
                )
            config = Ga4ConnectorConfig(
                property_code=prop_row.property_code,
                ga4_property_id=prop_row.ga4_property_id,
                display_name=prop_row.display_name,
                time_zone=prop_row.time_zone,
                currency_code=prop_row.currency_code,
                eligible_source_codes=tuple(str(s) for s in prop_row.eligible_source_codes),
                item_id_strategy=cast(
                    Literal["sku_then_external_id", "sku", "external_id"],
                    prop_row.item_id_strategy,
                ),
                lifecycle_status=cast(Literal["active", "legacy"], prop_row.lifecycle_status),
                is_preferred=bool(prop_row.is_preferred),
                credentials_path=self._settings.ga4_credentials_path,
                credentials_json=self._settings.ga4_credentials_json,
                timeout_seconds=self._settings.ga4_timeout_seconds,
                page_limit=self._settings.ga4_page_limit,
            )

        if self._ga4_client_factory is not None:
            client = self._ga4_client_factory(config)
        else:
            token_provider = ServiceAccountTokenProvider(
                credentials_path=config.credentials_path,
                credentials_json=config.credentials_json,
            )
            client = HttpxGa4DataApiClient(
                token_provider=token_provider,
                timeout_seconds=config.timeout_seconds,
                max_retries=config.max_retries,
            )
        repo = SqlAlchemyAnalyticsIngestionRepository(self._session_factory)
        ingestion_service = AnalyticsIngestionService(repo)
        sync_service = Ga4ReportSyncService(
            client=client,
            ingestion_service=ingestion_service,
            ingestion_repository=repo,
        )
        res = await sync_service.sync_report(
            config,
            date_start=window.start,
            date_end=window.end,
            fence=fence,
        )
        summary = res.import_summary
        return SyncExecutionOutcome(
            native_run_refs=(NativeRunRef(table="analytics_import_runs", run_id=summary.run_id),),
            result_summary={
                "date_start": window.start.isoformat(),
                "date_end": window.end.isoformat(),
                "rows_fetched": res.rows_fetched,
                "created": summary.records_created,
                "updated": summary.records_updated,
                "unchanged": summary.records_unchanged,
                "removed": summary.records_removed,
            },
            requested_window=window,
            completed_window=window,
        )

    async def _execute_ads(
        self,
        job: SyncJobRecord,
        *,
        fence: SyncExecutionFence,
        state: SyncDatasetState | None,
    ) -> SyncExecutionOutcome:
        window = await self._resolve_analytical_window(job, state=state)
        raw_report = str(job.params.get("report_type") or "all").strip().lower()
        if raw_report not in ("all", "campaign", "product"):
            raise SyncValidationError(f"Invalid Google Ads report_type '{raw_report}'.")
        report_type: AdsReportType = raw_report

        repo = SqlAlchemyAdsIngestionRepository(self._session_factory)
        config = await repo.get_account(job.target_code)
        if config is None:
            raise SyncValidationError(f"Google Ads account '{job.target_code}' is not registered.")
        # Attach login_customer_id from settings when configured for Zoca
        if config.login_customer_id is None and self._settings.google_ads_zoca_login_customer_id:
            config = AdsAccountConfig(
                account_code=config.account_code,
                customer_id=config.customer_id,
                display_name=config.display_name,
                currency_code=config.currency_code,
                time_zone=config.time_zone,
                eligible_source_codes=config.eligible_source_codes,
                merchant_ids=config.merchant_ids,
                item_id_strategy=config.item_id_strategy,
                source_kind=config.source_kind,
                lifecycle_status=config.lifecycle_status,
                is_preferred=config.is_preferred,
                config_version=config.config_version,
                login_customer_id=self._settings.google_ads_zoca_login_customer_id.strip(),
            )

        if self._ads_client_factory is not None:
            client = self._ads_client_factory()
        else:
            cred_path, cred_json = self._settings.resolve_google_ads_credentials()
            if not cred_path and not cred_json:
                raise AdsConfigurationError(
                    "Missing GOOGLE_ADS_CREDENTIALS_PATH or GOOGLE_ADS_CREDENTIALS_JSON."
                )
            token_provider = ServiceAccountAdsTokenProvider(
                credentials_path=cred_path,
                credentials_json=cred_json,
            )
            client = HttpxGoogleAdsClient(
                token_provider=token_provider,
                timeout_seconds=self._settings.google_ads_timeout_seconds,
                max_retries=self._settings.google_ads_max_retries,
            )

        sync_service = AdsSyncService(client=client, ingestion_repository=repo)
        res = await sync_service.sync_reports(
            config,
            date_start=window.start,
            date_end=window.end,
            report_type=report_type,
            dry_run=False,
            fence=fence,
        )
        refs: list[NativeRunRef] = []
        if res.campaign_summary is not None and res.campaign_summary.run_id is not None:
            refs.append(
                NativeRunRef(
                    table="ads_import_runs",
                    run_id=res.campaign_summary.run_id,
                    report_type="campaign",
                )
            )
        if res.product_summary is not None and res.product_summary.run_id is not None:
            refs.append(
                NativeRunRef(
                    table="ads_import_runs",
                    run_id=res.product_summary.run_id,
                    report_type="product",
                )
            )
        return SyncExecutionOutcome(
            native_run_refs=tuple(refs),
            result_summary={
                "date_start": window.start.isoformat(),
                "date_end": window.end.isoformat(),
                "report_type": report_type,
                "campaign_total": res.campaign_summary.records_total if res.campaign_summary else 0,
                "product_total": res.product_summary.records_total if res.product_summary else 0,
            },
            requested_window=window,
            completed_window=window,
        )
