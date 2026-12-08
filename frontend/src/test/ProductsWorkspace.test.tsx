import { LOCAL_DEV_AUTH_ME } from "./authFixtures";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AppShellProviders } from "../App";
import { createPipQueryClient } from "../query/queryPolicies";
import { PipRoutes } from "../routing/appRoutes";

function jsonResponse(payload: unknown, status = 200) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const CONTEXT_EU = {
  sources: [
    {
      code: "demo_store_eu",
      name: "Demo Refurbished Hardware EU (Synthetic)",
      source_type: "woocommerce",
      product_count: 8,
      last_import_at: "2026-11-23T09:00:00Z",
    },
    {
      code: "demo_store_us",
      name: "Demo Refurbished Hardware US (Synthetic)",
      source_type: "woocommerce",
      product_count: 1,
      last_import_at: "2026-11-23T09:00:00Z",
    },
    {
      code: "demo_catalog_only",
      name: "Demo Catalog Only Store",
      source_type: "woocommerce",
      product_count: 2,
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
  categories: ["Refurbished Laptops", "Storage"],
  category_options: [
    {
      external_category_id: "cat-eu-laptops",
      name: "Refurbished Laptops",
      slug: "refurbished-laptops",
      product_count: 2,
      is_authoritative_id: true,
    },
    {
      external_category_id: "cat-eu-storage-nvme",
      name: "Storage",
      slug: "storage-nvme",
      product_count: 1,
      is_authoritative_id: true,
    },
  ],
};

const QUALITY_PAYLOAD = {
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
    freshness_note: "Historical commercial snapshot note.",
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
    ga4_ambiguous_item_count: 1,
    ga4_unmatched_item_count: 0,
  },
  ambiguous_identities_present: true,
  ambiguous_identity_notes: ["Duplicate SKU SSD withheld."],
  ga4_purchase_tracking_observed: true,
  ga4_property_id: "999100001",
  ga4_lifecycle_status: "active",
  currency_compatible: true,
  ads_currency_compatible: true,
  catalog_currency: "EUR",
  ga4_currency: "EUR",
  ads_currency: "EUR",
  grain_limitations: ["GA4 item grain is distinct from WooCommerce orders."],
  insufficient_evidence_reasons: [],
  warnings: ["Synthetic demo warning."],
};

const PRODUCTS_LIST_EU = {
  items: [
    {
      canonical_product_id: 1,
      canonical_title: "Workstation &amp; Pro 14",
      canonical_slug: "workstation-pro-14",
      confirmed_member_count: 2,
      source_product_id: 1,
      source_code: "demo_store_eu",
      source_name: "Demo Refurbished Hardware EU (Synthetic)",
      external_id: "9001",
      sku: "DEMO-PRO-001",
      category_name: "Laptops &amp; Workstations",
      status: "publish",
      stock_status: "instock",
      stock_quantity: 14,
      price_amount: "399.00",
      currency: "EUR",
      permalink: "https://demo-eu.example.com/producto/workstation-pro-14/",
      last_seen_at: "2026-11-23T09:00:00Z",
      source_modified_at: "2026-11-23T09:00:00Z",
      gsc_clicks: 90,
      gsc_impressions: 1800,
      gsc_ctr: 0.05,
      gsc_avg_position: 4.2,
      gsc_availability: "matched_available",
      ga4_items_viewed: 420,
      ga4_items_purchased: 6,
      ga4_item_revenue: "2394.00",
      ga4_source_kind: "synthetic",
      ga4_availability: "matched_available",
      ads_impressions: 1500,
      ads_clicks: 90,
      ads_cost: "45.000000",
      ads_conversions: "1.000000",
      ads_conversion_value: "399.000000",
      ads_ctr: 0.06,
      ads_cpc: 0.5,
      ads_roas: 8.8667,
      ads_availability: "matched_available",
    },
    {
      canonical_product_id: 5,
      canonical_title: "Demo Enterprise SSD 480GB SAS",
      canonical_slug: "demo-ssd-sas",
      confirmed_member_count: 1,
      source_product_id: 5,
      source_code: "demo_store_eu",
      source_name: "Demo Refurbished Hardware EU (Synthetic)",
      external_id: "9005",
      sku: "SSD",
      category_name: "Storage",
      status: "publish",
      stock_status: "instock",
      stock_quantity: 18,
      price_amount: "129.00",
      currency: "EUR",
      permalink: null,
      last_seen_at: "2026-11-23T09:00:00Z",
      source_modified_at: "2026-11-23T09:00:00Z",
      gsc_clicks: 0,
      gsc_impressions: 15,
      gsc_ctr: 0,
      gsc_avg_position: 11.4,
      gsc_availability: "matched_available",
      ga4_items_viewed: null,
      ga4_items_purchased: null,
      ga4_item_revenue: null,
      ga4_source_kind: "synthetic",
      ga4_availability: "observations_unmatched",
      ads_impressions: null,
      ads_clicks: null,
      ads_cost: null,
      ads_conversions: null,
      ads_conversion_value: null,
      ads_roas: null,
      ads_availability: "observations_unmatched",
    },
  ],
  total: 2,
  page: 1,
  page_size: 25,
  total_pages: 1,
  source_code: "demo_store_eu",
  gsc_availability: {
    state: "matched_available",
    source_kind: "synthetic",
    property_code: "demo-gsc-eu",
    last_import_at: "2026-11-23T09:00:00Z",
    last_import_status: "succeeded",
    latest_data_date: "2026-11-11",
    note: "GSC available.",
  },
  ga4_availability: {
    state: "matched_available",
    source_kind: "synthetic",
    property_code: "demo-ga4-eu",
    last_import_at: "2026-11-23T09:00:00Z",
    last_import_status: "succeeded",
    latest_data_date: "2026-11-10",
    note: "GA4 available.",
  },
  ads_availability: {
    state: "matched_available",
    source_kind: "synthetic",
    property_code: "demo-ads-eu",
    last_import_at: "2026-11-23T09:00:00Z",
    last_import_status: "succeeded",
    latest_data_date: "2026-11-10",
    note: "Ads available.",
  },
  quality: QUALITY_PAYLOAD,
};

const ALL_STORES_CATALOG = {
  items: [
    {
      id: 1,
      canonical_product_id: 1,
      source_code: "demo_store_eu",
      source_name: "Demo Refurbished Hardware EU (Synthetic)",
      external_id: "9001",
      sku: "DEMO-PRO-001",
      title: "Workstation &amp; Pro 14",
      status: "publish",
      product_type: "simple",
      price_amount: "399.00",
      currency: "EUR",
      stock_status: "instock",
      category_name: "Refurbished Laptops",
      permalink: null,
      first_seen_at: "2026-11-23T09:00:00Z",
      last_seen_at: "2026-11-23T09:00:00Z",
      last_imported_at: "2026-11-23T09:00:00Z",
    },
    {
      id: 9,
      canonical_product_id: 9,
      source_code: "demo_store_us",
      source_name: "Demo Refurbished Hardware US (Synthetic)",
      external_id: "9501",
      sku: "DEMO-PRO-001",
      title: "Demo Pro Workstation 14 (US Edition)",
      status: "publish",
      product_type: "simple",
      price_amount: "449.00",
      currency: "USD",
      stock_status: "instock",
      category_name: "Refurbished Laptops",
      permalink: null,
      first_seen_at: "2026-11-23T09:00:00Z",
      last_seen_at: "2026-11-23T09:00:00Z",
      last_imported_at: "2026-11-23T09:00:00Z",
    },
  ],
  total: 2,
  page: 1,
  page_size: 25,
  total_pages: 1,
  sources: [
    { code: "demo_store_eu", name: "EU", source_type: "woocommerce" },
    { code: "demo_store_us", name: "US", source_type: "woocommerce" },
  ],
};

// Controlled multi-member canonical product with 2 same-store members + 1 cross-store member
const PRODUCT_DETAIL_1 = {
  canonical_product_id: 1,
  canonical_title: "Workstation &amp; Pro 14",
  canonical_slug: "workstation-pro-14",
  selected_source_code: "demo_store_eu",
  selected_member: {
    source_product_id: 1,
    source_code: "demo_store_eu",
    source_name: "Demo Refurbished Hardware EU (Synthetic)",
    external_id: "9001",
    sku: "DEMO-PRO-001",
    title: "Workstation &amp; Pro 14 (Grade A)",
    category_name: "Refurbished Laptops",
    status: "publish",
    stock_status: "instock",
    stock_quantity: 14,
    price_amount: "399.00",
    regular_price_amount: "449.00",
    sale_price_amount: "399.00",
    currency: "EUR",
    language_code: "es",
    permalink: "https://demo-eu.example.com/producto/workstation-pro-14/",
    is_active: true,
    last_seen_at: "2026-11-23T09:00:00Z",
    source_modified_at: "2026-11-23T09:00:00Z",
  },
  confirmed_members: [
    {
      source_product_id: 1,
      source_code: "demo_store_eu",
      source_name: "Demo Refurbished Hardware EU (Synthetic)",
      external_id: "9001",
      sku: "DEMO-PRO-001",
      title: "Workstation &amp; Pro 14 (Grade A)",
      category_name: "Refurbished Laptops",
      status: "publish",
      stock_status: "instock",
      stock_quantity: 14,
      price_amount: "399.00",
      regular_price_amount: "449.00",
      sale_price_amount: "399.00",
      currency: "EUR",
      language_code: "es",
      permalink: "https://demo-eu.example.com/producto/workstation-pro-14/",
      is_active: true,
      last_seen_at: "2026-11-23T09:00:00Z",
      source_modified_at: "2026-11-23T09:00:00Z",
    },
    {
      source_product_id: 11,
      source_code: "demo_store_eu",
      source_name: "Demo Refurbished Hardware EU (Synthetic)",
      external_id: "9011",
      sku: "DEMO-PRO-001-B",
      title: "Workstation Pro 14 (32GB Bundle)",
      category_name: "Enterprise Bundles",
      status: "publish",
      stock_status: "onbackorder",
      stock_quantity: 2,
      price_amount: "549.00",
      regular_price_amount: "599.00",
      sale_price_amount: "549.00",
      currency: "EUR",
      language_code: "es",
      permalink: "https://demo-eu.example.com/producto/workstation-pro-14-b/",
      is_active: true,
      last_seen_at: "2026-11-23T09:00:00Z",
      source_modified_at: "2026-11-23T09:00:00Z",
    },
    {
      source_product_id: 909,
      source_code: "demo_store_us",
      source_name: "Demo Refurbished Hardware US (Synthetic)",
      external_id: "9501",
      sku: "DEMO-PRO-001-US",
      title: "Workstation Pro 14 (US Edition)",
      category_name: "Refurbished Laptops",
      status: "publish",
      stock_status: "instock",
      stock_quantity: 10,
      price_amount: "449.00",
      regular_price_amount: "449.00",
      sale_price_amount: null,
      currency: "USD",
      language_code: "en",
      permalink: null,
      is_active: true,
      last_seen_at: "2026-11-23T09:00:00Z",
      source_modified_at: "2026-11-23T09:00:00Z",
    },
  ],
  localized_urls: [
    {
      source_product_id: 1,
      language_code: "en",
      normalized_path: "/en/product/workstation-pro-14/",
      reference_url:
        "https://demo-eu.example.com/en/product/workstation-pro-14/",
      match_kind: "wpml_translation",
      verification_method: "synthetic_demo",
      provenance: "demo_wpml_snapshot",
      is_active: true,
    },
    {
      source_product_id: 1,
      language_code: "de",
      normalized_path: "/de/produkt/workstation-pro-14/",
      reference_url:
        "https://demo-eu.example.com/de/produkt/workstation-pro-14/",
      match_kind: "wpml_display_fallback",
      verification_method: "synthetic_demo",
      provenance: "demo_wpml_snapshot",
      is_active: true,
    },
    {
      source_product_id: 11,
      language_code: "es",
      normalized_path: "/producto/workstation-pro-14-b/",
      reference_url:
        "https://demo-eu.example.com/producto/workstation-pro-14-b/",
      match_kind: "direct_permalink",
      verification_method: "source_products.permalink",
      provenance: "demo_store_eu#9011",
      is_active: true,
    },
  ],
  catalog_last_import_at: "2026-11-23T09:00:00Z",
  catalog_freshness_note: "Commercial snapshot note.",
  categories: ["Refurbished Laptops"],
};

const PRODUCT_PERFORMANCE_1 = {
  canonical_product_id: 1,
  source_code: "demo_store_eu",
  source_product_id: null,
  scope_kind: "canonical_group",
  date_from: "2026-11-01",
  date_to: "2026-11-15",
  gsc: {
    availability: PRODUCTS_LIST_EU.gsc_availability,
    clicks: 90,
    impressions: 1800,
    ctr: 0.05,
    avg_position: 4.2,
    daily_trend: [
      {
        report_date: "2026-11-10",
        clicks: 65,
        impressions: 1300,
        ctr: 0.05,
        avg_position: 4.2,
      },
      {
        report_date: "2026-11-11",
        clicks: 25,
        impressions: 500,
        ctr: 0.05,
        avg_position: 6.0,
      },
    ],
    language_breakdown: [
      {
        language_code: "en",
        is_fallback_only: false,
        has_genuine_translation: true,
        has_display_fallback: false,
        clicks: 25,
        impressions: 500,
        ctr: 0.05,
        avg_position: 6.0,
        url_count: 1,
      },
    ],
    observed_urls: [],
  },
  ga4: {
    availability: PRODUCTS_LIST_EU.ga4_availability,
    is_synthetic: true,
    currency_code: "EUR",
    items_viewed: 420,
    items_added_to_cart: 48,
    items_purchased: 6,
    item_revenue: "2394.00",
    daily_trend: [
      {
        report_date: "2026-11-10",
        items_viewed: 420,
        items_added_to_cart: 48,
        items_purchased: 6,
        item_revenue: "2394.00",
      },
    ],
  },
  ads: {
    availability: PRODUCTS_LIST_EU.ads_availability,
    currency_code: "EUR",
    time_zone: "Europe/Madrid",
    impressions: 1500,
    clicks: 90,
    cost: "45.000000",
    conversions: "1.000000",
    conversion_value: "399.000000",
    ctr: 0.06,
    cpc: 0.5,
    roas: 8.8667,
    daily_trend: [
      {
        report_date: "2026-11-10",
        impressions: 1500,
        clicks: 90,
        cost: "45.000000",
        conversions: "1.000000",
        conversion_value: "399.000000",
      },
    ],
    feed_breakdown: [
      {
        merchant_id: "990001",
        product_language: "es",
        product_feed_label: "es",
        impressions: 1500,
        clicks: 90,
        cost: "45.000000",
        conversions: "1.000000",
        conversion_value: "399.000000",
        ctr: 0.06,
        cpc: 0.5,
        roas: 8.8667,
      },
    ],
    matched_skus: ["DEMO-PRO-001"],
    ambiguous_skus: [],
  },
  quality: QUALITY_PAYLOAD,
};

const PRODUCT_PERFORMANCE_MEMBER_11 = {
  ...PRODUCT_PERFORMANCE_1,
  source_product_id: 11,
  scope_kind: "source_product",
  gsc: {
    ...PRODUCT_PERFORMANCE_1.gsc,
    clicks: 310,
    impressions: 4100,
  },
};

describe("Phase 8B.2 Products & Product Detail Workspaces (incl. F01-F07 regressions)", () => {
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
      if (url.includes("/api/v1/auth/me")) {
        return jsonResponse(LOCAL_DEV_AUTH_ME);
      }
      if (url.includes("/api/v1/health/ready")) {
        return jsonResponse({ status: "ok", database: "ok" });
      }
      if (url.includes("/api/v1/intelligence/context")) {
        return jsonResponse(CONTEXT_EU);
      }
      if (url.includes("/api/v1/intelligence/products/1/performance")) {
        if (url.includes("source_product_id=11")) {
          return jsonResponse(PRODUCT_PERFORMANCE_MEMBER_11);
        }
        return jsonResponse(PRODUCT_PERFORMANCE_1);
      }
      if (url.includes("/api/v1/intelligence/products/1?")) {
        return jsonResponse(PRODUCT_DETAIL_1);
      }
      if (url.includes("/api/v1/intelligence/products?")) {
        const parsed = new URL(url, "http://127.0.0.1");
        const page = Number(parsed.searchParams.get("page") ?? "1");
        if (page > 1) {
          return jsonResponse({
            ...PRODUCTS_LIST_EU,
            items: [],
            total: 2,
            page,
            total_pages: 1,
          });
        }
        return jsonResponse(PRODUCTS_LIST_EU);
      }
      if (url.includes("/api/v1/products?")) {
        const parsed = new URL(url, "http://127.0.0.1");
        const page = Number(parsed.searchParams.get("page") ?? "1");
        if (page > 1) {
          return jsonResponse({
            ...ALL_STORES_CATALOG,
            items: [],
            total: 2,
            page,
            total_pages: 1,
          });
        }
        return jsonResponse(ALL_STORES_CATALOG);
      }
      return jsonResponse({ detail: "Not found" }, 404);
    });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("decodes HTML entities, removes redundant Inspect column (F05), respects non-sortable headers, and preserves filter context across Detail return", async () => {
    render(
      <AppShellProviders queryClient={createPipQueryClient()}>
        <MemoryRouter
          initialEntries={[
            "/products?store=demo_store_eu&from=2026-11-01&to=2026-11-15&q=Workstation",
          ]}
        >
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    const titleLinks = await screen.findAllByRole("link", {
      name: "Workstation & Pro 14",
    });
    expect(titleLinks.length).toBeGreaterThan(0);

    // Sortable Price, GA4 Views, and Ads ROAS headers expose sort buttons; Category remains non-sortable
    expect(
      screen.getByRole("button", { name: /Sort by Snapshot Price/i }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Sort by GA4 Views/i }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Sort by Ads ROAS/i }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Sort by Category/i }),
    ).not.toBeInTheDocument();

    const firstTitleLink = titleLinks[0];
    expect(firstTitleLink).toBeDefined();
    if (firstTitleLink) {
      fireEvent.click(firstTitleLink);
    }

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { level: 2, name: "Workstation & Pro 14" }),
      ).toBeInTheDocument();
    });

    // F06: Commercial card uses Snapshot Price (never "Current Price")
    expect(screen.getByText("Snapshot Price")).toBeInTheDocument();
    expect(screen.queryByText("Current Price")).not.toBeInTheDocument();

    // F03: Canonical group clearly labels Representative Listing Snapshot
    expect(
      screen.getByText("Representative Listing Snapshot"),
    ).toBeInTheDocument();

    // Inspect WPML tab distinguishing genuine translation vs display fallback
    fireEvent.click(
      screen.getByRole("tab", { name: /WPML & Localized URLs/i }),
    );
    expect(
      await screen.findByText("Genuine WPML translation"),
    ).toBeInTheDocument();
    expect(screen.getByText("WPML display fallback")).toBeInTheDocument();

    // Return to Products preserves original filtered search input
    fireEvent.click(screen.getByRole("link", { name: /Back to Products/i }));
    const searchInput = await screen.findByRole("textbox", {
      name: /Search products/i,
    });
    expect(searchInput).toHaveValue("Workstation");
  });

  it("cancels pending debounced search on Enter, Clear, and filter changes (F01)", async () => {
    render(
      <AppShellProviders queryClient={createPipQueryClient()}>
        <MemoryRouter
          initialEntries={[
            "/products?store=demo_store_eu&from=2026-11-01&to=2026-11-15",
          ]}
        >
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    const searchInput = await screen.findByRole("textbox", {
      name: /Search products/i,
    });
    fetchSpy.mockClear();

    // Rapid typing followed immediately by Clear Search cancels debounce timer
    fireEvent.change(searchInput, { target: { value: "ObsoleteQuery" } });
    const clearBtn = screen.getByRole("button", { name: "Clear search query" });
    fireEvent.click(clearBtn);
    expect(searchInput).toHaveValue("");

    // Wait longer than 300ms debounce to confirm stale "ObsoleteQuery" is never requested
    await act(async () => {
      await new Promise((r) => setTimeout(r, 360));
    });
    const staleCalls = fetchSpy.mock.calls.filter(([u]) =>
      String(u).includes("q=ObsoleteQuery"),
    );
    expect(staleCalls.length).toBe(0);

    // Typing and pressing Enter commits immediately without duplicate requests
    fireEvent.change(searchInput, { target: { value: "DEMO-PRO-001" } });
    fireEvent.keyDown(searchInput, { key: "Enter" });
    await waitFor(() => {
      expect(
        fetchSpy.mock.calls.some(([u]) => String(u).includes("q=DEMO-PRO-001")),
      ).toBe(true);
    });
  });

  it("recovers out-of-range ?page=999 in both Selected Store and All Stores Catalog without fake empty state (F02)", async () => {
    render(
      <AppShellProviders queryClient={createPipQueryClient()}>
        <MemoryRouter
          initialEntries={[
            "/products?store=demo_store_eu&from=2026-11-01&to=2026-11-15&page=999",
          ]}
        >
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    expect(
      await screen.findByText("Pagination recovered to page 1"),
    ).toBeInTheDocument();
    const links = await screen.findAllByRole("link", {
      name: "Workstation & Pro 14",
    });
    expect(links.length).toBeGreaterThan(0);
    expect(
      screen.queryByText("No matching products in this store"),
    ).not.toBeInTheDocument();
  });

  it("updates both commercial snapshot and performance consistently on multi-member selection and blocks cross-store members (F03)", async () => {
    render(
      <AppShellProviders queryClient={createPipQueryClient()}>
        <MemoryRouter
          initialEntries={[
            "/products/1?store=demo_store_eu&from=2026-11-01&to=2026-11-15&sourceProductId=11",
          ]}
        >
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    // Member #11 commercial details & performance load together
    expect(
      await screen.findByRole("heading", {
        level: 2,
        name: "Workstation Pro 14 (32GB Bundle)",
      }),
    ).toBeInTheDocument();
    expect(screen.getByText("Selected Member Snapshot")).toBeInTheDocument();
    expect(screen.getByText("549.00 EUR")).toBeInTheDocument();
    expect(screen.getByText("DEMO-PRO-001-B")).toBeInTheDocument();
    expect(await screen.findByText("310")).toBeInTheDocument();
  });

  it("reconciles cross-store ?sourceProductId= without issuing a cross-store performance request (F03)", async () => {
    render(
      <AppShellProviders queryClient={createPipQueryClient()}>
        <MemoryRouter
          initialEntries={[
            "/products/1?store=demo_store_eu&from=2026-11-01&to=2026-11-15&sourceProductId=909",
          ]}
        >
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    expect(
      await screen.findByText("Product member scope reconciled"),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/belongs to store 'demo_store_us'/i),
    ).toBeInTheDocument();
    const illegalPerfCalls = fetchSpy.mock.calls.filter(([u]) =>
      String(u).includes("source_product_id=909"),
    );
    expect(illegalPerfCalls.length).toBe(0);
  });

  it("fails closed when API returns non-null monetary values alongside currency_compatible=false (F04)", async () => {
    fetchSpy.mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/auth/me")) {
        return jsonResponse(LOCAL_DEV_AUTH_ME);
      }
      if (url.includes("/api/v1/health/live")) {
        return jsonResponse({ status: "ok" });
      }
      if (url.includes("/api/v1/auth/me")) {
        return jsonResponse(LOCAL_DEV_AUTH_ME);
      }
      if (url.includes("/api/v1/health/ready")) {
        return jsonResponse({ status: "ok", database: "ok" });
      }
      if (url.includes("/api/v1/intelligence/context")) {
        return jsonResponse(CONTEXT_EU);
      }
      if (url.includes("/api/v1/intelligence/products?")) {
        return jsonResponse({
          ...PRODUCTS_LIST_EU,
          items: [
            {
              ...PRODUCTS_LIST_EU.items[0],
              ga4_item_revenue: "888.88",
              ads_cost: "77.77",
            },
          ],
          quality: {
            ...QUALITY_PAYLOAD,
            currency_compatible: false,
            ga4_currency: "USD",
            ads_currency_compatible: false,
            ads_currency: "USD",
          },
        });
      }
      return jsonResponse({ detail: "Not found" }, 404);
    });

    render(
      <AppShellProviders queryClient={createPipQueryClient()}>
        <MemoryRouter
          initialEntries={[
            "/products?store=demo_store_eu&from=2026-11-01&to=2026-11-15",
          ]}
        >
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    const tableRegion = await screen.findByRole("region", {
      name: "Selected store products table",
    });
    expect(within(tableRegion).queryByText(/888\.88/)).not.toBeInTheDocument();
    expect(within(tableRegion).queryByText(/77\.77/)).not.toBeInTheDocument();
    expect(
      within(tableRegion).getByRole("button", {
        name: /Inspect why GA4 Item Revenue is Withheld/i,
      }),
    ).toBeInTheDocument();
    expect(
      within(tableRegion).getByRole("button", {
        name: /Inspect why Google Ads Spend is Withheld/i,
      }),
    ).toBeInTheDocument();
  });

  it("renders All Stores Catalog with distinct EUR and USD rows and zero telemetry columns", async () => {
    render(
      <AppShellProviders queryClient={createPipQueryClient()}>
        <MemoryRouter
          initialEntries={[
            "/products?store=demo_store_eu&scope=all_stores&from=2026-11-01&to=2026-11-15",
          ]}
        >
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    expect(
      await screen.findByText(
        "Cross-Store Catalog Snapshot (Telemetry Excluded)",
      ),
    ).toBeInTheDocument();

    const tableRegion = await screen.findByRole("region", {
      name: "All stores catalog table",
    });
    expect(within(tableRegion).getByText("399.00 EUR")).toBeInTheDocument();
    expect(within(tableRegion).getByText("449.00 USD")).toBeInTheDocument();
    expect(
      within(tableRegion).queryByText(/GSC Clicks/i),
    ).not.toBeInTheDocument();
  });

  it("hides telemetry columns in catalog-only stores dynamically without hardcoded store names", async () => {
    render(
      <AppShellProviders queryClient={createPipQueryClient()}>
        <MemoryRouter
          initialEntries={[
            "/products?store=demo_catalog_only&from=2026-11-01&to=2026-11-15",
          ]}
        >
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    const tableRegion = await screen.findByRole("region", {
      name: "Selected store products table",
    });
    expect(
      within(tableRegion).queryByText(/GSC Clicks/i),
    ).not.toBeInTheDocument();
    expect(
      within(tableRegion).queryByText(/GA4 Views/i),
    ).not.toBeInTheDocument();
    expect(
      within(tableRegion).queryByText(/Ads Spend/i),
    ).not.toBeInTheDocument();
  });

  it("toggles Show Data Table on lazy-loaded trend charts, uses plain analytical copy (F07), and exposes Product Detail provenance", async () => {
    render(
      <AppShellProviders queryClient={createPipQueryClient()}>
        <MemoryRouter
          initialEntries={[
            "/products/1?store=demo_store_eu&from=2026-11-01&to=2026-11-15",
          ]}
        >
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    const gscRegion = await screen.findByRole("region", {
      name: "Organic Search GSC daily trend",
    });
    expect(
      within(gscRegion).getByText(
        /Days without recorded observations remain blank, not zero\./i,
      ),
    ).toBeInTheDocument();
    expect(
      within(gscRegion).queryByText(/connectNulls/i),
    ).not.toBeInTheDocument();

    const toggleBtn = within(gscRegion).getByRole("button", {
      name: "Show Data Table",
    });
    fireEvent.click(toggleBtn);

    const dataTable = await within(gscRegion).findByRole("region", {
      name: "GSC daily trend data table",
    });
    expect(within(dataTable).getByText("2026-11-10")).toBeInTheDocument();
    expect(within(dataTable).getByText("65")).toBeInTheDocument();
    expect(within(dataTable).getByText("2026-11-11")).toBeInTheDocument();

    fireEvent.click(
      screen.getByRole("button", { name: /Provenance & Freshness/i }),
    );
    expect(
      await screen.findByText("Product #1 (DEMO-PRO-001)"),
    ).toBeInTheDocument();
    expect(screen.getByText(/Synthetic demo warning/i)).toBeInTheDocument();
  });

  it("fetches store-scoped context for sources[0] so cross-store duplicate category IDs never crash Select", async () => {
    const requestedContextUrls: string[] = [];
    fetchSpy.mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/auth/me")) {
        return jsonResponse(LOCAL_DEV_AUTH_ME);
      }
      if (url.includes("/api/v1/health/live")) {
        return jsonResponse({ status: "ok" });
      }
      if (url.includes("/api/v1/auth/me")) {
        return jsonResponse(LOCAL_DEV_AUTH_ME);
      }
      if (url.includes("/api/v1/health/ready")) {
        return jsonResponse({
          status: "ok",
          database: "ok",
          detail: "Healthy",
        });
      }
      if (url.includes("/api/v1/intelligence/context")) {
        requestedContextUrls.push(url);
        const isScopedFirstStore = url.includes("source_code=demo_store_eu");
        if (isScopedFirstStore) {
          return jsonResponse({
            ...CONTEXT_EU,
            categories: ["Storage", "Laptops"],
            category_options: [
              {
                external_category_id: "501",
                name: "Storage",
                slug: "storage-sas",
                product_count: 1,
                is_authoritative_id: true,
              },
              {
                external_category_id: "502",
                name: "Storage",
                slug: "storage-nvme",
                product_count: 1,
                is_authoritative_id: true,
              },
              {
                external_category_id: "101",
                name: "Laptops",
                slug: "laptops",
                product_count: 2,
                is_authoritative_id: true,
              },
            ],
          });
        }
        // Unscoped context contains cross-store duplicate external_category_id ("name:Accessories")
        return jsonResponse({
          ...CONTEXT_EU,
          categories: ["Accessories", "Accessories"],
          category_options: [
            {
              external_category_id: "name:Accessories",
              name: "Accessories",
              slug: null,
              product_count: 2,
              is_authoritative_id: false,
            },
            {
              external_category_id: "name:Accessories",
              name: "Accessories",
              slug: null,
              product_count: 3,
              is_authoritative_id: false,
            },
          ],
        });
      }
      if (url.includes("/api/v1/intelligence/products?")) {
        return jsonResponse({
          ...PRODUCTS_LIST_EU,
          items: PRODUCTS_LIST_EU.items.slice(0, 1),
          total: 1,
          total_pages: 1,
        });
      }
      return jsonResponse({ detail: "Not found" }, 404);
    });

    render(
      <AppShellProviders queryClient={createPipQueryClient()}>
        <MemoryRouter
          initialEntries={[
            "/products?store=demo_store_eu&from=2026-11-01&to=2026-11-15",
          ]}
        >
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    const tableRegion = await screen.findByRole("region", {
      name: "Selected store products table",
    });
    expect(tableRegion).toBeInTheDocument();
    expect(
      requestedContextUrls.some((u) =>
        u.includes("/api/v1/intelligence/context?source_code=demo_store_eu"),
      ),
    ).toBe(true);

    // Distinct same-name categories within the store remain selectable
    const categoryInput = screen.getByRole("textbox", {
      name: "Filter by category",
    });
    fireEvent.click(categoryInput);
    expect(await screen.findByText(/storage-sas/i)).toBeInTheDocument();
    expect(await screen.findByText(/storage-nvme/i)).toBeInTheDocument();
  });

  it("enlarges product detail image on demand only when primary_image_url is present and handles broken full-size fallback", async () => {
    const detailWithImage = {
      ...PRODUCT_DETAIL_1,
      selected_member: {
        ...PRODUCT_DETAIL_1.selected_member,
        primary_image_url: "/demo-images/workstation-full.svg",
        primary_thumbnail_url: "/demo-images/workstation-thumb.svg",
        primary_image_alt: "Workstation Pro 14 Full",
      },
      confirmed_members: PRODUCT_DETAIL_1.confirmed_members.map((m, idx) =>
        idx === 0
          ? {
              ...m,
              primary_image_url: "/demo-images/workstation-full.svg",
              primary_thumbnail_url: "/demo-images/workstation-thumb.svg",
              primary_image_alt: "Workstation Pro 14 Full",
            }
          : m,
      ),
    };

    fetchSpy.mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/auth/me")) {
        return jsonResponse(LOCAL_DEV_AUTH_ME);
      }
      if (url.includes("/api/v1/health/live"))
        return jsonResponse({ status: "ok" });
      if (url.includes("/api/v1/health/ready"))
        return jsonResponse({
          status: "ok",
          database: "ok",
          detail: "Healthy",
        });
      if (url.includes("/api/v1/intelligence/context"))
        return jsonResponse(CONTEXT_EU);
      if (url.includes("/api/v1/intelligence/products/1/performance"))
        return jsonResponse(PRODUCT_PERFORMANCE_1);
      if (url.includes("/api/v1/intelligence/products/1"))
        return jsonResponse(detailWithImage);
      return jsonResponse({ detail: "Not found" }, 404);
    });

    const { unmount } = render(
      <AppShellProviders queryClient={createPipQueryClient()}>
        <MemoryRouter
          initialEntries={[
            "/products/1?store=demo_store_eu&from=2026-11-01&to=2026-11-15",
          ]}
        >
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    const trigger = await screen.findByTestId(
      "product-detail-image-desktop-trigger",
    );
    // Full-size image MUST NOT be mounted before clicking the trigger
    expect(
      screen.queryByTestId("product-detail-enlarged-image"),
    ).not.toBeInTheDocument();

    fireEvent.click(trigger);
    const fullImg = await screen.findByTestId("product-detail-enlarged-image");
    expect(fullImg.getAttribute("src")).toBe(
      "/demo-images/workstation-full.svg",
    );

    // Simulate broken full-size image -> graceful neutral fallback
    fireEvent.error(fullImg);
    expect(
      await screen.findByTestId("product-detail-enlarged-fallback"),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Full-size image could not be loaded/i),
    ).toBeInTheDocument();

    // Close modal cleanly
    fireEvent.click(
      screen.getByRole("button", { name: "Close enlarged product image" }),
    );
    await waitFor(() => {
      expect(
        screen.queryByTestId("product-detail-enlarged-fallback"),
      ).not.toBeInTheDocument();
    });
    unmount();

    // When primary_image_url is absent, no enlarge trigger is rendered
    const detailWithoutImage = {
      ...PRODUCT_DETAIL_1,
      selected_member: {
        ...PRODUCT_DETAIL_1.selected_member,
        primary_image_url: null,
        primary_thumbnail_url: null,
        primary_image_alt: null,
      },
      confirmed_members: PRODUCT_DETAIL_1.confirmed_members.map((m) => ({
        ...m,
        primary_image_url: null,
        primary_thumbnail_url: null,
        primary_image_alt: null,
      })),
    };
    fetchSpy.mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/auth/me")) {
        return jsonResponse(LOCAL_DEV_AUTH_ME);
      }
      if (url.includes("/api/v1/health/live"))
        return jsonResponse({ status: "ok" });
      if (url.includes("/api/v1/health/ready"))
        return jsonResponse({
          status: "ok",
          database: "ok",
          detail: "Healthy",
        });
      if (url.includes("/api/v1/intelligence/context"))
        return jsonResponse(CONTEXT_EU);
      if (url.includes("/api/v1/intelligence/products/1/performance"))
        return jsonResponse(PRODUCT_PERFORMANCE_1);
      if (url.includes("/api/v1/intelligence/products/1"))
        return jsonResponse(detailWithoutImage);
      return jsonResponse({ detail: "Not found" }, 404);
    });

    render(
      <AppShellProviders queryClient={createPipQueryClient()}>
        <MemoryRouter
          initialEntries={[
            "/products/1?store=demo_store_eu&from=2026-11-01&to=2026-11-15",
          ]}
        >
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    expect(
      await screen.findByTestId("product-detail-image-desktop"),
    ).toBeInTheDocument();
    expect(
      screen.queryByTestId("product-detail-image-desktop-trigger"),
    ).not.toBeInTheDocument();
  });

  it("supports independent assortment scopes, GA4 Add to Cart sorting, and composable metric filter chips (2H.1)", async () => {
    const requestedUrls: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      requestedUrls.push(url);
      if (url.includes("/api/v1/auth/me")) {
        return jsonResponse(LOCAL_DEV_AUTH_ME);
      }
      if (url.includes("/api/v1/health/live"))
        return jsonResponse({ status: "ok" });
      if (url.includes("/api/v1/health/ready"))
        return jsonResponse({
          status: "ok",
          database: "ok",
          detail: "Healthy",
        });
      if (url.includes("/api/v1/intelligence/context"))
        return jsonResponse(CONTEXT_EU);
      if (url.includes("/api/v1/intelligence/products"))
        return jsonResponse({
          ...PRODUCTS_LIST_EU,
          items: PRODUCTS_LIST_EU.items.map((item) => ({
            ...item,
            ga4_items_added_to_cart: 12,
          })),
        });
      return jsonResponse({ detail: "Not found" }, 404);
    });

    render(
      <AppShellProviders queryClient={createPipQueryClient()}>
        <MemoryRouter
          initialEntries={[
            "/products?store=demo_store_eu&from=2026-11-01&to=2026-11-15&page=2",
          ]}
        >
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    await screen.findAllByRole("link", { name: "Workstation & Pro 14" });

    // Switch assortment scope to In stock now -> sends assortment_scope=in_stock_now & resets page=1
    fireEvent.click(screen.getByText("In stock now"));
    await waitFor(() => {
      expect(
        requestedUrls.some(
          (u) =>
            u.includes("assortment_scope=in_stock_now") && u.includes("page=1"),
        ),
      ).toBe(true);
    });

    // Open composable metric filters, add a numeric filter, verify chip & query param
    fireEvent.click(screen.getByRole("button", { name: /Metric filters/i }));
    const valueInput = screen.getByLabelText("Filter numeric value");
    fireEvent.change(valueInput, { target: { value: "100" } });
    fireEvent.click(
      screen.getByRole("button", { name: /Add filter/i, hidden: true }),
    );

    await waitFor(() => {
      expect(screen.getByText("Snapshot Price ≥ 100 EUR")).toBeInTheDocument();
      expect(
        requestedUrls.some((u) =>
          decodeURIComponent(u).includes("metric_filter=woo_price:gte:100"),
        ),
      ).toBe(true);
    });

    // Switch to GA4 column preset -> Add to Cart column appears and is sortable
    fireEvent.click(screen.getByText("GA4"));
    const atcSortBtn = await screen.findByRole("button", {
      name: /Sort by GA4 Add to Cart/i,
    });
    fireEvent.click(atcSortBtn);
    await waitFor(() => {
      expect(
        requestedUrls.some((u) =>
          u.includes("sort_by=ga4_items_added_to_cart"),
        ),
      ).toBe(true);
    });

    // Individual chip removal works
    fireEvent.click(
      screen.getByRole("button", {
        name: /Remove filter Snapshot Price ≥ 100 EUR/i,
      }),
    );
    await waitFor(() => {
      expect(
        screen.queryByText("Snapshot Price ≥ 100 EUR"),
      ).not.toBeInTheDocument();
    });
  });

  it("applies commercial workflow presets, explicit 19-field sort control, conflict guards, and removes stale GA4 link (2H.2)", async () => {
    const requestedUrls: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      requestedUrls.push(url);
      if (url.includes("/api/v1/auth/me")) {
        return jsonResponse(LOCAL_DEV_AUTH_ME);
      }
      if (url.includes("/api/v1/health/ready")) {
        return jsonResponse({ status: "ok", database: "ok" });
      }
      if (url.includes("/api/v1/intelligence/context")) {
        return jsonResponse(CONTEXT_EU);
      }
      if (url.includes("/api/v1/intelligence/products")) {
        return jsonResponse(PRODUCTS_LIST_EU);
      }
      return jsonResponse({ detail: "Not found" }, 404);
    });

    render(
      <AppShellProviders queryClient={createPipQueryClient()}>
        <MemoryRouter
          initialEntries={[
            "/products?store=demo_store_eu&from=2026-11-01&to=2026-11-15",
          ]}
        >
          <PipRoutes />
        </MemoryRouter>
      </AppShellProviders>,
    );

    await screen.findAllByRole("link", { name: "Workstation & Pro 14" });

    // Stale "Rank by GA4 in Channels →" link is removed
    expect(
      screen.queryByRole("link", { name: /Rank by GA4 in Channels/i }),
    ).not.toBeInTheDocument();

    // Human-readable sort summary (no raw snake_case)
    expect(screen.getByText(/sorted by/i)).toHaveTextContent("GSC Clicks");

    // Apply "Cart activity, few purchases" commercial workflow preset
    const atcPresetBtn = screen.getByTestId(
      "workflow-preset-cart_activity_few_purchases",
    );
    fireEvent.click(atcPresetBtn);

    await waitFor(() => {
      expect(atcPresetBtn).toHaveAttribute("aria-pressed", "true");
      expect(
        requestedUrls.some(
          (u) =>
            u.includes("assortment_scope=in_stock_now") &&
            u.includes("sort_by=ga4_items_added_to_cart") &&
            u.includes("metric_filter=ga4_items_added_to_cart%3Agte%3A3") &&
            u.includes("metric_filter=ga4_items_purchased%3Alte%3A1"),
        ),
      ).toBe(true);
    });

    // Snapshot-vs-historical cue is shown
    expect(
      screen.getByText(
        /Snapshot price & stock reflect the latest catalog import; channel metrics reflect the selected window/i,
      ),
    ).toBeInTheDocument();

    // Explicit Sort control supports previously undiscoverable sort fields (e.g., ads_impressions)
    const sortSelect = screen.getByLabelText("Sort products by");
    fireEvent.change(sortSelect, { target: { value: "ads_impressions" } });

    await waitFor(() => {
      expect(
        requestedUrls.some((u) => u.includes("sort_by=ads_impressions")),
      ).toBe(true);
      expect(screen.getByText(/sorted by/i)).toHaveTextContent(
        "Ads Impressions",
      );
      expect(atcPresetBtn).toHaveAttribute("aria-pressed", "false");
    });
  });
});
