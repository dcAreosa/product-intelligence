import { LOCAL_DEV_AUTH_ME } from "./authFixtures";
import { QueryClient } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppShellProviders } from "../App";
import type { AdsSummary } from "../api/ads";
import type { AnalyticsSummary } from "../api/analytics";
import type { GscSummary } from "../api/gsc";
import type { MatchCandidateItem } from "../api/observability";
import { CandidateCliHelper } from "../components/stewardship/CandidateCliHelper";
import { buildCandidateCliCommand } from "../domain/stewardshipCli";
import { deriveStorePulseSignals } from "../domain/storePulseSignals";
import { PipRoutes } from "../routing/appRoutes";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "Content-Type": "application/json",
      "X-Request-ID": `req-8b5-${status}`,
    },
  });
}

function createTestQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: false,
        gcTime: 0,
      },
    },
  });
}

const SAMPLE_CANDIDATE: MatchCandidateItem = {
  id: 42,
  status: "pending",
  rule_name: "exact_sku_gtin",
  confidence_score: "0.950",
  evidence: {
    sku: "DEMO-PRO-001",
    gtin: "8400000000011",
    synthetic_demo: true,
  },
  left_id: 1,
  left_source_code: "demo_store_eu",
  left_external_id: "9001",
  left_sku: "DEMO-PRO-001",
  left_title: "Demo Pro Workstation 14",
  left_canonical_id: 1,
  right_id: 9,
  right_source_code: "demo_store_us",
  right_external_id: "9501",
  right_sku: "DEMO-PRO-001",
  right_title: "Demo Pro Workstation 14 (US)",
  right_canonical_id: 9,
  updated_at: "2026-11-26T16:27:52Z",
};

describe("Phase 8B.5 — Store Pulse signals & Data Stewardship helpers", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("derives transparent evidence-backed Store Pulse signals with currency withholding and SKU collision actions", () => {
    const gscSummary: GscSummary = {
      property_code: "demo-gsc-eu",
      display_name: "Demo EU GSC",
      site_url: "https://demo.example/",
      search_type: "web",
      date_from: "2026-10-01",
      date_to: "2026-11-29",
      total_observation_rows: 10,
      distinct_raw_urls: 4,
      distinct_normalized_paths: 4,
      total_clicks: 130,
      total_impressions: 2750,
      ctr: 0.0473,
      avg_position: 5.67,
      matched_url_count: 3,
      matched_clicks: 120,
      matched_impressions: 2500,
      matched_click_share: 0.923,
      matched_impression_share: 0.909,
      classification_breakdown: [
        {
          classification: "unmatched_potential_product",
          distinct_urls: 1,
          observation_rows: 2,
          clicks: 10,
          impressions: 250,
          ctr: 0.04,
          avg_position: 7.2,
          click_share: 0.077,
          impression_share: 0.091,
        },
      ],
      daily_trend: [],
      quality: {
        last_import_at: "2026-11-23T09:00:00Z",
        latest_data_date: "2026-11-22",
        data_state: "final",
        pagination_complete: true,
        completeness_note: "",
      },
    };

    const ga4Summary: AnalyticsSummary = {
      property_code: "demo-ga4-eu-usd-legacy",
      display_name: "Demo Legacy USD",
      currency_code: "USD",
      time_zone: "Europe/Madrid",
      date_from: "2026-10-01",
      date_to: "2026-11-29",
      reported_totals: {
        items_viewed: 200,
        items_added_to_cart: 20,
        items_purchased: 4,
        item_revenue: "950.00",
      },
      attributed_totals: {
        items_viewed: 180,
        items_added_to_cart: 18,
        items_purchased: 3,
        item_revenue: "800.00",
      },
      unattributed_totals: {
        items_viewed: 20,
        items_added_to_cart: 2,
        items_purchased: 1,
        item_revenue: "150.00",
      },
      total_fact_rows: 10,
      matched_fact_rows: 9,
      unmatched_fact_rows: 0,
      ambiguous_fact_rows: 1,
      invalid_fact_rows: 0,
      attributed_observation_coverage: 0.9,
      attributed_view_coverage: 0.9,
      lifecycle_status: "legacy",
      quality_warnings: {
        data_loss_from_other_row: false,
        subject_to_thresholding: false,
        has_sampling: false,
        data_truncation_reasons: [],
      },
    };

    const adsSummary: AdsSummary = {
      account_code: "demo-ads-eu",
      customer_id: "123-456-7890",
      display_name: "Demo EU Ads",
      currency_code: "EUR",
      date_from: "2026-10-01",
      date_to: "2026-11-29",
      available_campaign_date_min: "2026-10-01",
      available_campaign_date_max: "2026-11-22",
      available_product_date_min: "2026-10-01",
      available_product_date_max: "2026-11-22",
      campaign_rows: 3,
      campaign_impressions: 2000,
      campaign_clicks: 185,
      campaign_cost_micros: 90_000_000,
      campaign_cost_eur: "90.00",
      campaign_ctr: 0.0925,
      campaign_cpc_eur: 0.49,
      campaign_conversions: "4",
      campaign_conversions_value: "632.00",
      campaign_roas: 7.02,
      channel_breakdown: [],
      product_rows: 3,
      product_impressions: 1500,
      product_clicks: 140,
      product_cost_micros: 70_000_000,
      product_cost_eur: "70.00",
      product_conversions: "2",
      product_conversions_value: "632.00",
      non_search_campaign_cost_eur: "70.00",
      product_cost_share_of_non_search: 1,
      identity_coverage: {
        distinct_product_item_ids: 3,
        exact_matched_ids: 1,
        ambiguous_ids: 1,
        ambiguous_skus: ["SSD"],
        unmatched_ids: 1,
        blank_identifier_rows: 0,
        total_clicks: 140,
        matched_clicks: 90,
        matched_click_share: 0.64,
        total_cost_micros: 70_000_000,
        total_cost_eur: "70.00",
        matched_cost_micros: 45_000_000,
        matched_cost_eur: "45.00",
        matched_cost_share: 0.64,
        total_conversions_value: "632.00",
        matched_conversions_value: "399.00",
        matched_conversions_value_share: 0.63,
        by_language_market: [],
      },
      limitations: [],
    };

    const signals = deriveStorePulseSignals({
      catalogCurrency: "EUR",
      dateFrom: "2026-10-01",
      dateTo: "2026-11-29",
      hasGsc: true,
      hasGa4: true,
      hasAds: true,
      gscSummary,
      ga4Summary,
      adsSummary,
      reconciliationSummary: {
        total_source_products: 9,
        total_canonical_products: 9,
        pending_candidates: 2,
        accepted_candidates: 0,
        rejected_candidates: 0,
        superseded_candidates: 0,
      },
      failedSourcesCount: 1,
    });

    const byId = Object.fromEntries(signals.map((s) => [s.id, s]));
    expect(byId["ads-spend-and-attribution"]?.summary).toContain("20.00");
    expect(byId["ads-spend-and-attribution"]?.primaryAction.target).toEqual({
      kind: "channel",
      channel: "ads",
      view: "products",
      matchStatus: "unmatched",
      sortBy: "cost",
    });

    expect(
      byId["gsc-visibility-and-attribution"]?.primaryAction.target,
    ).toEqual({
      kind: "channel",
      channel: "gsc",
      view: "observations",
      matchStatus: "unmatched_potential_product",
    });

    // Legacy USD GA4 property explicitly notes currency withholding
    expect(byId["ga4-engagement-and-attribution"]?.summary).toContain(
      "USD vs EUR",
    );
    expect(byId["ga4-engagement-and-attribution"]?.summary).toContain(
      "withheld",
    );

    // Duplicate SKU collision & pending candidates produce actionable drill-throughs
    expect(byId["identity-and-reconciliation"]?.primaryAction.target).toEqual({
      kind: "products_search",
      q: "SSD",
    });
    expect(
      byId["identity-and-reconciliation"]?.secondaryAction?.target,
    ).toEqual({
      kind: "stewardship",
      candStatus: "pending",
    });

    // Failed source ingestion triggers high-priority stewardship signal
    expect(byId["coverage-and-freshness-caveat"]?.tone).toBe("danger");
    expect(byId["coverage-and-freshness-caveat"]?.primaryAction.target).toEqual(
      {
        kind: "stewardship",
      },
    );
  });

  it("builds accurate non-executing CLI commands and reports real clipboard success vs failure honestly", async () => {
    expect(buildCandidateCliCommand(SAMPLE_CANDIDATE, "accept")).toBe(
      'cd backend && uv run python -m product_intelligence.cli accept-candidate 42 --reason "Verified cross-store match"',
    );
    expect(buildCandidateCliCommand(SAMPLE_CANDIDATE, "reject")).toBe(
      'cd backend && uv run python -m product_intelligence.cli reject-candidate 42 --reason "Not the same product"',
    );
    expect(buildCandidateCliCommand(SAMPLE_CANDIDATE, "split_right")).toBe(
      'cd backend && uv run python -m product_intelligence.cli split-product 9 --reason "Detach incorrect canonical link"',
    );

    // 1. Clipboard succeeds -> reports "Copied"
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });

    const { unmount } = render(
      <AppShellProviders queryClient={createTestQueryClient()}>
        <CandidateCliHelper candidate={SAMPLE_CANDIDATE} />
      </AppShellProviders>,
    );

    fireEvent.click(screen.getByRole("button", { name: /Copy CLI/i }));
    await waitFor(() => {
      expect(writeText).toHaveBeenCalledWith(
        'cd backend && uv run python -m product_intelligence.cli accept-candidate 42 --reason "Verified cross-store match"',
      );
      expect(
        screen.getByRole("button", { name: /^Copied$/i }),
      ).toBeInTheDocument();
    });
    unmount();

    // 2. Clipboard rejects -> NEVER falsely reports "Copied"
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: vi.fn().mockRejectedValue(new Error("denied")) },
      configurable: true,
    });

    render(
      <AppShellProviders queryClient={createTestQueryClient()}>
        <CandidateCliHelper candidate={SAMPLE_CANDIDATE} />
      </AppShellProviders>,
    );

    fireEvent.click(screen.getByRole("button", { name: /Copy CLI/i }));
    await waitFor(() => {
      expect(
        screen.getByText(/Clipboard copy failed — select and copy/i),
      ).toBeInTheDocument();
    });
    expect(
      screen.queryByRole("button", { name: /^Copied$/i }),
    ).not.toBeInTheDocument();
  });

  it("paginates reconciliation candidates via server limit/offset and reveals raw evidence JSON", async () => {
    const requestedOffsets: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/auth/me")) {
        return jsonResponse(LOCAL_DEV_AUTH_ME);
      }
      if (url.startsWith("/api/v1/health/live")) {
        return jsonResponse({ status: "ok" });
      }
      if (url.startsWith("/api/v1/health/ready")) {
        return jsonResponse({ status: "ok", database: "ok", detail: "ok" });
      }
      if (url.startsWith("/api/v1/intelligence/context")) {
        return jsonResponse({
          sources: [
            {
              code: "demo_store_eu",
              name: "Demo EU Store",
              source_type: "woocommerce",
              product_count: 8,
              last_import_at: "2026-11-23T09:00:00Z",
            },
          ],
          gsc_properties: [],
          ga4_properties: [],
          ads_accounts: [],
          categories: [],
          category_options: [],
        });
      }
      if (url.startsWith("/api/v1/ingestion/sources")) {
        return jsonResponse([
          {
            code: "demo_store_eu",
            name: "Demo EU Store",
            source_type: "woocommerce",
            product_count: 8,
            run_count: 1,
            last_run_status: "succeeded",
            last_run_at: "2026-11-23T09:00:00Z",
          },
        ]);
      }
      if (url.startsWith("/api/v1/ingestion/runs")) {
        return jsonResponse([]);
      }
      if (url.startsWith("/api/v1/reconciliation/summary")) {
        return jsonResponse({
          total_source_products: 9,
          total_canonical_products: 9,
          pending_candidates: 30,
          accepted_candidates: 0,
          rejected_candidates: 0,
          superseded_candidates: 0,
        });
      }
      if (url.startsWith("/api/v1/reconciliation/candidates/page")) {
        const parsed = new URL(url, "http://localhost");
        const offset = parsed.searchParams.get("offset") ?? "0";
        requestedOffsets.push(offset);
        if (offset === "0") {
          return jsonResponse({
            items: [SAMPLE_CANDIDATE],
            total: 30,
            limit: 25,
            offset: 0,
            has_more: true,
          });
        }
        return jsonResponse({
          items: [
            {
              ...SAMPLE_CANDIDATE,
              id: 99,
              left_sku: "PAGE2-SKU",
              right_sku: "PAGE2-SKU",
              left_title: "Page 2 Product EU",
              right_title: "Page 2 Product US",
            },
          ],
          total: 30,
          limit: 25,
          offset: 25,
          has_more: false,
        });
      }
      return jsonResponse({ detail: "Not mocked" }, 404);
    });

    render(
      <AppShellProviders queryClient={createTestQueryClient()}>
        <MemoryRouter
          initialEntries={[
            "/stewardship?store=demo_store_eu&from=2026-10-01&to=2026-11-29",
          ]}
        >
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    await waitFor(() => {
      expect(screen.getByText("Candidate #42")).toBeInTheDocument();
    });
    expect(screen.getByText("Synthetic demo")).toBeInTheDocument();

    // Toggle raw JSON evidence
    fireEvent.click(
      screen.getByRole("button", { name: /Show raw evidence JSON/i }),
    );
    expect(screen.getByText(/"gtin": "8400000000011"/)).toBeInTheDocument();

    // Paginate to page 2 (offset=25)
    fireEvent.click(screen.getByRole("button", { name: /^Next$/i }));
    await waitFor(() => {
      expect(screen.getByText("Candidate #99")).toBeInTheDocument();
    });
    expect(requestedOffsets).toContain("0");
    expect(requestedOffsets).toContain("25");
  });

  it("renders independent left/right candidate thumbnails for different, identical, and one-side-missing images with non-equivalence note", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/auth/me")) {
        return jsonResponse(LOCAL_DEV_AUTH_ME);
      }
      if (url.startsWith("/api/v1/health/live")) {
        return jsonResponse({ status: "ok" });
      }
      if (url.startsWith("/api/v1/health/ready")) {
        return jsonResponse({ status: "ok", database: "ok", detail: "ok" });
      }
      if (url.startsWith("/api/v1/intelligence/context")) {
        return jsonResponse({
          sources: [
            {
              code: "demo_store_eu",
              name: "Demo EU Store",
              source_type: "woocommerce",
              product_count: 8,
              last_import_at: "2026-11-23T09:00:00Z",
            },
          ],
          gsc_properties: [],
          ga4_properties: [],
          ads_accounts: [],
          categories: [],
          category_options: [],
        });
      }
      if (url.startsWith("/api/v1/ingestion/sources")) {
        return jsonResponse([]);
      }
      if (url.startsWith("/api/v1/ingestion/runs")) {
        return jsonResponse([]);
      }
      if (url.startsWith("/api/v1/reconciliation/summary")) {
        return jsonResponse({
          total_source_products: 9,
          total_canonical_products: 9,
          pending_candidates: 3,
          accepted_candidates: 0,
          rejected_candidates: 0,
          superseded_candidates: 0,
        });
      }
      if (url.startsWith("/api/v1/reconciliation/candidates/page")) {
        return jsonResponse({
          items: [
            {
              ...SAMPLE_CANDIDATE,
              id: 101,
              left_primary_thumbnail_url: "/demo-images/left-a.svg",
              right_primary_thumbnail_url: "/demo-images/right-b.svg",
            },
            {
              ...SAMPLE_CANDIDATE,
              id: 102,
              left_primary_thumbnail_url: "/demo-images/shared-photo.svg",
              right_primary_thumbnail_url: "/demo-images/shared-photo.svg",
            },
            {
              ...SAMPLE_CANDIDATE,
              id: 103,
              left_primary_thumbnail_url: null,
              right_primary_thumbnail_url: "/demo-images/right-only.svg",
            },
          ],
          total: 3,
          limit: 25,
          offset: 0,
          has_more: false,
        });
      }
      return jsonResponse({ detail: "Not mocked" }, 404);
    });

    render(
      <AppShellProviders queryClient={createTestQueryClient()}>
        <MemoryRouter
          initialEntries={[
            "/stewardship?store=demo_store_eu&from=2026-10-01&to=2026-11-29",
          ]}
        >
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    expect(await screen.findByText("Candidate #101")).toBeInTheDocument();
    expect(
      screen.getByText(
        /identical photographs do not establish SKU equivalence/i,
      ),
    ).toBeInTheDocument();

    // Candidate 101: different images
    expect(
      screen
        .getByTestId("candidate-left-thumb-101")
        .querySelector("img")
        ?.getAttribute("src"),
    ).toBe("/demo-images/left-a.svg");
    expect(
      screen
        .getByTestId("candidate-right-thumb-101")
        .querySelector("img")
        ?.getAttribute("src"),
    ).toBe("/demo-images/right-b.svg");

    // Candidate 102: identical images on both sides
    expect(
      screen
        .getByTestId("candidate-left-thumb-102")
        .querySelector("img")
        ?.getAttribute("src"),
    ).toBe("/demo-images/shared-photo.svg");
    expect(
      screen
        .getByTestId("candidate-right-thumb-102")
        .querySelector("img")
        ?.getAttribute("src"),
    ).toBe("/demo-images/shared-photo.svg");

    // Candidate 103: one-side missing (neutral placeholder on left, image on right)
    expect(
      screen.getByTestId("candidate-left-thumb-103").querySelector("img"),
    ).toBeNull();
    expect(
      screen
        .getByTestId("candidate-right-thumb-103")
        .querySelector("img")
        ?.getAttribute("src"),
    ).toBe("/demo-images/right-only.svg");
  });

  it("uses canonical multi-feed product Ads leaders and distinct SKU / residual campaign spend wording (F-03, F-04)", () => {
    const adsSummary: AdsSummary = {
      account_code: "demo-ads-eu",
      customer_id: "123-456-7890",
      display_name: "Demo EU Ads",
      currency_code: "EUR",
      date_from: "2026-10-01",
      date_to: "2026-11-29",
      available_campaign_date_min: "2026-10-01",
      available_campaign_date_max: "2026-11-22",
      available_product_date_min: "2026-10-01",
      available_product_date_max: "2026-11-22",
      campaign_rows: 3,
      campaign_impressions: 2000,
      campaign_clicks: 185,
      campaign_cost_micros: 1_000_000_000,
      campaign_cost_eur: "1000.00",
      campaign_ctr: 0.0925,
      campaign_cpc_eur: 5.41,
      campaign_conversions: "10",
      campaign_conversions_value: "3000.00",
      campaign_roas: 3.0,
      channel_breakdown: [],
      product_rows: 6,
      product_impressions: 1500,
      product_clicks: 140,
      product_cost_micros: 900_000_000,
      product_cost_eur: "900.00",
      product_conversions: "8",
      product_conversions_value: "2700.00",
      non_search_campaign_cost_eur: "900.00",
      product_cost_share_of_non_search: 1,
      identity_coverage: {
        distinct_product_item_ids: 10,
        exact_matched_ids: 8,
        ambiguous_ids: 1,
        ambiguous_skus: ["DUP-1"],
        unmatched_ids: 1,
        blank_identifier_rows: 0,
        total_clicks: 140,
        matched_clicks: 120,
        matched_click_share: 0.85,
        total_cost_micros: 900_000_000,
        total_cost_eur: "900.00",
        matched_cost_micros: 800_000_000,
        matched_cost_eur: "800.00",
        matched_cost_share: 0.89,
        total_conversions_value: "2700.00",
        matched_conversions_value: "2400.00",
        matched_conversions_value_share: 0.89,
        by_language_market: [],
      },
      limitations: [],
    };

    const signals = deriveStorePulseSignals({
      catalogCurrency: "EUR",
      hasGsc: false,
      hasGa4: false,
      hasAds: true,
      adsSummary,
      topAdsProducts: [
        {
          canonical_product_id: 501,
          canonical_title: "Multi-Feed Laptop",
          canonical_slug: "multi-feed-laptop",
          confirmed_member_count: 1,
          source_product_id: 501,
          source_code: "demo_store_eu",
          source_name: "Demo EU Store",
          external_id: "501",
          sku: "MULTI-01",
          category_name: "Laptops",
          status: "publish",
          stock_status: "instock",
          stock_quantity: 5,
          price_amount: "299.00",
          currency: "EUR",
          permalink: "https://demo.example/p/multi-01",
          last_seen_at: "2026-11-28T09:00:00Z",
          source_modified_at: null,
          gsc_clicks: null,
          gsc_impressions: null,
          gsc_ctr: null,
          gsc_avg_position: null,
          gsc_availability: {
            state: "not_configured",
            source_kind: null,
            property_code: null,
            latest_data_date: null,
            last_import_at: null,
            note: "Not configured",
          },
          ga4_items_viewed: null,
          ga4_items_purchased: null,
          ga4_item_revenue: null,
          ga4_availability: {
            state: "not_configured",
            source_kind: null,
            property_code: null,
            latest_data_date: null,
            last_import_at: null,
            note: "Not configured",
          },
          ads_impressions: 1200,
          ads_clicks: 120,
          ads_cost: "450.00",
          ads_conversions: "4",
          ads_conversion_value: "1800.00",
          ads_roas: 4.0,
          ads_availability: {
            state: "matched_available",
            source_kind: "google_ads",
            property_code: "demo-ads-eu",
            latest_data_date: "2026-11-22",
            last_import_at: "2026-11-28T09:00:00Z",
            note: "Available",
          },
        } as never,
      ],
    });

    const adsSignal = signals.find((s) => s.id === "ads-spend-and-attribution");
    expect(adsSignal).toBeDefined();
    expect(adsSignal?.summary).toContain(
      "Highest Shopping product spend (all feeds): Multi-Feed Laptop (MULTI-01) (450.00 EUR, 4.00x ROAS).",
    );
    expect(adsSignal?.summary).toContain(
      "residual campaign spend outside Shopping offer facts",
    );
    expect(adsSignal?.summary).toContain("out of 10 distinct SKUs");
    expect(adsSignal?.summary).not.toContain("non-Shopping spend");
  });

  it("renders Intra-Store Identity, Attribution Quality, and empty Decision History tabs on StewardshipPage (2I.1)", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/auth/me")) {
        return jsonResponse(LOCAL_DEV_AUTH_ME);
      }
      if (url.startsWith("/api/v1/health/live")) {
        return jsonResponse({ status: "ok" });
      }
      if (url.startsWith("/api/v1/health/ready")) {
        return jsonResponse({ status: "ok", database: "ok", detail: "ok" });
      }
      if (url.startsWith("/api/v1/intelligence/context")) {
        return jsonResponse({
          sources: [
            {
              code: "demo_store_eu",
              name: "Demo EU Store",
              source_type: "woocommerce",
              product_count: 10,
              last_import_at: "2026-11-23T09:00:00Z",
            },
          ],
          gsc_properties: [
            {
              property_code: "demo-gsc-eu",
              display_name: "Demo GSC",
              eligible_source_codes: ["demo_store_eu"],
              source_kind: "synthetic",
              last_import_at: "2026-11-23T09:00:00Z",
              latest_data_date: "2026-11-22",
            },
          ],
          ga4_properties: [
            {
              property_code: "demo-ga4-eu",
              display_name: "Demo GA4",
              eligible_source_codes: ["demo_store_eu"],
              currency_code: "EUR",
              source_kind: "synthetic",
              lifecycle_status: "active",
              is_preferred: true,
              last_import_at: "2026-11-23T09:00:00Z",
              latest_data_date: "2026-11-22",
            },
          ],
          ads_accounts: [
            {
              account_code: "demo-ads-eu",
              display_name: "Demo Ads",
              eligible_source_codes: ["demo_store_eu"],
              currency_code: "EUR",
              source_kind: "synthetic",
              last_import_at: "2026-11-23T09:00:00Z",
              latest_data_date: "2026-11-22",
            },
          ],
          categories: [],
          latest_data_date: "2026-11-22",
        });
      }
      if (url.startsWith("/api/v1/ingestion/sources")) {
        return jsonResponse([]);
      }
      if (url.startsWith("/api/v1/ingestion/runs")) {
        return jsonResponse([]);
      }
      if (url.startsWith("/api/v1/reconciliation/summary")) {
        return jsonResponse({
          total_source_products: 10,
          total_canonical_products: 10,
          pending_candidates: 0,
          accepted_candidates: 0,
          rejected_candidates: 0,
          superseded_candidates: 0,
        });
      }
      if (url.startsWith("/api/v1/reconciliation/candidates/page")) {
        return jsonResponse({
          items: [],
          total: 0,
          limit: 25,
          offset: 0,
          has_more: false,
        });
      }
      if (url.startsWith("/api/v1/stewardship/intra-store-issues")) {
        return jsonResponse({
          source_code: "demo_store_eu",
          source_name: "Demo EU Store",
          total_source_products: 10,
          external_id_unique_enforced: true,
          duplicate_external_id_groups: 0,
          duplicate_sku_group_count: 1,
          duplicate_sku_product_count: 2,
          duplicate_dcatalogo_id_group_count: 1,
          duplicate_dcatalogo_id_product_count: 2,
          suspected_localization_anomaly_groups: 1,
          duplicate_same_language_groups: 0,
          date_from: "2026-10-24",
          date_to: "2026-11-22",
          ga4_property_code: "demo-ga4-eu",
          ads_account_code: "demo-ads-eu",
          ga4_currency_code: "EUR",
          ads_currency_code: "EUR",
          total_ga4_withheld_revenue: "300.00",
          total_ads_withheld_cost: "9.44",
          total_groups: 1,
          limit: 50,
          offset: 0,
          has_more: false,
          groups: [
            {
              source_code: "demo_store_eu",
              identifier_kind: "sku",
              normalized_value: "DUP-SKU-1",
              observed_values: ["DUP-SKU-1"],
              member_count: 2,
              in_stock_member_count: 1,
              structural_pattern: "suspected_localization_anomaly",
              pattern_explanation:
                "Imported translation-map evidence shows a multi-language record alongside singleton-map records.",
              co_occurring_identifier_kinds: ["dcatalogo_id"],
              members: [
                {
                  source_product_id: 1,
                  canonical_product_id: 1,
                  external_id: "1001",
                  sku: "DUP-SKU-1",
                  dcatalogo_id: "7701",
                  title: "Primary Laptop ES",
                  primary_thumbnail_url: null,
                  status: "publish",
                  stock_status: "instock",
                  stock_quantity: 4,
                  is_active: true,
                  language_code: "es",
                  permalink: "https://demo.test/producto/laptop-es/",
                  active_alias_count: 4,
                  localized_aliases: [],
                  translation_map_languages: ["en", "es", "fr", "it", "pt-pt"],
                  translation_map_size: 5,
                  reconciliation_decision_count: 0,
                },
                {
                  source_product_id: 2,
                  canonical_product_id: 2,
                  external_id: "1002",
                  sku: "DUP-SKU-1",
                  dcatalogo_id: "7701",
                  title: "Orphan Laptop FR",
                  primary_thumbnail_url: null,
                  status: "publish",
                  stock_status: "outofstock",
                  stock_quantity: 0,
                  is_active: true,
                  language_code: "es",
                  permalink: "https://demo.test/producto/laptop-fr/",
                  active_alias_count: 0,
                  localized_aliases: [],
                  translation_map_languages: ["es"],
                  translation_map_size: 1,
                  reconciliation_decision_count: 0,
                },
              ],
              attribution_impact: {
                ga4_ambiguous_fact_rows: 10,
                ga4_items_viewed: 25,
                ga4_items_added_to_cart: 2,
                ga4_items_purchased: 2,
                ga4_withheld_revenue: "300.00",
                ads_ambiguous_fact_rows: 20,
                ads_distinct_offers: 3,
                ads_impressions: 500,
                ads_clicks: 12,
                ads_withheld_cost: "9.44",
                ads_conversions: "0",
                ads_conversions_value: "0",
              },
            },
          ],
        });
      }
      if (url.startsWith("/api/v1/stewardship/attribution-quality")) {
        return jsonResponse({
          source_code: "demo_store_eu",
          source_name: "Demo EU Store",
          date_from: "2026-10-24",
          date_to: "2026-11-22",
          gsc: {
            availability: "configured",
            property_code: "demo-gsc-eu",
            display_name: "Demo GSC",
            fallback_matching_enabled: false,
            matched_url_count: 10,
            non_product_url_count: 5,
            unresolved_product_url_count: 1,
            unresolved_fact_rows: 3,
            unresolved_clicks: 2,
            unresolved_impressions: 35,
            unresolved_urls: [
              {
                raw_page_url: "https://demo.test/it/producto/demo/",
                normalized_path: "/it/producto/demo/",
                observation_rows: 3,
                clicks: 2,
                impressions: 35,
                explanation: "No matching direct permalink or verified alias.",
              },
            ],
          },
          ga4: {
            availability: "configured",
            property_code: "demo-ga4-eu",
            display_name: "Demo GA4",
            currency_code: "EUR",
            configured_classification_rules: 1,
            ambiguous_distinct_item_ids: 1,
            ambiguous_fact_rows: 10,
            ambiguous_totals: {
              items_viewed: 25,
              items_added_to_cart: 2,
              items_purchased: 2,
              item_revenue: "300.00",
            },
            supplementary_distinct_item_ids: 1,
            supplementary_fact_rows: 5,
            supplementary_totals: {
              items_viewed: 0,
              items_added_to_cart: 5,
              items_purchased: 2,
              item_revenue: "120.50",
            },
            unmatched_unclassified_distinct_item_ids: 1,
            unmatched_unclassified_fact_rows: 2,
            unmatched_unclassified_totals: {
              items_viewed: 10,
              items_added_to_cart: 0,
              items_purchased: 0,
              item_revenue: "0.00",
            },
            invalid_distinct_item_ids: 0,
            invalid_fact_rows: 0,
            invalid_totals: {
              items_viewed: 0,
              items_added_to_cart: 0,
              items_purchased: 0,
              item_revenue: "0.00",
            },
            ambiguous_items: [],
            supplementary_items: [],
            unmatched_items: [],
          },
          ads: {
            availability: "configured",
            account_code: "demo-ads-eu",
            display_name: "Demo Ads",
            currency_code: "EUR",
            ambiguous_distinct_identifiers: 1,
            ambiguous_distinct_offers: 3,
            ambiguous_fact_rows: 20,
            ambiguous_totals: {
              impressions: 500,
              clicks: 12,
              cost: "9.44",
              conversions: "0",
              conversions_value: "0",
            },
            unmatched_distinct_identifiers: 0,
            unmatched_distinct_offers: 0,
            unmatched_fact_rows: 0,
            unmatched_totals: {
              impressions: 0,
              clicks: 0,
              cost: "0.00",
              conversions: "0",
              conversions_value: "0",
            },
            blank_item_id_summary: null,
            ambiguous_items: [],
            unmatched_items: [],
          },
          cross_channel_corroborations: [],
        });
      }
      if (url.startsWith("/api/v1/reconciliation/decisions")) {
        return jsonResponse({
          items: [],
          total: 0,
          limit: 20,
          offset: 0,
          has_more: false,
        });
      }
      return jsonResponse({});
    });

    const queryClient = createTestQueryClient();
    render(
      <AppShellProviders queryClient={queryClient}>
        <MemoryRouter
          initialEntries={[
            "/stewardship?store=demo_store_eu&from=2026-10-24&to=2026-11-22",
          ]}
        >
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    // 1. Switch to Intra-Store Identity tab and expand member evidence
    await waitFor(() => {
      expect(screen.getByText("Intra-Store Identity")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByText("Intra-Store Identity"));
    await waitFor(() => {
      expect(screen.getByText("DUP-SKU-1")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /Inspect members/i }));
    await waitFor(() => {
      expect(screen.getByText("Primary Laptop ES")).toBeInTheDocument();
      expect(screen.getByText("Orphan Laptop FR")).toBeInTheDocument();
    });

    // 2. Switch to Attribution Quality tab and verify GSC fallback disabled + supplementary add-ons
    fireEvent.click(screen.getByText("Attribution Quality"));
    await waitFor(() => {
      expect(
        screen.getByText("Unified Cross-Channel Attribution Quality"),
      ).toBeInTheDocument();
      expect(
        screen.getByText("Fallback matching disabled"),
      ).toBeInTheDocument();
      expect(screen.getByText("/it/producto/demo/")).toBeInTheDocument();
    });

    // 3. Switch to Decision History tab and verify empty state
    fireEvent.click(screen.getByText("Decision History"));
    await waitFor(() => {
      expect(
        screen.getByText("No reconciliation decisions recorded"),
      ).toBeInTheDocument();
    });
  });
});
