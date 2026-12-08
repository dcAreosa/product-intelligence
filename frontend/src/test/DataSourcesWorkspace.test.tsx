import { LOCAL_DEV_AUTH_ME } from "./authFixtures";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AppShellProviders } from "../App";
import type {
  SyncJobHistoryPageResponse,
  SyncOperationalStatusResponse,
  SyncTriggerAllResponse,
  SyncTriggerResponse,
} from "../api/sync";
import { GlobalSyncIndicator } from "../components/sync/GlobalSyncIndicator";
import { pipQueryKeys } from "../query/queryKeys";
import {
  SYNC_POLL_INTERVALS_MS,
  computeSyncPollIntervalMs,
  invalidateAnalyticalQueriesForDataset,
  resetSyncInvalidationTracking,
  useSyncStatusPollingOwner,
} from "../query/useSyncQueries";
import { PipRoutes } from "../routing/appRoutes";

function makeContextPayload() {
  return {
    sources: [
      {
        code: "zoca_woocommerce",
        name: "Zoca WooCommerce",
        product_count: 4863,
        last_import_at: "2026-12-04T08:03:57Z",
        price_tax_basis: "tax_exclusive",
        price_tax_basis_verified_at: "2026-12-04T07:55:00Z",
      },
    ],
    selected_source_code: "zoca_woocommerce",
    categories: [],
    gsc_properties: [
      {
        property_code: "zoca-gsc",
        display_name: "Zoca GSC",
        site_url: "https://zoca.es/",
        eligible_source_codes: ["zoca_woocommerce"],
        lifecycle_status: "active",
        is_preferred: true,
      },
    ],
    ga4_properties: [
      {
        property_code: "zoca-ga4",
        display_name: "Zoca GA4",
        currency_code: "EUR",
        eligible_source_codes: ["zoca_woocommerce"],
        lifecycle_status: "active",
        is_preferred: true,
      },
    ],
    ads_accounts: [
      {
        property_code: "zoca-ads",
        display_name: "Zoca Ads",
        currency_code: "EUR",
        eligible_source_codes: ["zoca_woocommerce"],
        lifecycle_status: "active",
        is_preferred: true,
      },
    ],
    window_policy: {
      max_overview_days: 366,
      max_comparison_days: 180,
      max_cohort_days: 180,
    },
  };
}

function makeSyncStatus(
  overrides?: Partial<SyncOperationalStatusResponse>,
): SyncOperationalStatusResponse {
  return {
    server_time: "2026-12-04T08:30:00Z",
    can_trigger_sync: true,
    overall_status: "healthy",
    dataset_health_status: "healthy",
    configured_dataset_count: 6,
    active_job_count: 0,
    running_job_count: 0,
    queued_job_count: 0,
    attention_dataset_count: 0,
    worker_runtime: {
      status: "available_idle",
      worker_id: "b9d9c0cda52b:1",
      started_at: "2026-12-03T17:08:06Z",
      last_heartbeat_at: "2026-12-04T08:29:46Z",
      stopped_at: null,
      scheduler_enabled: true,
      current_job_id: null,
      app_revision: "rev-7375f69",
      stale_after_seconds: 90,
      heartbeat_age_seconds: 14,
    },
    stores: [
      {
        source_code: "zoca_woocommerce",
        source_name: "Zoca WooCommerce",
        price_tax_basis: "tax_exclusive",
        datasets: [
          {
            dataset_kind: "woocommerce_products",
            target_code: "zoca_woocommerce",
            source_code: "zoca_woocommerce",
            display_label: "WooCommerce Catalogue",
            purpose: "Product catalog snapshots, pricing, stock, and imagery.",
            configuration_status: "configured",
            execution_activity: "idle",
            execution_health: "healthy",
            special_conditions: [],
            schedule_enabled: true,
            schedule_timezone: "Europe/Madrid",
            schedule_mode: "interval_and_nightly",
            schedule_summary:
              "Incremental every 30 min (15 min overlap) + nightly complete at 02:00 Europe/Madrid",
            next_scheduled_at: "2026-12-04T09:00:00Z",
            next_incremental_at: "2026-12-04T09:00:00Z",
            next_complete_reconciliation_at: "2026-12-05T01:00:00Z",
            depends_on_dataset_kind: null,
            dependency_note: null,
            last_attempted_at: "2026-12-04T08:03:57Z",
            last_attempted_status: "succeeded",
            last_succeeded_at: "2026-12-04T08:03:57Z",
            consecutive_failures: 0,
            last_error_code: null,
            last_error_summary: null,
            last_incremental_succeeded_at: "2026-12-04T08:03:57Z",
            last_complete_reconciliation_at: "2026-12-04T07:54:56Z",
            watermark_at: "2026-12-04T08:03:56Z",
            latest_product_observed_at: "2026-12-04T08:03:56Z",
            latest_product_observation_note:
              "Most recent individual product observation timestamp; not a global catalogue freshness guarantee.",
            price_tax_basis: "tax_exclusive",
            managed_history_start_date: null,
            last_requested_window: null,
            last_completed_window: null,
            max_observed_fact_date: null,
            derived_coverage_intervals: [],
            ads_campaign_coverage_intervals: [],
            ads_product_coverage_intervals: [],
            reporting_timezone: null,
            coverage_note: null,
            running_job: null,
            queued_job_count: 0,
            next_queued_job: null,
            supported_manual_modes: ["default", "complete"],
          },
          {
            dataset_kind: "woocommerce_metadata",
            target_code: "zoca_woocommerce",
            source_code: "zoca_woocommerce",
            display_label: "WooCommerce Metadata",
            purpose:
              "Authoritative category hierarchy and verified price tax basis.",
            configuration_status: "configured",
            execution_activity: "idle",
            execution_health: "healthy",
            special_conditions: [],
            schedule_enabled: true,
            schedule_timezone: "Europe/Madrid",
            schedule_mode: "dependency_chained",
            schedule_summary:
              "Runs automatically after successful complete WooCommerce reconciliation.",
            next_scheduled_at: null,
            next_incremental_at: null,
            next_complete_reconciliation_at: null,
            depends_on_dataset_kind: "woocommerce_products",
            dependency_note:
              "Triggered atomically upon successful complete WooCommerce reconciliation.",
            last_attempted_at: "2026-12-04T07:55:00Z",
            last_attempted_status: "succeeded",
            last_succeeded_at: "2026-12-04T07:55:00Z",
            consecutive_failures: 0,
            last_error_code: null,
            last_error_summary: null,
            last_incremental_succeeded_at: null,
            last_complete_reconciliation_at: "2026-12-03T11:08:34Z",
            watermark_at: null,
            latest_product_observed_at: null,
            latest_product_observation_note: null,
            price_tax_basis: "tax_exclusive",
            managed_history_start_date: null,
            last_requested_window: null,
            last_completed_window: null,
            max_observed_fact_date: null,
            derived_coverage_intervals: [],
            ads_campaign_coverage_intervals: [],
            ads_product_coverage_intervals: [],
            reporting_timezone: null,
            coverage_note: null,
            running_job: null,
            queued_job_count: 0,
            next_queued_job: null,
            supported_manual_modes: ["default"],
          },
          {
            dataset_kind: "wpml_localization",
            target_code: "zoca_woocommerce",
            source_code: "zoca_woocommerce",
            display_label: "WPML Localization",
            purpose: "Multilingual localized product URLs and alias mappings.",
            configuration_status: "configured",
            execution_activity: "idle",
            execution_health: "healthy",
            special_conditions: [],
            schedule_enabled: true,
            schedule_timezone: "Europe/Madrid",
            schedule_mode: "dependency_chained",
            schedule_summary:
              "Runs automatically after successful complete WooCommerce reconciliation.",
            next_scheduled_at: null,
            next_incremental_at: null,
            next_complete_reconciliation_at: null,
            depends_on_dataset_kind: "woocommerce_products",
            dependency_note:
              "Triggered atomically upon successful complete WooCommerce reconciliation.",
            last_attempted_at: "2026-12-04T08:03:43Z",
            last_attempted_status: "succeeded",
            last_succeeded_at: "2026-12-04T08:03:43Z",
            consecutive_failures: 0,
            last_error_code: null,
            last_error_summary: null,
            last_incremental_succeeded_at: null,
            last_complete_reconciliation_at: "2026-12-04T08:03:43Z",
            watermark_at: null,
            latest_product_observed_at: null,
            latest_product_observation_note: null,
            price_tax_basis: null,
            managed_history_start_date: null,
            last_requested_window: null,
            last_completed_window: null,
            max_observed_fact_date: null,
            derived_coverage_intervals: [],
            ads_campaign_coverage_intervals: [],
            ads_product_coverage_intervals: [],
            reporting_timezone: null,
            coverage_note: null,
            running_job: null,
            queued_job_count: 0,
            next_queued_job: null,
            supported_manual_modes: ["default"],
          },
          {
            dataset_kind: "gsc",
            target_code: "zoca-gsc",
            source_code: "zoca_woocommerce",
            display_label: "Google Search Console",
            purpose:
              "Daily organic search clicks, impressions, CTR, and position.",
            configuration_status: "configured",
            execution_activity: "running",
            execution_health: "failing",
            special_conditions: [],
            schedule_enabled: true,
            schedule_timezone: "Europe/Madrid",
            schedule_mode: "daily_rolling",
            schedule_summary:
              "Daily at 04:00 Europe/Madrid · rolling T-7..T-3 (America/Los_Angeles)",
            next_scheduled_at: "2026-12-05T03:00:00Z",
            next_incremental_at: null,
            next_complete_reconciliation_at: null,
            depends_on_dataset_kind: null,
            dependency_note: null,
            last_attempted_at: "2026-12-04T08:03:56Z",
            last_attempted_status: "failed",
            last_succeeded_at: "2026-12-03T14:47:40Z",
            consecutive_failures: 2,
            last_error_code: "upstream_timeout",
            last_error_summary: "GSC API timed out [REDACTED]",
            last_incremental_succeeded_at: null,
            last_complete_reconciliation_at: null,
            watermark_at: null,
            latest_product_observed_at: null,
            latest_product_observation_note: null,
            price_tax_basis: null,
            managed_history_start_date: "2026-08-31",
            last_requested_window: { start: "2026-11-26", end: "2026-11-30" },
            last_completed_window: { start: "2026-11-26", end: "2026-11-30" },
            max_observed_fact_date: "2026-11-30",
            derived_coverage_intervals: [
              { start: "2026-08-31", end: "2026-11-30" },
            ],
            ads_campaign_coverage_intervals: [],
            ads_product_coverage_intervals: [],
            reporting_timezone: "America/Los_Angeles",
            coverage_note:
              "Acquired date windows reflect successful API requests; empty responses do not confirm finalized zero-activity dates.",
            running_job: {
              job_id: 21,
              dataset_kind: "gsc",
              target_code: "zoca-gsc",
              source_code: "zoca_woocommerce",
              mode: "rolling",
              trigger_kind: "manual",
              triggered_by_principal_id: "zoca-ops-local",
              correlation_id: "req-21",
              status: "running",
              attempt: 2,
              max_attempts: 3,
              created_at: "2026-12-04T08:29:00Z",
              available_at: "2026-12-04T08:29:00Z",
              started_at: "2026-12-04T08:29:15Z",
              finished_at: null,
              duration_seconds: null,
              elapsed_seconds: "45.000",
              error_code: null,
              error_summary: null,
              native_run_refs: [],
              summary: {
                requested_date_start: "2026-11-26",
                requested_date_end: "2026-11-30",
                report_type: null,
                fetched_count: null,
                imported_count: null,
                created_count: null,
                updated_count: null,
                unchanged_count: null,
                deactivated_count: null,
                chained_job_ids: [],
                price_tax_basis: null,
              },
            },
            queued_job_count: 2,
            next_queued_job: {
              job_id: 22,
              dataset_kind: "gsc",
              target_code: "zoca-gsc",
              source_code: "zoca_woocommerce",
              mode: "gap_recovery",
              trigger_kind: "scheduled",
              triggered_by_principal_id: null,
              correlation_id: "sched-22",
              status: "queued",
              attempt: 0,
              max_attempts: 3,
              created_at: "2026-12-04T08:29:30Z",
              available_at: "2026-12-04T08:29:30Z",
              started_at: null,
              finished_at: null,
              duration_seconds: null,
              elapsed_seconds: null,
              error_code: null,
              error_summary: null,
              native_run_refs: [],
              summary: {
                requested_date_start: "2026-11-10",
                requested_date_end: "2026-11-12",
                report_type: null,
                fetched_count: null,
                imported_count: null,
                created_count: null,
                updated_count: null,
                unchanged_count: null,
                deactivated_count: null,
                chained_job_ids: [],
                price_tax_basis: null,
              },
            },
            supported_manual_modes: ["default"],
          },
          {
            dataset_kind: "ads",
            target_code: "zoca-ads",
            source_code: "zoca_woocommerce",
            display_label: "Google Ads Shopping",
            purpose: "Combined daily campaign and Shopping product analytics.",
            configuration_status: "configured",
            execution_activity: "idle",
            execution_health: "healthy",
            special_conditions: [],
            schedule_enabled: true,
            schedule_timezone: "Europe/Madrid",
            schedule_mode: "daily_rolling",
            schedule_summary:
              "Daily at 04:30 Europe/Madrid · rolling T-30..T-1 (Europe/Madrid), report=all",
            next_scheduled_at: "2026-12-05T03:30:00Z",
            next_incremental_at: null,
            next_complete_reconciliation_at: null,
            depends_on_dataset_kind: null,
            dependency_note: null,
            last_attempted_at: "2026-12-04T08:03:53Z",
            last_attempted_status: "succeeded",
            last_succeeded_at: "2026-12-04T08:03:53Z",
            consecutive_failures: 0,
            last_error_code: null,
            last_error_summary: null,
            last_incremental_succeeded_at: null,
            last_complete_reconciliation_at: null,
            watermark_at: null,
            latest_product_observed_at: null,
            latest_product_observation_note: null,
            price_tax_basis: null,
            managed_history_start_date: "2026-08-31",
            last_requested_window: { start: "2026-11-04", end: "2026-12-03" },
            last_completed_window: { start: "2026-11-04", end: "2026-12-03" },
            max_observed_fact_date: "2026-12-03",
            derived_coverage_intervals: [
              { start: "2026-08-31", end: "2026-12-03" },
            ],
            ads_campaign_coverage_intervals: [
              { start: "2026-08-31", end: "2026-12-03" },
            ],
            ads_product_coverage_intervals: [
              { start: "2026-08-31", end: "2026-12-03" },
            ],
            reporting_timezone: "Europe/Madrid",
            coverage_note:
              "Combined coverage reflects dates where both campaign and Shopping product snapshots succeeded.",
            running_job: null,
            queued_job_count: 0,
            next_queued_job: null,
            supported_manual_modes: ["default"],
          },
        ],
      },
    ],
    ...overrides,
  };
}

function makeSampleJob(): NonNullable<SyncTriggerResponse["job"]> {
  return {
    job_id: 20,
    dataset_kind: "woocommerce_products",
    target_code: "zoca_woocommerce",
    source_code: "zoca_woocommerce",
    mode: "incremental",
    trigger_kind: "scheduled",
    triggered_by_principal_id: null,
    correlation_id: "sched-20",
    status: "succeeded",
    attempt: 1,
    max_attempts: 3,
    created_at: "2026-12-04T08:03:56Z",
    available_at: "2026-12-04T08:03:56Z",
    started_at: "2026-12-04T08:03:56Z",
    finished_at: "2026-12-04T08:03:57Z",
    duration_seconds: "1.280",
    elapsed_seconds: "1.280",
    error_code: null,
    error_summary: null,
    native_run_refs: [
      { table: "ingestion_runs", run_id: 14, report_type: null },
    ],
    summary: {
      requested_date_start: null,
      requested_date_end: null,
      report_type: null,
      fetched_count: 4,
      imported_count: 4,
      created_count: 0,
      updated_count: 2,
      unchanged_count: 2,
      deactivated_count: null,
      chained_job_ids: [],
      price_tax_basis: null,
    },
  };
}

function makeJobsPage(): SyncJobHistoryPageResponse {
  return {
    total: 1,
    page: 1,
    page_size: 20,
    items: [makeSampleJob()],
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("Phase 3C.2 Data Sources workspace, polling, and cache invalidation", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    resetSyncInvalidationTracking();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("computes adaptive polling intervals and pauses when tab is hidden", () => {
    expect(
      computeSyncPollIntervalMs({
        isDataSourcesRoute: true,
        hasActiveJobs: true,
        isDocumentVisible: true,
      }),
    ).toBe(SYNC_POLL_INTERVALS_MS.dataSourcesActive);

    expect(
      computeSyncPollIntervalMs({
        isDataSourcesRoute: false,
        hasActiveJobs: true,
        isDocumentVisible: true,
      }),
    ).toBe(SYNC_POLL_INTERVALS_MS.otherRouteActive);

    expect(
      computeSyncPollIntervalMs({
        isDataSourcesRoute: true,
        hasActiveJobs: false,
        isDocumentVisible: true,
      }),
    ).toBe(SYNC_POLL_INTERVALS_MS.dataSourcesIdle);

    expect(
      computeSyncPollIntervalMs({
        isDataSourcesRoute: false,
        hasActiveJobs: false,
        isDocumentVisible: true,
      }),
    ).toBe(SYNC_POLL_INTERVALS_MS.otherRouteIdle);

    expect(
      computeSyncPollIntervalMs({
        isDataSourcesRoute: true,
        hasActiveJobs: true,
        isDocumentVisible: false,
      }),
    ).toBe(false);
  });

  it("invalidates only affected analytical query families and scopes by store/property", async () => {
    const qc = new QueryClient();
    const zocaGscKey = pipQueryKeys.channels.gsc("summary", {
      propertyCode: "zoca-gsc",
      dateFrom: "2026-11-01",
      dateTo: "2026-11-30",
    });
    const otherGscKey = pipQueryKeys.channels.gsc("summary", {
      propertyCode: "other-gsc",
      dateFrom: "2026-11-01",
      dateTo: "2026-11-30",
    });
    const zocaGa4Key = pipQueryKeys.channels.ga4("summary", {
      propertyCode: "zoca-ga4",
      dateFrom: "2026-11-01",
      dateTo: "2026-11-30",
    });
    qc.setQueryData(zocaGscKey, { clicks: 10 });
    qc.setQueryData(otherGscKey, { clicks: 20 });
    qc.setQueryData(zocaGa4Key, { revenue: 100 });

    await invalidateAnalyticalQueriesForDataset(qc, "gsc", {
      sourceCode: "zoca_woocommerce",
      targetCode: "zoca-gsc",
    });

    expect(qc.getQueryState(zocaGscKey)?.isInvalidated).toBe(true);
    expect(qc.getQueryState(otherGscKey)?.isInvalidated).toBe(false);
    expect(qc.getQueryState(zocaGa4Key)?.isInvalidated).toBe(false);

    const spy = vi.spyOn(qc, "invalidateQueries");
    await invalidateAnalyticalQueriesForDataset(qc, "woocommerce_metadata", {
      sourceCode: "zoca_woocommerce",
      targetCode: "zoca_woocommerce",
    });
    const metaKeys = spy.mock.calls.map((c) => JSON.stringify(c[0]?.queryKey));
    expect(metaKeys).toContain(JSON.stringify(pipQueryKeys.intelligence.all()));
    expect(metaKeys).toContain(
      JSON.stringify(pipQueryKeys.stewardship.sources()),
    );
    expect(metaKeys).not.toContain(JSON.stringify(["pip", "channels", "ads"]));
  });

  it("refreshes sync jobs on failure/retry transitions without invalidating analytical cache, and detects completions across remounts", async () => {
    let statusPayload = makeSyncStatus();
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/sync/status")) {
        return jsonResponse(statusPayload);
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    const qc = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const jobsKey = pipQueryKeys.sync.jobs({
      sourceCode: "zoca_woocommerce",
      page: 1,
      pageSize: 20,
    });
    const gscKey = pipQueryKeys.channels.gsc("summary", {
      propertyCode: "zoca-gsc",
      dateFrom: "2026-11-01",
      dateTo: "2026-11-30",
    });
    qc.setQueryData(jobsKey, makeJobsPage());
    qc.setQueryData(gscKey, { clicks: 10 });

    function Harness() {
      useSyncStatusPollingOwner({
        sourceCode: "zoca_woocommerce",
        isDataSourcesRoute: true,
      });
      return null;
    }

    const { unmount } = render(
      <QueryClientProvider client={qc}>
        <Harness />
      </QueryClientProvider>,
    );

    // Wait for initial status fetch AND effect to seed tracking maps
    await waitFor(() => {
      expect(
        qc.getQueryData(pipQueryKeys.sync.status("zoca_woocommerce")),
      ).toBeDefined();
    });
    expect(qc.getQueryState(jobsKey)?.isInvalidated).toBe(false);
    expect(qc.getQueryState(gscKey)?.isInvalidated).toBe(false);

    // 1. Failure/retry transition on GSC (no last_succeeded_at advance)
    const baseStores = makeSyncStatus().stores ?? [];
    statusPayload = makeSyncStatus({
      stores: baseStores.map((store) => ({
        ...store,
        datasets: (store.datasets ?? []).map((d) =>
          d.dataset_kind === "gsc"
            ? {
                ...d,
                consecutive_failures: d.consecutive_failures + 1,
                last_attempted_at: "2026-12-04T08:15:00Z",
                last_attempted_status: "failed",
                running_job: null,
              }
            : d,
        ),
      })),
    });
    await qc.invalidateQueries({
      queryKey: pipQueryKeys.sync.status("zoca_woocommerce"),
    });

    await waitFor(() => {
      expect(qc.getQueryState(jobsKey)?.isInvalidated).toBe(true);
    });
    expect(qc.getQueryState(gscKey)?.isInvalidated).toBe(false);

    // 2. Unmount, advance GSC last_succeeded_at while away, mark status stale, then remount
    unmount();
    qc.setQueryData(gscKey, { clicks: 10 });
    statusPayload = makeSyncStatus({
      stores: baseStores.map((store) => ({
        ...store,
        datasets: (store.datasets ?? []).map((d) =>
          d.dataset_kind === "gsc"
            ? {
                ...d,
                last_succeeded_at: "2026-12-04T08:20:00Z",
                last_attempted_at: "2026-12-04T08:20:00Z",
                last_attempted_status: "succeeded",
                consecutive_failures: 0,
                running_job: null,
              }
            : d,
        ),
      })),
    });
    await qc.invalidateQueries({
      queryKey: pipQueryKeys.sync.status("zoca_woocommerce"),
    });

    render(
      <QueryClientProvider client={qc}>
        <Harness />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(qc.getQueryState(gscKey)?.isInvalidated).toBe(true);
    });
  });

  it("renders GlobalSyncIndicator across all operational states", () => {
    const { rerender } = render(
      <AppShellProviders>
        <MemoryRouter>
          <GlobalSyncIndicator
            href="/data-sources"
            data={makeSyncStatus({ overall_status: "healthy" })}
            isLoading={false}
            isError={false}
          />
        </MemoryRouter>
      </AppShellProviders>,
    );
    expect(screen.getByTestId("global-sync-indicator")).toHaveAttribute(
      "aria-label",
      "Data Sources status: Sources OK",
    );

    rerender(
      <AppShellProviders>
        <MemoryRouter>
          <GlobalSyncIndicator
            href="/data-sources"
            data={makeSyncStatus({
              overall_status: "worker_unavailable",
              worker_runtime: {
                ...makeSyncStatus().worker_runtime,
                status: "gracefully_stopped",
              },
            })}
            isLoading={false}
            isError={false}
          />
        </MemoryRouter>
      </AppShellProviders>,
    );
    expect(screen.getByTestId("global-sync-indicator")).toHaveAttribute(
      "aria-label",
      "Data Sources status: Worker stopped",
    );

    rerender(
      <AppShellProviders>
        <MemoryRouter>
          <GlobalSyncIndicator
            href="/data-sources"
            data={makeSyncStatus({
              overall_status: "worker_unavailable",
              worker_runtime: {
                ...makeSyncStatus().worker_runtime,
                status: "stale",
              },
            })}
            isLoading={false}
            isError={false}
          />
        </MemoryRouter>
      </AppShellProviders>,
    );
    expect(screen.getByTestId("global-sync-indicator")).toHaveAttribute(
      "aria-label",
      "Data Sources status: Worker stale",
    );

    rerender(
      <AppShellProviders>
        <MemoryRouter>
          <GlobalSyncIndicator
            href="/data-sources"
            data={makeSyncStatus({
              overall_status: "worker_unavailable",
              worker_runtime: {
                ...makeSyncStatus().worker_runtime,
                status: "no_evidence",
              },
            })}
            isLoading={false}
            isError={false}
          />
        </MemoryRouter>
      </AppShellProviders>,
    );
    expect(screen.getByTestId("global-sync-indicator")).toHaveAttribute(
      "aria-label",
      "Data Sources status: Worker unconfirmed",
    );

    rerender(
      <AppShellProviders>
        <MemoryRouter>
          <GlobalSyncIndicator
            href="/data-sources"
            data={undefined}
            isLoading={false}
            isError={true}
          />
        </MemoryRouter>
      </AppShellProviders>,
    );
    expect(screen.getByTestId("global-sync-indicator")).toHaveAttribute(
      "aria-label",
      "Data Sources status: Sync status N/A",
    );
  });

  it("renders Data Sources workspace for authorized operator, sends X-PIP-Sync-Request, and handles Sync all & details", async () => {
    const fetchMock = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.includes("/api/v1/auth/me")) {
          return jsonResponse(LOCAL_DEV_AUTH_ME);
        }
        if (url.includes("/api/v1/health/live")) {
          return jsonResponse({ status: "ok" });
        }
        if (url.includes("/api/v1/health/ready")) {
          return jsonResponse({ status: "ok", database: "ok" });
        }
        if (url.includes("/api/v1/intelligence/context")) {
          return jsonResponse(makeContextPayload());
        }
        if (url.includes("/api/v1/sync/status")) {
          return jsonResponse(makeSyncStatus());
        }
        if (url.includes("/api/v1/sync/jobs")) {
          return jsonResponse(makeJobsPage());
        }
        if (url.includes("/api/v1/sync/trigger-all")) {
          const headers = new Headers(init?.headers);
          expect(headers.get("X-PIP-Sync-Request")).toBe("1");
          expect(headers.get("Content-Type")).toBe("application/json");
          const resp: SyncTriggerAllResponse = {
            accepted: true,
            source_code: "zoca_woocommerce",
            correlation_id: "req-sync-all-1",
            enqueued_count: 2,
            reused_count: 0,
            superseded_count: 0,
            satisfied_by_parent_count: 2,
            skipped_count: 0,
            execution_note: "Accepted for asynchronous worker execution.",
            items: [
              {
                accepted: true,
                dataset_kind: "woocommerce_products",
                target_code: "zoca_woocommerce",
                source_code: "zoca_woocommerce",
                outcome: "enqueued",
                job: makeSampleJob(),
                accepted_jobs: [makeSampleJob()],
                superseded_job_ids: [],
                parent_job_id: null,
                chained_note: "Metadata and WPML will chain atomically.",
                execution_note: "Queued.",
              },
              {
                accepted: true,
                dataset_kind: "wpml_localization",
                target_code: "zoca_woocommerce",
                source_code: "zoca_woocommerce",
                outcome: "satisfied_by_parent",
                job: null,
                accepted_jobs: [],
                superseded_job_ids: [],
                parent_job_id: 20,
                chained_note: "Chained after parent #20.",
                execution_note: "Satisfied via parent.",
              },
            ],
          };
          return jsonResponse(resp, 202);
        }
        if (url.includes("/api/v1/sync/trigger")) {
          const headers = new Headers(init?.headers);
          expect(headers.get("X-PIP-Sync-Request")).toBe("1");
          const resp: SyncTriggerResponse = {
            accepted: true,
            dataset_kind: "woocommerce_products",
            target_code: "zoca_woocommerce",
            source_code: "zoca_woocommerce",
            outcome: "enqueued",
            job: makeSampleJob(),
            accepted_jobs: [makeSampleJob()],
            superseded_job_ids: [],
            parent_job_id: null,
            chained_note: null,
            execution_note: "Accepted for asynchronous worker execution.",
          };
          return jsonResponse(resp, 202);
        }
        return jsonResponse({});
      },
    );
    vi.stubGlobal("fetch", fetchMock);

    render(
      <AppShellProviders>
        <MemoryRouter initialEntries={["/data-sources"]}>
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    // Wait for Data Sources workspace to render
    await waitFor(() => {
      expect(screen.getByTestId("sync-overview-bar")).toBeInTheDocument();
    });

    // Prior unresolved failure on GSC stays visible even while job #21 is running + 2 queued
    const gscCard = screen.getByTestId("sync-dataset-card-gsc");
    expect(within(gscCard).getByText("Failing")).toBeInTheDocument();
    expect(within(gscCard).getByText("Running")).toBeInTheDocument();
    expect(within(gscCard).getByText(/2 queued jobs/i)).toBeInTheDocument();
    expect(
      within(gscCard).getByText(
        /empty responses do not confirm finalized zero-activity/i,
      ),
    ).toBeInTheDocument();

    // Ordinary Sync now sends POST immediately without modal
    fireEvent.click(screen.getByTestId("sync-now-woocommerce_products"));
    await waitFor(() => {
      expect(
        screen.getByText(/Queued for execution \(#20\)/i),
      ).toBeInTheDocument();
    });

    // Sync all opens confirmation modal and renders mixed outcome including satisfied_by_parent
    fireEvent.click(screen.getByTestId("sync-all-button"));
    await waitFor(() => {
      expect(screen.getByTestId("confirm-sync-all-button")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByTestId("confirm-sync-all-button"));
    await waitFor(() => {
      const banner = screen.getByTestId("sync-all-feedback");
      expect(banner).toBeInTheDocument();
      expect(
        within(banner).getByText(
          /Satisfied via parent catalogue job \(Parent #20\)/i,
        ),
      ).toBeInTheDocument();
    });
  });

  it("hides manual sync controls for read-only analysts (can_trigger_sync=false)", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/auth/me")) {
        return jsonResponse(LOCAL_DEV_AUTH_ME);
      }
      if (url.includes("/api/v1/health/live"))
        return jsonResponse({ status: "ok" });
      if (url.includes("/api/v1/health/ready"))
        return jsonResponse({ status: "ok", database: "ok" });
      if (url.includes("/api/v1/intelligence/context"))
        return jsonResponse(makeContextPayload());
      if (url.includes("/api/v1/sync/status")) {
        return jsonResponse(
          makeSyncStatus({
            can_trigger_sync: false,
            overall_status: "worker_unavailable",
            worker_runtime: {
              ...makeSyncStatus().worker_runtime,
              status: "gracefully_stopped",
            },
          }),
        );
      }
      if (url.includes("/api/v1/sync/jobs"))
        return jsonResponse(makeJobsPage());
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <AppShellProviders>
        <MemoryRouter initialEntries={["/data-sources"]}>
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("sync-overview-bar")).toBeInTheDocument();
    });

    expect(screen.queryByTestId("sync-all-button")).not.toBeInTheDocument();
    expect(
      screen.queryByTestId("sync-now-woocommerce_products"),
    ).not.toBeInTheDocument();
    expect(
      screen.getByText(/Background worker unavailable/i),
    ).toBeInTheDocument();
  });
});
