import { LOCAL_DEV_AUTH_ME } from "./authFixtures";
import { QueryClient } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppShellProviders } from "../App";
import { AuthGate } from "../components/auth/AuthBoundaryScreens";
import { PipAppShell } from "../components/layout/PipAppShell";
import { shiftIsoDate } from "../domain/reportingWindow";
import { PipRoutes } from "../routing/appRoutes";
import { formatLocalIsoDate } from "../routing/urlState";
import { PIP_STORAGE_KEYS } from "../theme/pipTheme";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "Content-Type": "application/json",
      "X-Request-ID": `req-test-${status}`,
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

const CONTEXT_PAYLOAD = {
  sources: [
    {
      code: "demo_store_eu",
      name: "Demo EU Store",
      source_type: "woocommerce",
      product_count: 14,
      last_import_at: "2026-11-20T08:30:00Z",
    },
    {
      code: "demo_catalog_only",
      name: "Demo Catalog Store",
      source_type: "woocommerce",
      product_count: 55,
      last_import_at: "2026-11-21T09:00:00Z",
    },
  ],
  gsc_properties: [
    {
      property_code: "demo-gsc-eu",
      display_name: "Demo EU GSC",
      source_kind: "gsc",
      eligible_source_codes: ["demo_store_eu"],
      is_preferred: true,
    },
  ],
  ga4_properties: [
    {
      property_code: "demo-ga4-eu",
      display_name: "Demo EU GA4",
      source_kind: "ga4",
      eligible_source_codes: ["demo_store_eu"],
      lifecycle_status: "active",
      is_preferred: true,
    },
  ],
  ads_accounts: [],
  categories: [],
  category_options: [],
};

function mockFoundationApi(options?: {
  contextStatus?: number;
  contextBody?: unknown;
}) {
  return vi
    .spyOn(globalThis, "fetch")
    .mockImplementation(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/auth/me")) {
        return jsonResponse(LOCAL_DEV_AUTH_ME);
      }
      if (url.startsWith("/api/v1/health/live")) {
        return jsonResponse({
          status: "ok",
          service: "Product Intelligence Platform",
          environment: "development",
        });
      }
      if (url.startsWith("/api/v1/health/ready")) {
        return jsonResponse({
          status: "ok",
          database: "ok",
          detail: "All dependencies are healthy.",
        });
      }
      if (url.startsWith("/api/v1/intelligence/context")) {
        return jsonResponse(
          options?.contextBody ?? CONTEXT_PAYLOAD,
          options?.contextStatus ?? 200,
        );
      }
      return jsonResponse({ detail: "Not mocked" }, 404);
    });
}

function LocationProbe() {
  const loc = useLocation();
  return (
    <output data-testid="location-probe">
      {loc.pathname}
      {loc.search}
    </output>
  );
}

function ThrowingChild(): never {
  throw new Error("Simulated child rendering failure");
}

describe("PipAppShell & Phase 8B.1 routing foundation", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it("lands on Products by default, renders real router links (F05), and preserves URL context", async () => {
    mockFoundationApi();

    render(
      <AppShellProviders queryClient={createTestQueryClient()}>
        <MemoryRouter
          initialEntries={[
            "/?store=demo_store_eu&from=2026-10-26&to=2026-11-22",
          ]}
        >
          <PipRoutes />
          <LocationProbe />
        </MemoryRouter>
      </AppShellProviders>,
    );

    await waitFor(() => {
      expect(screen.getByText("GSC · GA4 Enabled")).toBeInTheDocument();
    });

    expect(
      await screen.findByRole("heading", { level: 2, name: "Products" }),
    ).toBeInTheDocument();
    expect(screen.getAllByText(/Demo EU Store/).length).toBeGreaterThanOrEqual(
      1,
    );

    // F05: Enabled nav destinations are real anchor links with context-preserving hrefs
    const compareLink = screen.getByRole("link", {
      name: /Compare & Cohort/i,
    });
    expect(compareLink).toHaveAttribute(
      "href",
      "/compare?store=demo_store_eu&from=2026-10-26&to=2026-11-22",
    );

    fireEvent.click(compareLink);
    expect(
      screen.getByRole("heading", {
        level: 2,
        name: "Compare & Cohort Benchmarking",
      }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Select 2 to 5 same-store products to compare/i),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("link", { name: /Back to Products/i }));
    expect(
      await screen.findByRole("heading", { level: 2, name: "Products" }),
    ).toBeInTheDocument();
  });

  it("canonicalizes invalid URL params with missing store while preserving dismissible recovery notice (F01)", async () => {
    mockFoundationApi();

    const { unmount } = render(
      <AppShellProviders queryClient={createTestQueryClient()}>
        <MemoryRouter
          initialEntries={[
            "/products?from=2026-11-20&to=2026-11-01&sort=bad_sort&ids=abc,10,20,30,40,50,60",
          ]}
        >
          <PipRoutes />
          <LocationProbe />
        </MemoryRouter>
      </AppShellProviders>,
    );

    // URL must canonicalize to valid store + valid window + dropped invalid sort
    await waitFor(() => {
      const locText = screen.getByTestId("location-probe").textContent ?? "";
      expect(locText).toContain("store=demo_store_eu");
      expect(locText).not.toContain("bad_sort");
      expect(locText).not.toContain("2026-11-20");
    });

    // F01: Recovery notice MUST remain visible after canonicalization + store reconciliation
    expect(
      screen.getByText("URL parameters recovered safely"),
    ).toBeInTheDocument();

    const canonicalUrl = screen.getByTestId("location-probe").textContent ?? "";

    // Dismiss hides notice and keeps it dismissed
    fireEvent.click(
      screen.getByRole("button", { name: "Dismiss URL recovery notice" }),
    );
    expect(
      screen.queryByText("URL parameters recovered safely"),
    ).not.toBeInTheDocument();

    // Reloading canonical URL produces zero spurious recovery notices
    unmount();
    render(
      <AppShellProviders queryClient={createTestQueryClient()}>
        <MemoryRouter initialEntries={[canonicalUrl]}>
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );
    await waitFor(() => {
      expect(screen.getByText("GSC · GA4 Enabled")).toBeInTheDocument();
    });
    expect(
      screen.queryByText("URL parameters recovered safely"),
    ).not.toBeInTheDocument();
  });

  it("uses unscoped context first to safely reconcile unauthorized store without premature 403 (F01)", async () => {
    const fetchSpy = mockFoundationApi();

    render(
      <AppShellProviders queryClient={createTestQueryClient()}>
        <MemoryRouter
          initialEntries={[
            "/products?store=unauthorized_store&from=2026-10-26&to=2026-11-22",
          ]}
        >
          <PipRoutes />
          <LocationProbe />
        </MemoryRouter>
      </AppShellProviders>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("location-probe")).toHaveTextContent(
        "/products?store=demo_store_eu&from=2026-10-26&to=2026-11-22",
      );
    });

    // Must never send unauthorized_store as source_code query param
    const calledUrls = fetchSpy.mock.calls.map((c) => String(c[0]));
    expect(
      calledUrls.some((u) => u.includes("source_code=unauthorized_store")),
    ).toBe(false);
    expect(calledUrls).toContain("/api/v1/intelligence/context");

    // Store reconciliation notice remains visible until dismissed
    expect(screen.getByText("Store context reconciled")).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", {
        name: "Dismiss store reconciliation notice",
      }),
    );
    expect(
      screen.queryByText("Store context reconciled"),
    ).not.toBeInTheDocument();
  });

  it("disables telemetry nav items dynamically on catalog-only stores with no anchor href (F05) and canonicalizes invalid dates", async () => {
    mockFoundationApi();

    render(
      <AppShellProviders queryClient={createTestQueryClient()}>
        <MemoryRouter
          initialEntries={[
            "/products?store=demo_catalog_only&from=2026-11-20&to=2026-11-01",
          ]}
        >
          <PipRoutes />
          <LocationProbe />
        </MemoryRouter>
      </AppShellProviders>,
    );

    await waitFor(() => {
      expect(
        screen.getByText("Commercial Catalog Mode (No Telemetry Configured)"),
      ).toBeInTheDocument();
    });

    expect(
      screen.getByText("URL parameters recovered safely"),
    ).toBeInTheDocument();

    // Disabled items render as disabled buttons (no href, no navigation)
    const channelsBtn = screen.getByRole("button", { name: /Channels/i });
    const pulseBtn = screen.getByRole("button", { name: /Store Pulse/i });
    expect(channelsBtn).toHaveAttribute("aria-disabled", "true");
    expect(pulseBtn).toHaveAttribute("aria-disabled", "true");
    expect(channelsBtn).not.toHaveAttribute("href");
    expect(pulseBtn).not.toHaveAttribute("href");
  });

  it("clears incompatible comparison IDs, target, and properties when switching to All Stores Catalog (F03)", async () => {
    mockFoundationApi();

    render(
      <AppShellProviders queryClient={createTestQueryClient()}>
        <MemoryRouter
          initialEntries={[
            "/products?store=demo_store_eu&from=2026-10-26&to=2026-11-22&gsc=demo-gsc-eu&ids=10,20&target=10&mode=cohort",
          ]}
        >
          <PipRoutes />
          <LocationProbe />
        </MemoryRouter>
      </AppShellProviders>,
    );

    await waitFor(() => {
      expect(screen.getByText("GSC · GA4 Enabled")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByLabelText("All Stores Catalog"));

    await waitFor(() => {
      expect(screen.getByTestId("location-probe")).toHaveTextContent(
        "/products?store=demo_store_eu&scope=all_stores&from=2026-10-26&to=2026-11-22",
      );
    });
  });

  it("recovers ErrorBoundary cleanly when navigating to a valid route and catches repeated errors (F04)", async () => {
    mockFoundationApi();
    const consoleErrSpy = vi
      .spyOn(console, "error")
      .mockImplementation(() => undefined);

    render(
      <AppShellProviders queryClient={createTestQueryClient()}>
        <MemoryRouter initialEntries={["/crash"]}>
          <AuthGate>
            <Routes>
              <Route element={<PipAppShell />}>
                <Route path="/crash" element={<ThrowingChild />} />
                <Route
                  path="/stewardship"
                  element={<h2>Healthy Stewardship Route</h2>}
                />
                <Route
                  path="/products"
                  element={<h2>Healthy Products Route</h2>}
                />
              </Route>
            </Routes>
          </AuthGate>
        </MemoryRouter>
      </AppShellProviders>,
    );

    await waitFor(() => {
      expect(screen.getByText("Workspace rendering error")).toBeInTheDocument();
    });
    expect(
      screen.getByText("Simulated child rendering failure"),
    ).toBeInTheDocument();

    // Navigating via real React Router link resets the ErrorBoundary
    fireEvent.click(screen.getByRole("link", { name: /Data Stewardship/i }));
    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "Healthy Stewardship Route" }),
      ).toBeInTheDocument();
    });
    expect(
      screen.queryByText("Workspace rendering error"),
    ).not.toBeInTheDocument();

    consoleErrSpy.mockRestore();
  });

  it("renders unauthorized and API error states without substituting fake fixtures", async () => {
    mockFoundationApi({
      contextStatus: 401,
      contextBody: {
        code: "authentication_required",
        detail: "Missing API bearer token",
        request_id: "req-unauth-401",
      },
    });

    render(
      <AppShellProviders queryClient={createTestQueryClient()}>
        <MemoryRouter initialEntries={["/products"]}>
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    await waitFor(() => {
      expect(screen.getByText("Authentication required")).toBeInTheDocument();
    });
    expect(screen.getByText("Missing API bearer token")).toBeInTheDocument();
    expect(screen.getByText("req-unauth-401")).toBeInTheDocument();
    expect(screen.queryByText("Demo EU Store")).not.toBeInTheDocument();
  });

  it("toggles color scheme with localStorage persistence and supports explicit API refresh", async () => {
    const fetchSpy = mockFoundationApi();

    render(
      <AppShellProviders queryClient={createTestQueryClient()}>
        <MemoryRouter initialEntries={["/products"]}>
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    await waitFor(() => {
      expect(screen.getByText("GSC · GA4 Enabled")).toBeInTheDocument();
    });

    const toggleBtn = screen.getByRole("button", {
      name: /Switch to dark color scheme/i,
    });
    fireEvent.click(toggleBtn);
    expect(window.localStorage.getItem(PIP_STORAGE_KEYS.colorScheme)).toBe(
      "dark",
    );

    const burger = screen.getByRole("button", {
      name: /Toggle primary navigation/i,
    });
    fireEvent.click(burger);
    expect(burger).toBeInTheDocument();

    const refreshBtn = screen.getByRole("button", {
      name: "Refresh from API",
    });
    await waitFor(() => {
      expect(refreshBtn).not.toBeDisabled();
    });
    const callsBefore = fetchSpy.mock.calls.length;
    fireEvent.click(refreshBtn);
    await waitFor(() => {
      expect(fetchSpy.mock.calls.length).toBeGreaterThan(callsBefore);
    });
  });

  it("resolves coverage-aligned default window before analytical queries execute with zero provisional today fetch", async () => {
    const contextWithCoverage = {
      ...CONTEXT_PAYLOAD,
      gsc_properties: [
        {
          ...CONTEXT_PAYLOAD.gsc_properties[0],
          reporting_timezone: "America/Los_Angeles",
          coverage_start_date: "2026-09-01",
          coverage_end_date: "2026-12-03",
          coverage_intervals: [{ start: "2026-09-01", end: "2026-12-03" }],
          max_observed_fact_date: "2026-12-03",
          last_succeeded_import_at: "2026-12-07T03:00:00Z",
        },
      ],
      ga4_properties: [
        {
          ...CONTEXT_PAYLOAD.ga4_properties[0],
          reporting_timezone: "Europe/Madrid",
          coverage_start_date: "2026-09-01",
          coverage_end_date: "2026-12-05",
          coverage_intervals: [{ start: "2026-09-01", end: "2026-12-05" }],
          max_observed_fact_date: "2026-12-05",
          last_succeeded_import_at: "2026-12-07T03:10:00Z",
        },
      ],
    };

    const productsFetchUrls: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(
      async (input: RequestInfo | URL) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.includes("/api/v1/auth/me")) {
          return jsonResponse(LOCAL_DEV_AUTH_ME);
        }
        if (url.startsWith("/api/v1/health/live")) {
          return jsonResponse({
            status: "ok",
            service: "Product Intelligence Platform",
            environment: "development",
          });
        }
        if (url.startsWith("/api/v1/health/ready")) {
          return jsonResponse({
            status: "ok",
            database: "ok",
            detail: "All dependencies are healthy.",
          });
        }
        if (url.startsWith("/api/v1/intelligence/context")) {
          return jsonResponse(contextWithCoverage);
        }
        if (url.startsWith("/api/v1/intelligence/products")) {
          productsFetchUrls.push(url);
          return jsonResponse({
            source_code: "demo_store_eu",
            date_from: "2026-11-06",
            date_to: "2026-12-03",
            total: 0,
            limit: 25,
            offset: 0,
            sort_by: "gsc_clicks",
            sort_dir: "desc",
            assortment_scope: "all_catalogue",
            items: [],
            gsc_availability: {
              state: "no_observations_in_window",
              source_kind: "gsc",
              property_code: "demo-gsc-eu",
            },
            ga4_availability: {
              state: "no_observations_in_window",
              source_kind: "ga4",
              property_code: "demo-ga4-eu",
            },
            ads_availability: {
              state: "not_configured",
              source_kind: "google_ads",
              property_code: null,
            },
            quality: {
              warnings: [],
              ambiguous_identity_notes: [],
              grain_limitations: [],
              freshness: {},
            },
          });
        }
        return jsonResponse({ detail: "Not mocked" }, 404);
      },
    );

    render(
      <AppShellProviders queryClient={createTestQueryClient()}>
        <MemoryRouter initialEntries={["/products"]}>
          <PipRoutes />
          <LocationProbe />
        </MemoryRouter>
      </AppShellProviders>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("location-probe")).toHaveTextContent(
        "/products?store=demo_store_eu&from=2026-11-06&to=2026-12-03",
      );
    });

    await waitFor(() => {
      expect(productsFetchUrls.length).toBeGreaterThanOrEqual(1);
    });

    // Every products API fetch must use the coverage-aligned dates (zero provisional "today" fetches)
    for (const url of productsFetchUrls) {
      expect(url).toContain("date_from=2026-11-06");
      expect(url).toContain("date_to=2026-12-03");
    }
  });

  it("preserves explicit partially covered URL dates, shows compact pill, and fixes GA4 provenance latest_data_date", async () => {
    const todayIso = formatLocalIsoDate(new Date());
    const windowFrom = shiftIsoDate(todayIso, -27);
    const covStart = shiftIsoDate(todayIso, -90);
    const gscCovEnd = shiftIsoDate(todayIso, -4);
    const ga4CovEnd = shiftIsoDate(todayIso, -2);
    const ga4MaxFact = shiftIsoDate(todayIso, -3);

    const contextWithCoverage = {
      ...CONTEXT_PAYLOAD,
      gsc_properties: [
        {
          ...CONTEXT_PAYLOAD.gsc_properties[0],
          reporting_timezone: "America/Los_Angeles",
          coverage_start_date: covStart,
          coverage_end_date: gscCovEnd,
          coverage_intervals: [{ start: covStart, end: gscCovEnd }],
          max_observed_fact_date: gscCovEnd,
          last_succeeded_import_at: `${todayIso}T03:00:00Z`,
        },
      ],
      ga4_properties: [
        {
          ...CONTEXT_PAYLOAD.ga4_properties[0],
          currency_code: "EUR",
          reporting_timezone: "Europe/Madrid",
          coverage_start_date: covStart,
          coverage_end_date: ga4CovEnd,
          coverage_intervals: [{ start: covStart, end: ga4CovEnd }],
          max_observed_fact_date: ga4MaxFact,
          last_succeeded_import_at: `${todayIso}T03:10:00Z`,
        },
      ],
    };

    vi.spyOn(globalThis, "fetch").mockImplementation(
      async (input: RequestInfo | URL) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.includes("/api/v1/auth/me")) {
          return jsonResponse(LOCAL_DEV_AUTH_ME);
        }
        if (url.startsWith("/api/v1/health/live")) {
          return jsonResponse({
            status: "ok",
            service: "Product Intelligence Platform",
            environment: "development",
          });
        }
        if (url.startsWith("/api/v1/health/ready")) {
          return jsonResponse({
            status: "ok",
            database: "ok",
            detail: "All dependencies are healthy.",
          });
        }
        if (url.startsWith("/api/v1/intelligence/context")) {
          return jsonResponse(contextWithCoverage);
        }
        if (url.startsWith("/api/v1/analytics/summary")) {
          return jsonResponse({
            property_code: "demo-ga4-eu",
            display_name: "Demo EU GA4",
            currency_code: "EUR",
            time_zone: "Europe/Madrid",
            lifecycle_status: "active",
            date_from: windowFrom,
            date_to: todayIso,
            total_fact_rows: 10,
            matched_fact_rows: 10,
            unmatched_fact_rows: 0,
            ambiguous_fact_rows: 0,
            invalid_fact_rows: 0,
            attributed_observation_coverage: 1,
            attributed_view_coverage: 1,
            reported_totals: {
              items_viewed: 100,
              items_added_to_cart: 10,
              items_purchased: 2,
              item_revenue: "100.00",
            },
            attributed_totals: {
              items_viewed: 100,
              items_added_to_cart: 10,
              items_purchased: 2,
              item_revenue: "100.00",
            },
            unattributed_totals: {
              items_viewed: 0,
              items_added_to_cart: 0,
              items_purchased: 0,
              item_revenue: "0.00",
            },
            quality_warnings: {
              data_loss_from_other_row: false,
              subject_to_thresholding: false,
              has_sampling: false,
              data_truncation_reasons: [],
            },
          });
        }
        if (url.startsWith("/api/v1/analytics/products")) {
          return jsonResponse({
            property_code: "demo-ga4-eu",
            currency_code: "EUR",
            date_from: windowFrom,
            date_to: todayIso,
            total: 0,
            page: 1,
            page_size: 25,
            items: [],
          });
        }
        if (url.startsWith("/api/v1/analytics/daily")) {
          return jsonResponse({
            property_code: "demo-ga4-eu",
            currency_code: "EUR",
            date_from: windowFrom,
            date_to: todayIso,
            points: [],
          });
        }
        return jsonResponse({ detail: "Not mocked" }, 404);
      },
    );

    render(
      <AppShellProviders queryClient={createTestQueryClient()}>
        <MemoryRouter
          initialEntries={[
            `/channels/ga4?store=demo_store_eu&from=${windowFrom}&to=${todayIso}`,
          ]}
        >
          <PipRoutes />
          <LocationProbe />
        </MemoryRouter>
      </AppShellProviders>,
    );

    // Explicit URL dates remain preserved (never overwritten)
    await waitFor(() => {
      expect(screen.getByTestId("location-probe")).toHaveTextContent(
        `/channels/ga4?store=demo_store_eu&from=${windowFrom}&to=${todayIso}`,
      );
    });

    // Compact partial-coverage pill appears and opens ProvenanceDrawer
    const partialPillBtn = await screen.findByRole("button", {
      name: /Partial coverage.*Open provenance details/i,
    });
    fireEvent.click(partialPillBtn);

    expect(
      await screen.findByText("Processed Ingestion Coverage"),
    ).toBeInTheDocument();

    // GA4 Channel Data Availability displays real max_observed_fact_date, NOT requested date_to
    expect(
      await screen.findByText(new RegExp(`Latest date: ${ga4MaxFact}`, "i")),
    ).toBeInTheDocument();
    expect(
      screen.queryByText(new RegExp(`Latest date: ${todayIso}`, "i")),
    ).not.toBeInTheDocument();
  });

  it("preserves null GA4 latest_data_date when processed coverage exists without observed facts", async () => {
    const todayIso = formatLocalIsoDate(new Date());
    const covStart = shiftIsoDate(todayIso, -30);
    const ga4CovEnd = shiftIsoDate(todayIso, -2);
    const windowFrom = shiftIsoDate(ga4CovEnd, -27);

    const contextWithZeroFacts = {
      ...CONTEXT_PAYLOAD,
      gsc_properties: [],
      ga4_properties: [
        {
          ...CONTEXT_PAYLOAD.ga4_properties[0],
          currency_code: "EUR",
          reporting_timezone: "Europe/Madrid",
          coverage_start_date: covStart,
          coverage_end_date: ga4CovEnd,
          coverage_intervals: [{ start: covStart, end: ga4CovEnd }],
          max_observed_fact_date: null,
          last_succeeded_import_at: `${todayIso}T03:10:00Z`,
        },
      ],
    };

    vi.spyOn(globalThis, "fetch").mockImplementation(
      async (input: RequestInfo | URL) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.includes("/api/v1/auth/me")) {
          return jsonResponse(LOCAL_DEV_AUTH_ME);
        }
        if (url.startsWith("/api/v1/health/live")) {
          return jsonResponse({
            status: "ok",
            service: "Product Intelligence Platform",
            environment: "development",
          });
        }
        if (url.startsWith("/api/v1/health/ready")) {
          return jsonResponse({
            status: "ok",
            database: "ok",
            detail: "All dependencies are healthy.",
          });
        }
        if (url.startsWith("/api/v1/intelligence/context")) {
          return jsonResponse(contextWithZeroFacts);
        }
        if (url.startsWith("/api/v1/analytics/summary")) {
          return jsonResponse({
            property_code: "demo-ga4-eu",
            display_name: "Demo EU GA4",
            currency_code: "EUR",
            time_zone: "Europe/Madrid",
            lifecycle_status: "active",
            date_from: windowFrom,
            date_to: ga4CovEnd,
            total_fact_rows: 0,
            matched_fact_rows: 0,
            unmatched_fact_rows: 0,
            ambiguous_fact_rows: 0,
            invalid_fact_rows: 0,
            attributed_observation_coverage: null,
            attributed_view_coverage: null,
            reported_totals: {
              items_viewed: 0,
              items_added_to_cart: 0,
              items_purchased: 0,
              item_revenue: "0.00",
            },
            attributed_totals: {
              items_viewed: 0,
              items_added_to_cart: 0,
              items_purchased: 0,
              item_revenue: "0.00",
            },
            unattributed_totals: {
              items_viewed: 0,
              items_added_to_cart: 0,
              items_purchased: 0,
              item_revenue: "0.00",
            },
            quality_warnings: {
              data_loss_from_other_row: false,
              subject_to_thresholding: false,
              has_sampling: false,
              data_truncation_reasons: [],
            },
          });
        }
        if (url.startsWith("/api/v1/analytics/products")) {
          return jsonResponse({
            property_code: "demo-ga4-eu",
            currency_code: "EUR",
            date_from: windowFrom,
            date_to: ga4CovEnd,
            total: 0,
            page: 1,
            page_size: 25,
            items: [],
          });
        }
        if (url.startsWith("/api/v1/analytics/daily")) {
          return jsonResponse({
            property_code: "demo-ga4-eu",
            currency_code: "EUR",
            date_from: windowFrom,
            date_to: ga4CovEnd,
            points: [],
          });
        }
        return jsonResponse({ detail: "Not mocked" }, 404);
      },
    );

    render(
      <AppShellProviders queryClient={createTestQueryClient()}>
        <MemoryRouter
          initialEntries={[
            `/channels/ga4?store=demo_store_eu&from=${windowFrom}&to=${ga4CovEnd}`,
          ]}
        >
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    const provenanceBtn = await screen.findByRole("button", {
      name: "Provenance",
    });
    fireEvent.click(provenanceBtn);

    expect(await screen.findByText(/Latest date: None/i)).toBeInTheDocument();
    expect(
      screen.queryByText(new RegExp(`Latest date: ${ga4CovEnd}`, "i")),
    ).not.toBeInTheDocument();
    expect(
      screen.getByText(
        new RegExp(`Processed range: ${covStart} → ${ga4CovEnd}`, "i"),
      ),
    ).toBeInTheDocument();
  });
});
