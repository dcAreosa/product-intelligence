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
});
