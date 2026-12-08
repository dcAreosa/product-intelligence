import { LOCAL_DEV_AUTH_ME } from "./authFixtures";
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
  AnalyticalQuality,
  ComparisonPeriodSlice,
  MetricRegistryEntry,
} from "../api/intelligence";
import { deriveStoreCapabilities } from "../domain/capabilities";
import {
  buildDayAlignedPeriodSeries,
  evaluateComparisonSliceMetric,
  formatComparisonDeltaCell,
  selectContextualCoreMetricIds,
} from "../domain/comparisonPresentation";
import { createPipQueryClient } from "../query/queryPolicies";
import { PipRoutes } from "../routing/appRoutes";

function jsonResponse(payload: unknown, status = 200) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const REGISTRY_SUBSET: MetricRegistryEntry[] = [
  {
    metric_id: "woo_price",
    source_system: "woocommerce",
    display_name: "Snapshot Price",
    unit: "currency",
    aggregation_kind: "point_in_time",
    zero_vs_missing_rule: "Snapshot",
    notes: "Latest imported WooCommerce price.",
  },
  {
    metric_id: "woo_stock_status",
    source_system: "woocommerce",
    display_name: "Stock Status",
    unit: "raw",
    aggregation_kind: "point_in_time",
    zero_vs_missing_rule: "Snapshot",
    notes: "Latest imported stock status.",
  },
  {
    metric_id: "gsc_clicks",
    source_system: "gsc",
    display_name: "Organic Clicks",
    unit: "count",
    aggregation_kind: "additive",
    zero_vs_missing_rule: "Null is not zero",
    notes: "GSC page clicks.",
  },
  {
    metric_id: "gsc_avg_position",
    source_system: "gsc",
    display_name: "Organic Avg Position",
    unit: "position",
    aggregation_kind: "weighted_average",
    zero_vs_missing_rule: "Null is not zero",
    notes: "Lower rank is better.",
  },
  {
    metric_id: "ga4_items_viewed",
    source_system: "ga4",
    display_name: "GA4 Items Viewed",
    unit: "count",
    aggregation_kind: "additive",
    zero_vs_missing_rule: "Null is not zero",
    notes: "GA4 item views.",
  },
  {
    metric_id: "ga4_item_revenue",
    source_system: "ga4",
    display_name: "GA4 Item Revenue",
    unit: "currency",
    aggregation_kind: "additive",
    zero_vs_missing_rule: "Null is not zero",
    notes: "Event-based GA4 revenue.",
  },
  {
    metric_id: "ads_cost",
    source_system: "google_ads",
    display_name: "Google Ads Spend",
    unit: "currency",
    aggregation_kind: "additive",
    zero_vs_missing_rule: "Null is not zero",
    notes: "Shopping SKU spend.",
  },
  {
    metric_id: "ads_roas",
    source_system: "google_ads",
    display_name: "Google Ads ROAS",
    unit: "roas",
    aggregation_kind: "ratio",
    zero_vs_missing_rule: "Null is not zero",
    notes: "Attributed conv value / cost.",
  },
];

const CONTEXT_EU = {
  sources: [
    {
      code: "demo_store_eu",
      name: "Demo Refurbished Hardware EU (Synthetic)",
      source_type: "woocommerce",
      product_count: 8,
      last_import_at: "2026-11-23T09:00:00Z",
    },
  ],
  gsc_properties: [
    {
      property_code: "demo-gsc-eu",
      display_name: "Demo EU GSC",
      source_kind: "synthetic",
      eligible_source_codes: ["demo_store_eu"],
    },
  ],
  ga4_properties: [
    {
      property_code: "demo-ga4-eu",
      display_name: "Demo EU GA4 (EUR)",
      source_kind: "synthetic",
      eligible_source_codes: ["demo_store_eu"],
      currency_code: "EUR",
      lifecycle_status: "active",
      is_preferred: true,
    },
  ],
  ads_accounts: [
    {
      property_code: "demo-ads-eu",
      display_name: "Demo EU Ads (EUR)",
      source_kind: "synthetic",
      eligible_source_codes: ["demo_store_eu"],
      currency_code: "EUR",
      lifecycle_status: "active",
      is_preferred: true,
    },
  ],
  categories: ["Refurbished Laptops"],
  category_options: [
    {
      external_category_id: "cat-eu-laptops",
      name: "Refurbished Laptops",
      slug: "refurbished-laptops",
      product_count: 2,
      is_authoritative_id: true,
    },
  ],
};

const WINDOW_COVERAGE = {
  requested_from: "2026-11-01",
  requested_to: "2026-11-28",
  requested_days: 28,
  gsc: {
    source_system: "gsc",
    property_code: "demo-gsc-eu",
    time_zone: "America/Los_Angeles",
    requested_from: "2026-11-01",
    requested_to: "2026-11-28",
    requested_days: 28,
    imported_min_date: "2026-11-10",
    imported_max_date: "2026-11-11",
    covered_from: "2026-11-10",
    covered_to: "2026-11-11",
    covered_days: 2,
    uncovered_days: 26,
    warning: "Partial GSC window coverage.",
  },
  ga4: {
    source_system: "ga4",
    property_code: "demo-ga4-eu",
    time_zone: "Europe/Madrid",
    requested_from: "2026-11-01",
    requested_to: "2026-11-28",
    requested_days: 28,
    imported_min_date: "2026-11-10",
    imported_max_date: "2026-11-10",
    covered_from: "2026-11-10",
    covered_to: "2026-11-10",
    covered_days: 1,
    uncovered_days: 27,
    warning: "Partial GA4 window coverage.",
  },
  ads: {
    source_system: "google_ads",
    property_code: "demo-ads-eu",
    time_zone: "Europe/Madrid",
    requested_from: "2026-11-01",
    requested_to: "2026-11-28",
    requested_days: 28,
    imported_min_date: "2026-11-10",
    imported_max_date: "2026-11-10",
    covered_from: "2026-11-10",
    covered_to: "2026-11-10",
    covered_days: 1,
    uncovered_days: 27,
    warning: null,
  },
  overlap_from: "2026-11-10",
  overlap_to: "2026-11-10",
  overlap_days: 1,
  timezone_notes: [],
  warnings: [],
};

const QUALITY: AnalyticalQuality = {
  freshness: {
    catalog_last_import_at: "2026-11-23T09:00:00Z",
    catalog_latest_source_modified_at: "2026-11-23T09:00:00Z",
    catalog_last_run_mode: "fixture",
    localization_snapshot_id: "demo-wpml-2026-11-22",
    localization_snapshot_mode: "complete",
    localization_last_sync_at: "2026-11-23T09:00:00Z",
    gsc_last_import_at: "2026-11-23T09:00:00Z",
    gsc_latest_data_date: "2026-11-11",
    ga4_last_import_at: "2026-11-23T09:00:00Z",
    ga4_latest_data_date: "2026-11-10",
    is_historical_commercial_context: true,
    freshness_note: "Historical commercial snapshot.",
    ads_last_import_at: "2026-11-23T09:00:00Z",
    ads_latest_data_date: "2026-11-10",
  },
  completeness: {
    catalog_complete_scan: true,
    localization_primary_validated: 2,
    gsc_pagination_complete: true,
    gsc_data_state: "final",
    ga4_data_loss_from_other_row: false,
    ga4_subject_to_thresholding: false,
    ga4_has_sampling: false,
    ga4_truncation_reasons: [],
  },
  identity_coverage: {
    gsc_matched_click_share: 1,
    gsc_matched_impression_share: 1,
    gsc_ambiguous_url_count: 0,
    gsc_unmatched_product_url_count: 0,
    gsc_fallback_only_language_count: 0,
    ga4_view_coverage: 1,
    ga4_cart_coverage: 1,
    ga4_purchase_coverage: 1,
    ga4_revenue_coverage: 1,
    ga4_ambiguous_item_count: 0,
    ga4_unmatched_item_count: 0,
  },
  ambiguous_identities_present: false,
  ambiguous_identity_notes: [],
  ga4_purchase_tracking_observed: true,
  ga4_property_id: "999100001",
  ga4_lifecycle_status: "active",
  currency_compatible: true,
  ads_currency_compatible: true,
  catalog_currency: "EUR",
  ga4_currency: "EUR",
  ads_currency: "EUR",
  grain_limitations: [],
  insufficient_evidence_reasons: [],
  warnings: [],
};

const AVAIL_OK = {
  state: "matched_available" as const,
  source_kind: "synthetic",
  property_code: "demo",
  last_import_at: "2026-11-23T09:00:00Z",
  last_import_status: "succeeded",
  latest_data_date: "2026-11-10",
  note: "Matched.",
};

describe("comparisonPresentation domain helpers", () => {
  it("adapts contextual core KPIs to store capabilities (catalog-only excludes telemetry)", () => {
    const multiCap = deriveStoreCapabilities({
      context: CONTEXT_EU,
      requestedSourceCode: "demo_store_eu",
      isLoading: false,
    });
    const coreMulti = selectContextualCoreMetricIds(REGISTRY_SUBSET, multiCap);
    expect(coreMulti).toContain("woo_price");
    expect(coreMulti).toContain("gsc_clicks");
    expect(coreMulti).toContain("ga4_item_revenue");
    expect(coreMulti).toContain("ads_roas");

    const catalogOnlyCap = deriveStoreCapabilities({
      context: {
        ...CONTEXT_EU,
        gsc_properties: [],
        ga4_properties: [],
        ads_accounts: [],
      },
      requestedSourceCode: "demo_store_eu",
      isLoading: false,
    });
    const coreCat = selectContextualCoreMetricIds(
      REGISTRY_SUBSET,
      catalogOnlyCap,
    );
    expect(coreCat).toEqual(["woo_price", "woo_stock_status"]);
  });

  it("fails closed on non-null incompatible monetary values and preserves ambiguity precedence", () => {
    const slice: ComparisonPeriodSlice = {
      date_from: "2026-11-01",
      date_to: "2026-11-28",
      metrics: {
        ga4_item_revenue: "888.88",
        ads_cost: "77.77",
        gsc_clicks: 0,
      },
      gsc_availability: AVAIL_OK,
      ga4_availability: AVAIL_OK,
      ads_availability: AVAIL_OK,
      gsc_daily_trend: [],
      ga4_daily_trend: [],
      ads_daily_trend: [],
      ambiguous_sku_withheld: false,
      ambiguous_note: null,
      ads_ambiguous_sku_withheld: false,
      ads_ambiguous_note: null,
      insufficient_evidence_reasons: [],
    };

    const mismatchQuality: AnalyticalQuality = {
      ...QUALITY,
      currency_compatible: false,
      ga4_currency: "USD",
      ads_currency_compatible: false,
      ads_currency: "USD",
    };

    const ga4RevDef = REGISTRY_SUBSET.find(
      (d) => d.metric_id === "ga4_item_revenue",
    );
    const adsCostDef = REGISTRY_SUBSET.find((d) => d.metric_id === "ads_cost");
    const gscClicksDef = REGISTRY_SUBSET.find(
      (d) => d.metric_id === "gsc_clicks",
    );
    expect(ga4RevDef && adsCostDef && gscClicksDef).toBeTruthy();
    if (!ga4RevDef || !adsCostDef || !gscClicksDef) return;

    const ga4Eval = evaluateComparisonSliceMetric({
      def: ga4RevDef,
      slice,
      catalogCurrency: "EUR",
      quality: mismatchQuality,
    });
    expect(ga4Eval.status).toBe("withheld");
    expect(ga4Eval.displayValue).toBeNull();

    const adsEval = evaluateComparisonSliceMetric({
      def: adsCostDef,
      slice,
      catalogCurrency: "EUR",
      quality: mismatchQuality,
    });
    expect(adsEval.status).toBe("withheld");
    expect(adsEval.displayValue).toBeNull();

    const zeroEval = evaluateComparisonSliceMetric({
      def: gscClicksDef,
      slice,
      catalogCurrency: "EUR",
      quality: QUALITY,
    });
    expect(zeroEval.status).toBe("observed_zero");
  });

  it("formats backend deltas honestly and aligns Day 1..N period series without fabricating zeroes", () => {
    const wooPriceDef = REGISTRY_SUBSET[0];
    expect(wooPriceDef).toBeDefined();
    if (!wooPriceDef) return;

    const incompatible = formatComparisonDeltaCell(
      {
        metric_id: "woo_price",
        baseline_value: "399.00",
        target_value: "399.00",
        absolute_change: null,
        relative_change: null,
        comparable: false,
        non_comparable_reason: "Point-in-time snapshot.",
      },
      wooPriceDef,
      "EUR",
    );
    expect(incompatible.comparable).toBe(false);
    expect(incompatible.text).toBe("Not comparable");

    const aligned = buildDayAlignedPeriodSeries({
      currentDateFrom: "2026-11-10",
      currentDateTo: "2026-11-12",
      previousDateFrom: "2026-11-07",
      previousDateTo: "2026-11-09",
      currentPoints: [{ date: "2026-11-10", value: 65 }],
      previousPoints: [{ date: "2026-11-08", value: 40 }],
    });
    expect(aligned).toHaveLength(3);
    expect(aligned[0]?.currentValue).toBe(65);
    expect(aligned[0]?.previousValue).toBeNull();
    expect(aligned[1]?.currentValue).toBeNull();
    expect(aligned[1]?.previousValue).toBe(40);
    expect(aligned[2]?.currentValue).toBeNull();
    expect(aligned[2]?.previousValue).toBeNull();
  });
});

describe("Phase 8B.3 Compare & Cohort Workspace integration", () => {
  const fetchSpy = vi.fn<typeof fetch>();

  beforeEach(() => {
    fetchSpy.mockReset();
    vi.stubGlobal("fetch", fetchSpy);
    fetchSpy.mockImplementation(async (input) => {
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
        return jsonResponse(CONTEXT_EU);
      }
      if (url.includes("/api/v1/intelligence/products/1?")) {
        return jsonResponse({
          canonical_product_id: 1,
          canonical_title: "Demo Pro Workstation 14",
          canonical_slug: "demo-pro-14",
          selected_source_code: "demo_store_eu",
          selected_member: {
            source_product_id: 1,
            source_code: "demo_store_eu",
            source_name: "Demo EU",
            external_id: "9001",
            sku: "DEMO-PRO-001",
            title: "Demo Pro Workstation 14",
            category_name: "Refurbished Laptops",
            status: "publish",
            stock_status: "instock",
            stock_quantity: 14,
            price_amount: "399.00",
            regular_price_amount: "399.00",
            sale_price_amount: null,
            currency: "EUR",
            language_code: "es",
            permalink: null,
            is_active: true,
            last_seen_at: "2026-11-23T09:00:00Z",
            source_modified_at: "2026-11-23T09:00:00Z",
          },
          confirmed_members: [],
          localized_urls: [],
          catalog_last_import_at: "2026-11-23T09:00:00Z",
          catalog_freshness_note: "Snapshot.",
          categories: ["Refurbished Laptops"],
          category_options: [
            {
              external_category_id: "cat-eu-laptops",
              name: "Refurbished Laptops",
              slug: "refurbished-laptops",
              product_count: 2,
              is_authoritative_id: true,
            },
          ],
        });
      }
      if (url.includes("/api/v1/intelligence/products?")) {
        return jsonResponse({
          items: [
            {
              canonical_product_id: 1,
              canonical_title: "Demo Pro Workstation 14",
              canonical_slug: "demo-pro-14",
              confirmed_member_count: 1,
              source_product_id: 1,
              source_code: "demo_store_eu",
              source_name: "Demo EU",
              external_id: "9001",
              sku: "DEMO-PRO-001",
              category_name: "Refurbished Laptops",
              status: "publish",
              stock_status: "instock",
              stock_quantity: 14,
              price_amount: "399.00",
              currency: "EUR",
              permalink: null,
              last_seen_at: "2026-11-23T09:00:00Z",
              source_modified_at: "2026-11-23T09:00:00Z",
              gsc_clicks: 90,
              gsc_impressions: 1800,
              gsc_ctr: 0.05,
              gsc_avg_position: 4.7,
              gsc_availability: "matched_available",
              ga4_items_viewed: 420,
              ga4_items_purchased: 6,
              ga4_item_revenue: "2394.00",
              ga4_source_kind: "synthetic",
              ga4_availability: "matched_available",
              ads_cost: "45.000000",
              ads_roas: 8.8667,
              ads_availability: "matched_available",
            },
          ],
          total: 1,
          page: 1,
          page_size: 10,
          total_pages: 1,
          source_code: "demo_store_eu",
          gsc_availability: AVAIL_OK,
          ga4_availability: AVAIL_OK,
          ads_availability: AVAIL_OK,
          quality: QUALITY,
        });
      }
      if (url.includes("/api/v1/intelligence/comparisons/cohort")) {
        return jsonResponse({
          source_code: "demo_store_eu",
          gsc_property_code: "demo-gsc-eu",
          ga4_property_code: "demo-ga4-eu",
          ads_account_code: "demo-ads-eu",
          date_from: "2026-11-01",
          date_to: "2026-11-28",
          selected_metric_ids: ["woo_price", "gsc_clicks"],
          metric_definitions: REGISTRY_SUBSET,
          target: {
            canonical_product_id: 1,
            canonical_title: "Demo Pro Workstation 14",
            canonical_slug: "demo-pro-14",
            confirmed_member_count: 1,
            source_product_id: 1,
            source_code: "demo_store_eu",
            source_name: "Demo EU",
            scope_kind: "source_product",
            external_id: "9001",
            sku: "DEMO-PRO-001",
            category_name: "Refurbished Laptops",
            status: "publish",
            stock_status: "instock",
            stock_quantity: 14,
            price_amount: "399.00",
            regular_price_amount: "399.00",
            sale_price_amount: null,
            currency: "EUR",
            permalink: null,
            source_modified_at: "2026-11-23T09:00:00Z",
            last_seen_at: "2026-11-23T09:00:00Z",
            localized_url_count: 1,
            genuine_translation_languages: ["es"],
            fallback_only_languages: [],
            current: {
              date_from: "2026-11-01",
              date_to: "2026-11-28",
              metrics: { woo_price: "399.00", gsc_clicks: 90 },
              gsc_availability: AVAIL_OK,
              ga4_availability: AVAIL_OK,
              gsc_daily_trend: [],
              ga4_daily_trend: [],
              ambiguous_sku_withheld: false,
              ambiguous_note: null,
              insufficient_evidence_reasons: [],
            },
            period_deltas: [],
            reference_deltas: [],
          },
          cohort_selection: {
            cohort_type: "same_category",
            selected_category: "Refurbished Laptops",
            selected_external_category_id: "cat-eu-laptops",
            selected_category_slug: "refurbished-laptops",
            selected_category_is_authoritative_id: true,
            target_available_categories: ["Refurbished Laptops"],
            applied_filters: {},
            exclude_target: true,
            target_excluded: true,
            eligible_before_exclusion_count: 8,
            eligible_cohort_size: 7,
            canonical_deduplicated_members_removed: 0,
            currency: "EUR",
          },
          cohort_aggregates: {
            gsc_clicks: 40,
            gsc_impressions: 950,
            gsc_ctr: 0.042,
            gsc_avg_position: 7.5,
            gsc_observed_products: 1,
            ga4_items_viewed: 180,
            ga4_items_added_to_cart: 20,
            ga4_items_purchased: 4,
            ga4_item_revenue: "996.00",
            ga4_currency_code: "EUR",
            ga4_observed_products: 1,
            ga4_ambiguous_withheld_products: 2,
            stock_status_counts: { instock: 6, outofstock: 1 },
          },
          distributions: [
            {
              metric_id: "woo_price",
              display_name: "Snapshot Price",
              source_system: "woocommerce",
              unit: "currency",
              aggregation_kind: "point_in_time",
              eligible_count: 7,
              observed_count: 7,
              missing_or_unmatched_count: 0,
              ambiguous_withheld_count: 0,
              min_value: "89.00",
              q25_value: "134.00",
              median_value: "149.00",
              q75_value: "224.00",
              max_value: "599.00",
              cohort_aggregate_value: null,
              target_value: "399.00",
              target_percentile_rank: 85.71,
              difference_from_median: {
                metric_id: "woo_price",
                baseline_value: "149.00",
                target_value: "399.00",
                absolute_change: "250.00",
                relative_change: 1.6778,
                comparable: true,
              },
              insufficient_evidence: false,
              percentile_method: "type_7_mid_rank",
            },
            {
              metric_id: "gsc_clicks",
              display_name: "Organic Clicks",
              source_system: "gsc",
              unit: "count",
              aggregation_kind: "additive",
              eligible_count: 7,
              observed_count: 1,
              missing_or_unmatched_count: 6,
              ambiguous_withheld_count: 0,
              min_value: 40,
              q25_value: 40,
              median_value: 40,
              q75_value: 40,
              max_value: 40,
              cohort_aggregate_value: 40,
              target_value: 90,
              target_percentile_rank: 100.0,
              difference_from_median: null,
              insufficient_evidence: true,
              insufficient_evidence_reason:
                "Small observed cohort (n=1 < 3 observed products); percentiles and spread have limited stability.",
              percentile_method: "type_7_mid_rank",
            },
          ],
          gsc_availability: AVAIL_OK,
          ga4_availability: AVAIL_OK,
          ads_availability: AVAIL_OK,
          window_coverage: WINDOW_COVERAGE,
          quality: QUALITY,
          insufficient_evidence_reasons: [
            "Small or zero observed peer sample (< 3 observed products).",
          ],
          percentile_convention_note:
            "Quartiles/median use Type 7 linear interpolation.",
        });
      }
      return jsonResponse({ detail: "Not found" }, 404);
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("renders Cohort Benchmark with real Type-7 quartiles for n>=3 and withholds fabricated percentiles for n<3", async () => {
    render(
      <AppShellProviders queryClient={createPipQueryClient()}>
        <MemoryRouter
          initialEntries={[
            "/compare?mode=cohort&store=demo_store_eu&from=2026-11-01&to=2026-11-28&target=1",
          ]}
        >
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    const tableRegion = await screen.findByRole("region", {
      name: "Cohort benchmark distribution table",
    });

    // woo_price (7/7 observed): shows P85.7 and Type-7 quartile range bar
    expect(within(tableRegion).getByText("P85.7")).toBeInTheDocument();
    expect(within(tableRegion).getByText("7 / 7")).toBeInTheDocument();
    expect(
      within(tableRegion).getByRole("img", {
        name: /Snapshot Price Type-7 quartile range/i,
      }),
    ).toBeInTheDocument();

    // gsc_clicks (1/7 observed < 3): withholds fabricated P100.0 and renders Insufficient pill
    expect(within(tableRegion).queryByText("P100.0")).not.toBeInTheDocument();
    expect(
      within(tableRegion).getByRole("button", {
        name: /Inspect why Cohort Organic Clicks is Insufficient/i,
      }),
    ).toBeInTheDocument();
  });

  it("allows selecting products via Products checkboxes and reveals the Comparison Selection Tray", async () => {
    render(
      <AppShellProviders queryClient={createPipQueryClient()}>
        <MemoryRouter
          initialEntries={[
            "/products?store=demo_store_eu&from=2026-11-01&to=2026-11-28",
          ]}
        >
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    const checkboxes = await screen.findAllByRole("checkbox", {
      name: /Select Demo Pro Workstation 14 for comparison/i,
    });
    const firstBox = checkboxes[0];
    expect(firstBox).toBeDefined();
    if (firstBox) {
      fireEvent.click(firstBox);
    }

    await waitFor(() => {
      expect(
        screen.getByRole("region", { name: "Comparison selection tray" }),
      ).toBeInTheDocument();
    });
    expect(screen.getByText("1 / 5 selected")).toBeInTheDocument();
  });

  it("handles asymmetric current vs previous period quality consistently across table and chart (A1)", async () => {
    fetchSpy.mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/auth/me")) {
        return jsonResponse(LOCAL_DEV_AUTH_ME);
      }
      if (url.includes("/api/v1/health/live"))
        return jsonResponse({ status: "ok" });
      if (url.includes("/api/v1/health/ready"))
        return jsonResponse({ status: "ready", database: "ok" });
      if (url.includes("/api/v1/intelligence/context"))
        return jsonResponse(CONTEXT_EU);
      if (url.includes("/api/v1/intelligence/comparisons/periods")) {
        return jsonResponse({
          source_code: "demo_store_eu",
          current_date_from: "2026-11-10",
          current_date_to: "2026-11-11",
          previous_date_from: "2026-11-08",
          previous_date_to: "2026-11-09",
          period_days: 2,
          metric_definitions: REGISTRY_SUBSET.filter(
            (d) =>
              d.metric_id === "woo_price" || d.metric_id === "ga4_item_revenue",
          ),
          products: [
            {
              canonical_product_id: 1,
              source_product_id: 1,
              scope_kind: "source_product",
              source_code: "demo_store_eu",
              external_id: "9001",
              sku: "DEMO-PRO-001",
              canonical_title: "Demo Pro Workstation 14",
              currency: "EUR",
              current: {
                date_from: "2026-11-10",
                date_to: "2026-11-11",
                metrics: {
                  woo_price: "399.00",
                  ga4_item_revenue: "2394.00",
                },
                gsc_availability: AVAIL_OK,
                ga4_availability: AVAIL_OK,
                ads_availability: AVAIL_OK,
                gsc_daily_trend: [],
                ga4_daily_trend: [
                  {
                    report_date: "2026-11-10",
                    items_viewed: 100,
                    items_added_to_cart: 10,
                    items_purchased: 6,
                    item_revenue: "2394.00",
                  },
                ],
                ads_daily_trend: [],
                ambiguous_sku_withheld: false,
                ambiguous_note: null,
                ads_ambiguous_sku_withheld: false,
                ads_ambiguous_note: null,
                insufficient_evidence_reasons: [],
              },
              previous: {
                date_from: "2026-11-08",
                date_to: "2026-11-09",
                metrics: {
                  woo_price: "399.00",
                  ga4_item_revenue: "1500.00",
                },
                gsc_availability: AVAIL_OK,
                ga4_availability: AVAIL_OK,
                ads_availability: AVAIL_OK,
                gsc_daily_trend: [],
                ga4_daily_trend: [
                  {
                    report_date: "2026-11-08",
                    items_viewed: 80,
                    items_added_to_cart: 8,
                    items_purchased: 4,
                    item_revenue: "1500.00",
                  },
                ],
                ads_daily_trend: [],
                ambiguous_sku_withheld: false,
                ambiguous_note: null,
                ads_ambiguous_sku_withheld: false,
                ads_ambiguous_note: null,
                insufficient_evidence_reasons: [],
              },
              deltas: [
                {
                  metric_id: "ga4_item_revenue",
                  baseline_value: "1500.00",
                  target_value: "2394.00",
                  absolute_change: "894.00",
                  relative_change: 0.596,
                  comparable: true,
                  non_comparable_reason: null,
                },
              ],
            },
          ],
          current_window_coverage: WINDOW_COVERAGE,
          previous_window_coverage: WINDOW_COVERAGE,
          current_quality: {
            ...QUALITY,
            currency_compatible: true,
            ga4_currency: "EUR",
          },
          previous_quality: {
            ...QUALITY,
            currency_compatible: false,
            ga4_currency: "USD",
          },
        });
      }
      return jsonResponse({ detail: "Not found" }, 404);
    });

    render(
      <AppShellProviders queryClient={createPipQueryClient()}>
        <MemoryRouter
          initialEntries={[
            "/compare?mode=periods&store=demo_store_eu&from=2026-11-10&to=2026-11-11&target=1",
          ]}
        >
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    const periodTable = await screen.findByRole("region", {
      name: "Reporting period comparison table",
    });

    // Current GA4 revenue is observed (EUR); Previous GA4 revenue is withheld (USD mismatch);
    // Delta fails closed to Not comparable.
    expect(within(periodTable).getByText("2,394.00 EUR")).toBeInTheDocument();
    expect(
      within(periodTable).queryByText("1,500.00 EUR"),
    ).not.toBeInTheDocument();
    expect(
      within(periodTable).getByRole("button", {
        name: /Inspect why Previous GA4 Item Revenue is Withheld/i,
      }),
    ).toBeInTheDocument();
    expect(
      within(periodTable).getByRole("button", {
        name: /Inspect why GA4 Item Revenue Period Delta is Not comparable/i,
      }),
    ).toBeInTheDocument();

    // Chart data table applies the exact same asymmetric period quality rule
    const chartRegion = await screen.findByRole(
      "region",
      {
        name: "Period comparison Day 1 to N trend chart",
      },
      { timeout: 5000 },
    );
    expect(
      within(chartRegion).getByText(/Previous period series omitted/i),
    ).toBeInTheDocument();
    fireEvent.click(
      within(chartRegion).getByRole("button", { name: "Show Data Table" }),
    );
    const dataTable = within(chartRegion).getByRole("region", {
      name: "Period overlay daily data table",
    });
    expect(within(dataTable).getByText("2,394.00 EUR")).toBeInTheDocument();
    expect(
      within(dataTable).queryByText("1,500.00 USD"),
    ).not.toBeInTheDocument();
    expect(
      within(dataTable).queryByText("1500.00 EUR"),
    ).not.toBeInTheDocument();
  });

  it("blocks invalid sourceProductId against the actual comparison target even when both target and ids exist (A2)", async () => {
    let detailRequestedUrl = "";
    let comparisonPosts = 0;

    fetchSpy.mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/auth/me")) {
        return jsonResponse(LOCAL_DEV_AUTH_ME);
      }
      if (url.includes("/api/v1/health/live"))
        return jsonResponse({ status: "ok" });
      if (url.includes("/api/v1/health/ready"))
        return jsonResponse({ status: "ready", database: "ok" });
      if (url.includes("/api/v1/intelligence/context"))
        return jsonResponse(CONTEXT_EU);
      if (url.includes("/api/v1/intelligence/products/2")) {
        detailRequestedUrl = url;
        return jsonResponse({
          canonical_product_id: 2,
          canonical_title: "Demo Ultrabook 13",
          sku: "DEMO-PRO-002",
          categories: ["Refurbished Laptops"],
          category_options: [
            {
              external_category_id: "cat-eu-laptops",
              name: "Refurbished Laptops",
              slug: "refurbished-laptops",
              parent_external_id: null,
            },
          ],
          confirmed_members: [
            {
              source_product_id: 20,
              source_code: "demo_store_eu",
              external_id: "9002",
              title: "Demo Ultrabook 13",
              sku: "DEMO-PRO-002",
              status: "publish",
              price_amount: "249.00",
              currency: "EUR",
              stock_status: "instock",
              stock_quantity: 9,
              permalink: "https://eu.example/p/9002",
            },
            {
              source_product_id: 999,
              source_code: "demo_store_us",
              external_id: "9902",
              title: "Demo Ultrabook 13 US",
              sku: "DEMO-PRO-002",
              status: "publish",
              price_amount: "279.00",
              currency: "USD",
              stock_status: "instock",
              stock_quantity: 4,
              permalink: "https://us.example/p/9902",
            },
          ],
          match_candidates: [],
          localizations: [],
        });
      }
      if (url.includes("/api/v1/intelligence/comparisons/products")) {
        comparisonPosts += 1;
        return jsonResponse({
          source_code: "demo_store_eu",
          date_from: "2026-11-01",
          date_to: "2026-11-28",
          metric_definitions: REGISTRY_SUBSET,
          products: [],
          window_coverage: WINDOW_COVERAGE,
          quality: QUALITY,
        });
      }
      return jsonResponse({ detail: "Not found" }, 404);
    });

    render(
      <AppShellProviders queryClient={createPipQueryClient()}>
        <MemoryRouter
          initialEntries={[
            "/compare?mode=products&store=demo_store_eu&from=2026-11-01&to=2026-11-28&ids=2,5&target=1&sourceProductId=999",
          ]}
        >
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    // Must validate against ids[0] (#2), NOT stale target (#1), and block the POST
    expect(
      await screen.findByText(/Invalid or cross-store product listing scope/i),
    ).toBeInTheDocument();
    expect(detailRequestedUrl).toContain("/api/v1/intelligence/products/2");
    expect(comparisonPosts).toBe(0);
    expect(
      screen.getByText(/belongs to store 'demo_store_us'/i),
    ).toBeInTheDocument();

    // Explicit recovery clears sourceProductId and issues the comparison request
    fireEvent.click(
      screen.getByRole("button", { name: "Use canonical product scope" }),
    );
    await waitFor(() => {
      expect(comparisonPosts).toBe(1);
    });
  });

  it("persists cohort parameter changes in URL state and sends updated POST payload (A3)", async () => {
    const cohortBodies: Array<Record<string, unknown>> = [];
    const baseImpl = fetchSpy.getMockImplementation();
    fetchSpy.mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      if (
        url.includes("/api/v1/intelligence/comparisons/cohort") &&
        init?.body
      ) {
        cohortBodies.push(
          JSON.parse(String(init.body)) as Record<string, unknown>,
        );
      }
      if (!baseImpl) return jsonResponse({ detail: "Not found" }, 404);
      return baseImpl(input, init);
    });

    render(
      <AppShellProviders queryClient={createPipQueryClient()}>
        <MemoryRouter
          initialEntries={[
            "/compare?mode=cohort&store=demo_store_eu&from=2026-11-01&to=2026-11-28&target=1&cohort=filtered_catalog&excludeTarget=false",
          ]}
        >
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    await screen.findByRole("region", {
      name: "Cohort benchmark distribution table",
    });

    // Hydrated directly from URL: filtered_catalog + exclude_target: false
    expect(cohortBodies[0]?.cohort_type).toBe("filtered_catalog");
    expect(cohortBodies[0]?.exclude_target).toBe(false);

    // Toggling Exclude target updates the URL-backed state and re-requests with exclude_target: true
    fireEvent.click(
      screen.getByRole("switch", {
        name: /Exclude target from peer statistics/i,
      }),
    );
    await waitFor(() => {
      expect(cohortBodies.some((b) => b.exclude_target === true)).toBe(true);
    });
  });

  it("renders strictly primary_thumbnail_url in comparison column headers and picker rows with fallback for missing images", async () => {
    fetchSpy.mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/auth/me")) {
        return jsonResponse(LOCAL_DEV_AUTH_ME);
      }
      if (url.includes("/api/v1/health/live"))
        return jsonResponse({ status: "ok" });
      if (url.includes("/api/v1/health/ready"))
        return jsonResponse({ status: "ready", database: "ok" });
      if (url.includes("/api/v1/intelligence/context"))
        return jsonResponse(CONTEXT_EU);
      if (url.includes("/api/v1/intelligence/products?")) {
        return jsonResponse({
          items: [
            {
              canonical_product_id: 1,
              source_product_id: 10,
              source_code: "demo_store_eu",
              external_id: "9001",
              sku: "DEMO-PRO-001",
              title: "Workstation Pro 14",
              price_amount: "399.00",
              currency: "EUR",
              stock_status: "instock",
              primary_image_url: "/demo-images/full-never-used-in-picker.svg",
              primary_thumbnail_url: "/demo-images/thumb-laptop.svg",
            },
            {
              canonical_product_id: 2,
              source_product_id: 20,
              source_code: "demo_store_eu",
              external_id: "9002",
              sku: "DEMO-NO-IMG",
              title: "No-Image Dock",
              price_amount: "89.00",
              currency: "EUR",
              stock_status: "instock",
              primary_image_url: null,
              primary_thumbnail_url: null,
            },
          ],
          total: 2,
          page: 1,
          page_size: 8,
          total_pages: 1,
        });
      }
      if (url.includes("/api/v1/intelligence/comparisons/products")) {
        return jsonResponse({
          source_code: "demo_store_eu",
          gsc_property_code: "demo-gsc-eu",
          ga4_property_code: "demo-ga4-eu",
          ads_account_code: "demo-ads-eu",
          date_from: "2026-11-01",
          date_to: "2026-11-28",
          previous_date_from: null,
          previous_date_to: null,
          selected_metric_ids: ["woo_price", "woo_stock_status"],
          metric_definitions: REGISTRY_SUBSET,
          products: [
            {
              canonical_product_id: 1,
              canonical_title: "Workstation Pro 14",
              canonical_slug: "workstation-pro-14",
              confirmed_member_count: 1,
              source_product_id: 10,
              source_code: "demo_store_eu",
              source_name: "Demo EU",
              scope_kind: "canonical_group",
              external_id: "9001",
              sku: "DEMO-PRO-001",
              category_name: "Refurbished Laptops",
              status: "publish",
              price_amount: "399.00",
              regular_price_amount: "399.00",
              sale_price_amount: null,
              currency: "EUR",
              stock_status: "instock",
              stock_quantity: 14,
              permalink: null,
              primary_image_url: "/demo-images/full-never-used-in-compare.svg",
              primary_thumbnail_url: "/demo-images/thumb-laptop.svg",
              primary_image_alt: "Workstation Pro 14",
              primary_image_external_id: "501",
              source_modified_at: "2026-11-23T09:00:00Z",
              last_seen_at: "2026-11-23T09:00:00Z",
              localized_url_count: 1,
              genuine_translation_languages: ["es"],
              fallback_only_languages: [],
              current: {
                date_from: "2026-11-01",
                date_to: "2026-11-28",
                metrics: { woo_price: "399.00", woo_stock_status: "instock" },
                gsc_availability: AVAIL_OK,
                ga4_availability: AVAIL_OK,
                ads_availability: AVAIL_OK,
                gsc_daily_trend: [],
                ga4_daily_trend: [],
                ads_daily_trend: [],
                ambiguous_sku_withheld: false,
                ambiguous_note: null,
                ads_ambiguous_sku_withheld: false,
                ads_ambiguous_note: null,
                insufficient_evidence_reasons: [],
              },
              previous: null,
              period_deltas: [],
              reference_deltas: [],
            },
            {
              canonical_product_id: 2,
              canonical_title: "No-Image Dock",
              canonical_slug: "no-image-dock",
              confirmed_member_count: 1,
              source_product_id: 20,
              source_code: "demo_store_eu",
              source_name: "Demo EU",
              scope_kind: "canonical_group",
              external_id: "9002",
              sku: "DEMO-NO-IMG",
              category_name: "Accessories",
              status: "publish",
              price_amount: "89.00",
              regular_price_amount: "89.00",
              sale_price_amount: null,
              currency: "EUR",
              stock_status: "instock",
              stock_quantity: 5,
              permalink: null,
              primary_image_url: null,
              primary_thumbnail_url: null,
              primary_image_alt: null,
              primary_image_external_id: null,
              source_modified_at: "2026-11-23T09:00:00Z",
              last_seen_at: "2026-11-23T09:00:00Z",
              localized_url_count: 1,
              genuine_translation_languages: ["es"],
              fallback_only_languages: [],
              current: {
                date_from: "2026-11-01",
                date_to: "2026-11-28",
                metrics: { woo_price: "89.00", woo_stock_status: "instock" },
                gsc_availability: AVAIL_OK,
                ga4_availability: AVAIL_OK,
                ads_availability: AVAIL_OK,
                gsc_daily_trend: [],
                ga4_daily_trend: [],
                ads_daily_trend: [],
                ambiguous_sku_withheld: false,
                ambiguous_note: null,
                ads_ambiguous_sku_withheld: false,
                ads_ambiguous_note: null,
                insufficient_evidence_reasons: [],
              },
              previous: null,
              period_deltas: [],
              reference_deltas: [],
            },
          ],
          window_coverage: WINDOW_COVERAGE,
          quality: QUALITY,
        });
      }
      return jsonResponse({ detail: "Not found" }, 404);
    });

    render(
      <AppShellProviders queryClient={createPipQueryClient()}>
        <MemoryRouter
          initialEntries={[
            "/compare?mode=products&store=demo_store_eu&from=2026-11-01&to=2026-11-28&ids=1,2",
          ]}
        >
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    const thumb1 = await screen.findByTestId("compare-col-thumb-1");
    const thumb2 = screen.getByTestId("compare-col-thumb-2");
    const img1 = thumb1.querySelector("img");
    expect(img1).not.toBeNull();
    expect(img1?.getAttribute("src")).toBe("/demo-images/thumb-laptop.svg");
    expect(thumb2.querySelector("img")).toBeNull();

    // Ensure full-res URL is never requested in comparison headers or picker rows
    const allImgs = Array.from(document.querySelectorAll("img"));
    expect(
      allImgs.some((img) =>
        (img.getAttribute("src") ?? "").includes("full-never-used"),
      ),
    ).toBe(false);
  });

  it("includes configured Ads in the Period Comparison prior-period coverage indicator (F-07)", async () => {
    const { CompareCoverageAndQualityStrip } =
      await import("../components/compare/CompareCoverageAndQualityStrip");
    const { deriveStoreCapabilities } = await import("../domain/capabilities");

    const capsWithAds = deriveStoreCapabilities({
      context: {
        sources: [
          {
            code: "demo_store_eu",
            name: "Demo EU Store",
            source_type: "woocommerce",
            product_count: 8,
            last_import_at: "2026-11-28T09:00:00Z",
          },
        ],
        gsc_properties: [
          {
            property_code: "demo-gsc-eu",
            display_name: "Demo GSC",
            source_kind: "gsc",
            site_url: "https://demo.example/",
            eligible_source_codes: ["demo_store_eu"],
          },
        ],
        ga4_properties: [
          {
            property_code: "demo-ga4-eu",
            ga4_property_id: "123456",
            display_name: "Demo GA4",
            source_kind: "ga4",
            currency_code: "EUR",
            eligible_source_codes: ["demo_store_eu"],
            lifecycle_status: "active",
            is_preferred: true,
          },
        ],
        ads_accounts: [
          {
            property_code: "demo-ads-eu",
            display_name: "Demo Ads",
            source_kind: "google_ads",
            currency_code: "EUR",
            eligible_source_codes: ["demo_store_eu"],
          },
        ],
        categories: [],
      },
      requestedSourceCode: "demo_store_eu",
      isLoading: false,
    });

    const secondaryCoverage = {
      ...WINDOW_COVERAGE,
      requested_from: "2026-10-04",
      requested_to: "2026-10-31",
      requested_days: 28,
      gsc: {
        ...WINDOW_COVERAGE.gsc,
        requested_days: 28,
        covered_days: 28,
        covered_from: "2026-10-04",
        covered_to: "2026-10-31",
      },
      ga4: {
        ...WINDOW_COVERAGE.ga4,
        requested_days: 28,
        covered_days: 28,
        covered_from: "2026-10-04",
        covered_to: "2026-10-31",
      },
      ads: {
        ...WINDOW_COVERAGE.gsc,
        source_system: "google_ads",
        property_code: "demo-ads-eu",
        requested_days: 28,
        covered_days: 24,
        covered_from: "2026-10-08",
        covered_to: "2026-10-31",
        is_partial: true,
      },
    };

    render(
      <AppShellProviders queryClient={createPipQueryClient()}>
        <CompareCoverageAndQualityStrip
          capabilities={capsWithAds}
          windowCoverage={WINDOW_COVERAGE}
          secondaryWindowCoverage={secondaryCoverage}
          quality={QUALITY}
          onOpenProvenance={() => undefined}
        />
      </AppShellProviders>,
    );

    expect(
      screen.getByText("Prior GSC 28/28d · GA4 28/28d · Ads 24/28d"),
    ).toBeInTheDocument();
  });
});
