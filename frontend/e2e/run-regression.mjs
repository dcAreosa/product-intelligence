import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import AxeBuilder from "@axe-core/playwright";
import { chromium } from "playwright";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const BASE = (process.env.E2E_BASE_URL ?? "http://127.0.0.1:5175").replace(
  /\/$/,
  "",
);
const OUT_DIR = path.resolve(
  process.env.E2E_OUTPUT_DIR ?? path.join(__dirname, "..", "e2e-artifacts"),
);
fs.mkdirSync(OUT_DIR, { recursive: true });

function resolveExecutablePath() {
  if (process.env.PLAYWRIGHT_CHROME_PATH) {
    return process.env.PLAYWRIGHT_CHROME_PATH;
  }
  if (fs.existsSync("/usr/bin/google-chrome")) {
    return "/usr/bin/google-chrome";
  }
  return undefined;
}

const executablePath = resolveExecutablePath();
const browser = await chromium.launch({
  ...(executablePath ? { executablePath } : {}),
  args: ["--no-sandbox", "--disable-dev-shm-usage"],
});

const WINDOW_QUERY = "from=2026-10-01&to=2026-11-29";
const scenarioResults = [];
let failedCount = 0;

async function runAxeAndOverflowChecks(page, { shotName } = {}) {
  // Wait for any Mantine modal/drawer fade-in transition to reach full opacity before Axe contrast checks
  await page
    .waitForFunction(() => {
      const dialogs = document.querySelectorAll('[role="dialog"]');
      return [...dialogs].every((el) => {
        const opacity = Number.parseFloat(getComputedStyle(el).opacity);
        return Number.isNaN(opacity) || opacity >= 0.99;
      });
    })
    .catch(() => {});

  const overflow = await page.evaluate(() => ({
    docScrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
    url: window.location.pathname + window.location.search,
  }));
  const overflowPx = Math.max(0, overflow.docScrollWidth - overflow.innerWidth);
  assert.equal(
    overflowPx,
    0,
    `Expected 0 px horizontal document overflow on ${shotName ?? overflow.url}, got ${overflowPx}px`,
  );

  const axe = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"])
    .analyze();

  // Strict zero-violation WCAG 2.2 AA acceptance gate across ALL severities
  assert.equal(
    axe.violations.length,
    0,
    `Axe violations on ${shotName ?? overflow.url}: ${JSON.stringify(
      axe.violations.map((v) => ({
        id: v.id,
        impact: v.impact,
        nodes: v.nodes.length,
        help: v.help,
      })),
    )}`,
  );

  if (shotName) {
    const shotPath = path.join(OUT_DIR, `${shotName}.png`);
    await page.screenshot({ path: shotPath, fullPage: false });
  }

  return {
    finalUrl: overflow.url,
    horizontalDocOverflowPx: overflowPx,
    axeViolations: axe.violations.map((v) => ({
      id: v.id,
      impact: v.impact,
      nodes: v.nodes.length,
      help: v.help,
    })),
  };
}

const E2E_FILTER = process.env.E2E_FILTER ?? "";

async function runScenario(name, kind, viewport, fn) {
  if (E2E_FILTER && !name.includes(E2E_FILTER)) {
    return;
  }
  const ctx = await browser.newContext({ viewport });
  const page = await ctx.newPage();
  page.setDefaultTimeout(12000);
  const consoleErrors = [];
  const pageErrors = [];
  const apiStatuses = [];

  page.on("pageerror", (e) => pageErrors.push(String(e)));
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("response", (res) => {
    if (res.url().includes("/api/v1/")) {
      apiStatuses.push({
        url: res.url().replace(BASE, ""),
        status: res.status(),
      });
    }
  });

  try {
    const details = await fn(page, { consoleErrors, pageErrors, apiStatuses });
    console.log(`[PASS] ${name}`);
    scenarioResults.push({
      name,
      kind,
      viewport: `${viewport.width}x${viewport.height}`,
      status: "PASS",
      consoleErrors,
      pageErrors,
      apiCalls: apiStatuses.length,
      ...details,
    });
  } catch (err) {
    failedCount += 1;
    const msg = err instanceof Error ? err.message : String(err);
    console.error(`[FAIL] ${name}: ${msg.split("\n")[0]}`);
    scenarioResults.push({
      name,
      kind,
      viewport: `${viewport.width}x${viewport.height}`,
      status: "FAIL",
      error: msg,
      consoleErrors,
      pageErrors,
      apiStatuses,
    });
  } finally {
    await ctx.close();
  }
}

// =============================================================================
// Phase 8B.1 Preserved Foundation Scenarios (adapted to live 8B.2 Products)
// =============================================================================

await runScenario(
  "01-initial-products-1920",
  "real-synthetic-api",
  { width: 1920, height: 1080 },
  async (page, { consoleErrors, pageErrors, apiStatuses }) => {
    await page.goto(`${BASE}/?${WINDOW_QUERY}`, { waitUntil: "networkidle" });
    await page
      .getByText("GSC · GA4 · Ads Enabled")
      .waitFor({ state: "visible" });
    await page
      .getByRole("link", { name: "Demo Pro Workstation 14 (Refurbished)" })
      .first()
      .waitFor({ state: "visible" });

    const url = new URL(page.url());
    assert.equal(url.pathname, "/products");
    assert.equal(url.searchParams.get("store"), "demo_store_eu");

    // Verify real anchor <a href="..."> navigation semantics (F05)
    const compareHref = await page
      .getByRole("link", { name: /Compare & Cohort/i })
      .getAttribute("href");
    assert.ok(
      compareHref?.startsWith("/compare?store=demo_store_eu"),
      `Unexpected compare href: ${compareHref}`,
    );

    assert.ok(
      apiStatuses.some(
        (r) => r.url === "/api/v1/health/live" && r.status === 200,
      ),
    );
    assert.ok(
      apiStatuses.some(
        (r) => r.url === "/api/v1/health/ready" && r.status === 200,
      ),
    );
    assert.ok(
      apiStatuses.some(
        (r) =>
          r.url.startsWith("/api/v1/intelligence/products?") &&
          r.status === 200,
      ),
    );
    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return await runAxeAndOverflowChecks(page, {
      shotName: "prod-8b2-products-1920",
    });
  },
);

await runScenario(
  "01b-initial-products-1440",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(`${BASE}/products?store=demo_store_eu&${WINDOW_QUERY}`, {
      waitUntil: "networkidle",
    });
    await page
      .getByRole("link", { name: "Demo Pro Workstation 14 (Refurbished)" })
      .first()
      .waitFor({ state: "visible" });
    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return await runAxeAndOverflowChecks(page, {
      shotName: "prod-8b2-products-1440",
    });
  },
);

await runScenario(
  "02-switch-store-eu-to-us-and-history",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(`${BASE}/products?store=demo_store_eu&${WINDOW_QUERY}`, {
      waitUntil: "networkidle",
    });
    await page
      .getByRole("link", { name: "Demo Pro Workstation 14 (Refurbished)" })
      .first()
      .waitFor({ state: "visible" });

    const storeInput = page.getByRole("textbox", { name: "Active store" });
    await storeInput.click();
    const usProductsResp = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/intelligence/products?") &&
        res.url().includes("source_code=demo_store_us") &&
        res.status() === 200,
    );
    await page
      .getByRole("option", { name: /Demo Refurbished Hardware US/i })
      .click();
    await usProductsResp;

    await page
      .getByRole("link", { name: "Demo Pro Workstation 14 (US Edition)" })
      .first()
      .waitFor({ state: "visible" });
    await page.getByText("449.00 USD").first().waitFor({ state: "visible" });
    assert.equal(
      await page.getByText("Demo Managed Switch 24P").count(),
      0,
      "Previous EU store rows must not remain rendered in US store",
    );

    await page.goBack();
    await page.waitForFunction(
      () =>
        new URL(window.location.href).searchParams.get("store") ===
        "demo_store_eu",
    );
    await page
      .getByRole("link", { name: "Demo Pro Workstation 14 (Refurbished)" })
      .first()
      .waitFor({ state: "visible" });

    await page.goForward();
    await page.waitForFunction(
      () =>
        new URL(window.location.href).searchParams.get("store") ===
        "demo_store_us",
    );
    await page
      .getByRole("link", { name: "Demo Pro Workstation 14 (US Edition)" })
      .first()
      .waitFor({ state: "visible" });

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return await runAxeAndOverflowChecks(page);
  },
);

await runScenario(
  "03-invalid-url-recovery-visible-notice",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(
      `${BASE}/products?from=2026-11-20&to=2026-11-01&sort=bad_field`,
      { waitUntil: "networkidle" },
    );
    await page.waitForFunction(() => {
      const u = new URL(window.location.href);
      return (
        u.searchParams.get("store") === "demo_store_eu" &&
        !u.searchParams.has("sort")
      );
    });

    const notice = page.getByText("URL parameters recovered safely");
    await notice.waitFor({ state: "visible" });
    const audit = await runAxeAndOverflowChecks(page);

    await page
      .getByRole("button", { name: "Dismiss URL recovery notice" })
      .click();
    await notice.waitFor({ state: "hidden" });

    await page.reload({ waitUntil: "networkidle" });
    await page
      .getByText("GSC · GA4 · Ads Enabled")
      .waitFor({ state: "visible" });
    assert.equal(await notice.count(), 0);
    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return audit;
  },
);

await runScenario(
  "04-custom-date-draft-apply-cancel-history",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(`${BASE}/products?store=demo_store_eu&${WINDOW_QUERY}`, {
      waitUntil: "networkidle",
    });
    await page
      .getByText("GSC · GA4 · Ads Enabled")
      .waitFor({ state: "visible" });
    const initialUrl = page.url();

    const fromInput = page.getByLabel("Reporting window start date");
    const toInput = page.getByLabel("Reporting window end date");

    await fromInput.fill("2026-10-05");
    assert.equal(page.url(), initialUrl, "URL must not change before Apply");

    await toInput.fill("2026-09-01");
    await page.getByRole("alert").waitFor({ state: "visible" });
    assert.equal(
      await page.getByRole("button", { name: "Apply" }).isDisabled(),
      true,
    );

    await toInput.fill("2026-10-20");
    const applyBtn = page.getByRole("button", { name: "Apply" });
    const updatedProductsResp = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/intelligence/products?") &&
        res.url().includes("date_from=2026-10-05") &&
        res.url().includes("date_to=2026-10-20") &&
        res.status() === 200,
    );
    await applyBtn.click();
    await updatedProductsResp;
    await applyBtn.waitFor({ state: "hidden" });

    await fromInput.fill("2026-10-08");
    await page.getByRole("button", { name: "Cancel" }).click();
    assert.equal(await fromInput.inputValue(), "2026-10-05");

    await page.goBack();
    await page.waitForFunction(
      () =>
        new URL(window.location.href).searchParams.get("from") === "2026-10-01",
    );
    await page.goForward();
    await page.waitForFunction(
      () =>
        new URL(window.location.href).searchParams.get("from") === "2026-10-05",
    );

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return await runAxeAndOverflowChecks(page);
  },
);

await runScenario(
  "05-explicit-refresh-from-api-refetches-products",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors, apiStatuses }) => {
    await page.goto(`${BASE}/products?store=demo_store_eu&${WINDOW_QUERY}`, {
      waitUntil: "networkidle",
    });
    await page
      .getByRole("link", { name: "Demo Pro Workstation 14 (Refurbished)" })
      .first()
      .waitFor({ state: "visible" });

    const beforeProductsCount = apiStatuses.filter((r) =>
      r.url.startsWith("/api/v1/intelligence/products?"),
    ).length;

    const refreshProductsResp = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/intelligence/products?") &&
        res.status() === 200,
    );
    await page.getByRole("button", { name: "Refresh from API" }).click();
    await refreshProductsResp;

    const afterProductsCount = apiStatuses.filter((r) =>
      r.url.startsWith("/api/v1/intelligence/products?"),
    ).length;
    assert.ok(
      afterProductsCount > beforeProductsCount,
      "Expected Refresh from API to refetch active products list query",
    );
    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return await runAxeAndOverflowChecks(page);
  },
);

await runScenario(
  "06-error-boundary-route-recovery",
  "controlled-interception",
  { width: 1440, height: 900 },
  async (page) => {
    await page.route("**/api/v1/intelligence/products?*", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        // Malformed payload: total is null so ProductsPage's toLocaleString throws inside ErrorBoundary
        body: JSON.stringify({
          items: [],
          total: null,
          page: 1,
          page_size: 25,
          total_pages: 1,
          source_code: "demo_store_eu",
        }),
      });
    });

    await page.goto(`${BASE}/products?store=demo_store_eu&${WINDOW_QUERY}`, {
      waitUntil: "networkidle",
    });
    await page
      .getByText("Workspace rendering error")
      .waitFor({ state: "visible" });

    await page.getByRole("link", { name: /Data Stewardship/i }).click();
    await page
      .getByRole("heading", { level: 2, name: "Data Stewardship" })
      .waitFor({ state: "visible" });
    assert.equal(await page.getByText("Workspace rendering error").count(), 0);
    return await runAxeAndOverflowChecks(page);
  },
);

await runScenario(
  "07-provenance-drawer-and-dark-theme-1440",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(`${BASE}/products?store=demo_store_eu&${WINDOW_QUERY}`, {
      waitUntil: "networkidle",
    });
    await page
      .getByRole("link", { name: "Demo Enterprise SSD 480GB SAS" })
      .first()
      .waitFor({ state: "visible" });

    // Open ProvenanceDrawer via clickable Ambiguous SKU pill on SSD row
    await page
      .getByRole("button", {
        name: /Inspect why GA4 Items Viewed is Ambiguous SKU/i,
      })
      .first()
      .click();
    await page
      .getByText("Products (demo_store_eu)")
      .waitFor({ state: "visible" });
    await page
      .getByText("2026-11-23 09:00 UTC", { exact: true })
      .first()
      .waitFor({ state: "visible" });
    const drawerAudit = await runAxeAndOverflowChecks(page);

    await page.getByRole("button", { name: "Close provenance drawer" }).click();

    // Light -> Dark toggle persists across reload
    await page
      .getByRole("button", { name: /Switch to dark color scheme/i })
      .click();
    const storedScheme = await page.evaluate(() =>
      window.localStorage.getItem("pip.colorScheme"),
    );
    assert.equal(storedScheme, "dark");
    await page.reload({ waitUntil: "networkidle" });
    await page
      .getByRole("link", { name: "Demo Pro Workstation 14 (Refurbished)" })
      .first()
      .waitFor({ state: "visible" });
    const darkAudit = await runAxeAndOverflowChecks(page, {
      shotName: "prod-8b2-products-dark-1440",
    });

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return { drawerAudit, darkAudit };
  },
);

await runScenario(
  "08-mobile-products-lookup-and-nav-390",
  "real-synthetic-api",
  { width: 390, height: 844 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(`${BASE}/products?store=demo_store_eu&${WINDOW_QUERY}`, {
      waitUntil: "networkidle",
    });
    await page
      .getByRole("link", { name: "Demo Pro Workstation 14 (Refurbished)" })
      .first()
      .waitFor({ state: "visible" });
    const productsMobileAudit = await runAxeAndOverflowChecks(page, {
      shotName: "prod-8b2-products-mobile-390",
    });

    await page
      .getByRole("button", { name: /Toggle primary navigation/i })
      .click();
    await page.waitForTimeout(250);
    const openNavAudit = await runAxeAndOverflowChecks(page);

    await page.getByRole("link", { name: /Data Stewardship/i }).click();
    await page
      .getByRole("heading", { level: 2, name: "Data Stewardship" })
      .waitFor({ state: "visible" });
    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return { productsMobileAudit, openNavAudit };
  },
);

await runScenario(
  "09-intercepted-401-unauthorized",
  "controlled-interception",
  { width: 1440, height: 900 },
  async (page) => {
    await page.route("**/api/v1/intelligence/context*", async (route) => {
      await route.fulfill({
        status: 401,
        contentType: "application/json",
        headers: { "X-Request-ID": "req-pw-401" },
        body: JSON.stringify({
          code: "authentication_required",
          detail: "Missing or invalid bearer token.",
          request_id: "req-pw-401",
        }),
      });
    });

    await page.goto(`${BASE}/products`, { waitUntil: "networkidle" });
    await page
      .getByText("Authentication required")
      .waitFor({ state: "visible" });
    await page.getByText("req-pw-401").waitFor({ state: "visible" });
    return await runAxeAndOverflowChecks(page);
  },
);

await runScenario(
  "10-intercepted-503-unavailable",
  "controlled-interception",
  { width: 1440, height: 900 },
  async (page) => {
    await page.route("**/api/v1/intelligence/context*", async (route) => {
      await route.fulfill({
        status: 503,
        contentType: "application/json",
        headers: { "X-Request-ID": "req-pw-503" },
        body: JSON.stringify({
          code: "service_unavailable",
          detail: "PostgreSQL read-only pool unavailable.",
          request_id: "req-pw-503",
        }),
      });
    });

    await page.goto(`${BASE}/products`, { waitUntil: "networkidle" });
    await page
      .getByText("PIP API temporarily unavailable")
      .waitFor({ state: "visible" });
    await page.getByText("req-pw-503").waitFor({ state: "visible" });
    return await runAxeAndOverflowChecks(page);
  },
);

await runScenario(
  "11-intercepted-catalog-only-products-and-detail",
  "controlled-interception",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.route("**/api/v1/intelligence/context*", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          sources: [
            {
              code: "demo_catalog_only",
              name: "Demo B2B Wholesale Catalog (Intercepted Fixture)",
              source_type: "woocommerce",
              product_count: 1,
              last_import_at: "2026-11-21T10:15:00+02:00",
            },
          ],
          gsc_properties: [],
          ga4_properties: [],
          ads_accounts: [],
          categories: ["Wholesale"],
          category_options: [
            {
              external_category_id: "cat-wh-1",
              name: "Wholesale",
              slug: "wholesale",
              product_count: 1,
              is_authoritative_id: true,
            },
          ],
        }),
      });
    });

    await page.route("**/api/v1/intelligence/products?*", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: [
            {
              canonical_product_id: 501,
              canonical_title: "Wholesale Server Chassis 2U",
              canonical_slug: "wholesale-chassis-2u",
              confirmed_member_count: 1,
              source_product_id: 501,
              source_code: "demo_catalog_only",
              source_name: "Demo B2B Wholesale Catalog (Intercepted Fixture)",
              external_id: "5010",
              sku: "WH-2U-01",
              category_name: "Wholesale",
              status: "publish",
              stock_status: "instock",
              stock_quantity: 22,
              price_amount: "215.00",
              currency: "EUR",
              permalink: null,
              last_seen_at: "2026-11-21T08:15:00Z",
              source_modified_at: "2026-11-21T08:15:00Z",
              gsc_clicks: null,
              gsc_impressions: null,
              gsc_ctr: null,
              gsc_avg_position: null,
              gsc_availability: "not_configured",
              ga4_items_viewed: null,
              ga4_items_purchased: null,
              ga4_item_revenue: null,
              ga4_source_kind: null,
              ga4_availability: "not_configured",
              ads_availability: "not_configured",
            },
          ],
          total: 1,
          page: 1,
          page_size: 25,
          total_pages: 1,
          source_code: "demo_catalog_only",
          gsc_availability: {
            state: "not_configured",
            source_kind: null,
            property_code: null,
            last_import_at: null,
            last_import_status: null,
            latest_data_date: null,
            note: "Not configured.",
          },
          ga4_availability: {
            state: "not_configured",
            source_kind: null,
            property_code: null,
            last_import_at: null,
            last_import_status: null,
            latest_data_date: null,
            note: "Not configured.",
          },
        }),
      });
    });

    await page.route("**/api/v1/intelligence/products/501?*", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          canonical_product_id: 501,
          canonical_title: "Wholesale Server Chassis 2U",
          canonical_slug: "wholesale-chassis-2u",
          selected_source_code: "demo_catalog_only",
          selected_member: {
            source_product_id: 501,
            source_code: "demo_catalog_only",
            source_name: "Demo B2B Wholesale Catalog (Intercepted Fixture)",
            external_id: "5010",
            sku: "WH-2U-01",
            title: "Wholesale Server Chassis 2U",
            category_name: "Wholesale",
            status: "publish",
            stock_status: "instock",
            stock_quantity: 22,
            price_amount: "215.00",
            regular_price_amount: "215.00",
            sale_price_amount: null,
            currency: "EUR",
            language_code: "es",
            permalink: null,
            is_active: true,
            last_seen_at: "2026-11-21T08:15:00Z",
            source_modified_at: "2026-11-21T08:15:00Z",
          },
          confirmed_members: [
            {
              source_product_id: 501,
              source_code: "demo_catalog_only",
              source_name: "Demo B2B Wholesale Catalog (Intercepted Fixture)",
              external_id: "5010",
              sku: "WH-2U-01",
              title: "Wholesale Server Chassis 2U",
              category_name: "Wholesale",
              status: "publish",
              stock_status: "instock",
              stock_quantity: 22,
              price_amount: "215.00",
              regular_price_amount: "215.00",
              sale_price_amount: null,
              currency: "EUR",
              language_code: "es",
              permalink: null,
              is_active: true,
              last_seen_at: "2026-11-21T08:15:00Z",
              source_modified_at: "2026-11-21T08:15:00Z",
            },
          ],
          localized_urls: [],
          catalog_last_import_at: "2026-11-21T10:15:00+02:00",
          catalog_freshness_note: "Commercial snapshot only.",
          categories: ["Wholesale"],
        }),
      });
    });

    await page.goto(`${BASE}/products`, { waitUntil: "networkidle" });
    await page
      .getByText("Commercial Catalog Mode (No Telemetry Configured)")
      .waitFor({ state: "visible" });
    await page
      .getByRole("link", { name: "Wholesale Server Chassis 2U" })
      .first()
      .waitFor({ state: "visible" });

    const tableRegion = page.getByRole("region", {
      name: "Selected store products table",
    });
    assert.equal(await tableRegion.getByText("GSC Clicks").count(), 0);
    assert.equal(await tableRegion.getByText("GA4 Views").count(), 0);
    assert.equal(await tableRegion.getByText("Ads Spend").count(), 0);

    const listAudit = await runAxeAndOverflowChecks(page, {
      shotName: "prod-8b2-catalog-only-1440",
    });

    // Open catalog-only Product Detail and verify channel KPIs/trends are hidden
    await page
      .getByRole("link", { name: "Wholesale Server Chassis 2U" })
      .first()
      .click();
    await page
      .getByRole("heading", { level: 2, name: "Wholesale Server Chassis 2U" })
      .waitFor({ state: "visible" });
    assert.equal(await page.getByText("Organic Search (GSC)").count(), 0);
    assert.equal(
      await page.getByRole("tab", { name: /Performance Trends/i }).count(),
      0,
    );

    // Positive timezone offset (+02:00 -> 08:15 UTC) verified in ProvenanceDrawer
    await page.getByRole("button", { name: "Provenance", exact: true }).click();
    await page
      .getByRole("dialog")
      .getByText("2026-11-21 08:15 UTC", { exact: true })
      .waitFor({ state: "visible" });

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    const detailAudit = await runAxeAndOverflowChecks(page);
    return { listAudit, detailAudit };
  },
);

// =============================================================================
// Phase 8B.2 Deep Product Discovery, Investigation & Evidence Scenarios
// =============================================================================

await runScenario(
  "12-discovery-to-detail-evidence-and-return-journey",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(`${BASE}/products?store=demo_store_eu&${WINDOW_QUERY}`, {
      waitUntil: "networkidle",
    });

    const searchBox = page.getByRole("textbox", { name: /Search products/i });
    const searchResp = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/intelligence/products?") &&
        res.url().includes("q=DEMO-PRO-001") &&
        res.status() === 200,
    );
    await searchBox.fill("DEMO-PRO-001");
    await searchResp;

    // Verify exact synthetic numerical metrics on DEMO-PRO-001 row
    const table = page.getByRole("region", {
      name: "Selected store products table",
    });
    const workstationLink = table.getByRole("link", {
      name: "Demo Pro Workstation 14 (Refurbished)",
      exact: true,
    });
    await workstationLink.waitFor({ state: "visible" });
    await table.getByText("399.00 EUR").waitFor({ state: "visible" });
    await table.getByText("1,800").waitFor({ state: "visible" });
    await table.getByText("420").waitFor({ state: "visible" });
    await table.getByText("2394.00 EUR").waitFor({ state: "visible" });
    await table.getByText("45.00 EUR").waitFor({ state: "visible" });
    await table.getByText("8.87x").waitFor({ state: "visible" });

    // Open Product Detail via title link
    const perfResp = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/intelligence/products/1/performance?") &&
        res.status() === 200,
    );
    await workstationLink.click();
    await perfResp;

    await page
      .getByRole("heading", {
        level: 2,
        name: "Demo Pro Workstation 14 (Refurbished)",
      })
      .waitFor({ state: "visible" });
    const gscRegion = page.getByRole("region", {
      name: "Organic Search GSC daily trend",
    });
    await gscRegion.waitFor({ state: "visible" });

    const detailAudit = await runAxeAndOverflowChecks(page, {
      shotName: "prod-8b2-detail-1440",
    });

    // Toggle Show Data Table on GSC chart and assert exact daily observations
    await gscRegion.getByRole("button", { name: "Show Data Table" }).click();
    const gscDataTable = gscRegion.getByRole("region", {
      name: "GSC daily trend data table",
    });
    await gscDataTable.getByText("2026-11-10").waitFor({ state: "visible" });
    await gscDataTable.getByText("65").waitFor({ state: "visible" });
    await gscDataTable.getByText("2026-11-11").waitFor({ state: "visible" });
    await gscDataTable.getByText("25").waitFor({ state: "visible" });

    // Inspect WPML & Localized URLs tab
    await page.getByRole("tab", { name: /WPML & Localized URLs/i }).click();
    await page
      .getByText("Genuine WPML translation")
      .first()
      .waitFor({ state: "visible" });
    await page
      .getByText("WPML display fallback")
      .first()
      .waitFor({ state: "visible" });

    // Open Provenance & Freshness drawer -> reflects Product #1 scope
    await page.getByRole("button", { name: /Provenance & Freshness/i }).click();
    await page
      .getByText("Product #1 (DEMO-PRO-001)")
      .waitFor({ state: "visible" });
    const provenanceAudit = await runAxeAndOverflowChecks(page, {
      shotName: "prod-8b2-detail-provenance-1440",
    });
    await page.getByRole("button", { name: "Close provenance drawer" }).click();

    // Return to Products -> preserves search query q=DEMO-PRO-001
    await page.getByRole("link", { name: /Back to Products/i }).click();
    await page.waitForFunction(() => {
      const u = new URL(window.location.href);
      return (
        u.pathname === "/products" && u.searchParams.get("q") === "DEMO-PRO-001"
      );
    });
    assert.equal(
      await page
        .getByRole("textbox", { name: /Search products/i })
        .inputValue(),
      "DEMO-PRO-001",
    );

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return { detailAudit, provenanceAudit };
  },
);

await runScenario(
  "13-detail-direct-reload-history-and-new-tab-href",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(`${BASE}/products?store=demo_store_eu&${WINDOW_QUERY}`, {
      waitUntil: "networkidle",
    });
    const detailLink = page
      .getByRole("link", { name: "Demo Pro Workstation 14 (Refurbished)" })
      .first();
    const href = await detailLink.getAttribute("href");
    assert.ok(
      href?.startsWith("/products/1?store=demo_store_eu"),
      `Expected open-in-new-tab safe anchor href, got ${href}`,
    );

    await detailLink.click();
    await page
      .getByRole("heading", {
        level: 2,
        name: "Demo Pro Workstation 14 (Refurbished)",
      })
      .waitFor({ state: "visible" });

    // Direct hard reload preserves Product Detail cleanly
    await page.reload({ waitUntil: "networkidle" });
    await page
      .getByRole("heading", {
        level: 2,
        name: "Demo Pro Workstation 14 (Refurbished)",
      })
      .waitFor({ state: "visible" });
    await page.getByText("2394.00 EUR").first().waitFor({ state: "visible" });

    // Browser Back & Forward
    await page.goBack();
    await page.waitForFunction(() => window.location.pathname === "/products");
    await page.goForward();
    await page.waitForFunction(
      () => window.location.pathname === "/products/1",
    );

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return await runAxeAndOverflowChecks(page);
  },
);

await runScenario(
  "14-server-sorting-and-non-sortable-api09",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(`${BASE}/products?store=demo_store_eu&${WINDOW_QUERY}`, {
      waitUntil: "networkidle",
    });
    const table = page.getByRole("region", {
      name: "Selected store products table",
    });
    await table
      .getByRole("link", {
        name: "Demo Pro Workstation 14 (Refurbished)",
        exact: true,
      })
      .waitFor({ state: "visible" });

    // API-09: GA4 & Ads ROAS columns must NOT expose sort buttons
    assert.equal(
      await table.getByRole("button", { name: /Sort by GA4/i }).count(),
      0,
    );
    assert.equal(
      await table.getByRole("button", { name: /Sort by Ads ROAS/i }).count(),
      0,
    );

    // Server-side sort by price desc -> 599.00 EUR first
    const priceDescResp = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/intelligence/products?") &&
        res.url().includes("sort_by=price") &&
        res.url().includes("sort_dir=desc") &&
        res.status() === 200,
    );
    await table
      .getByRole("button", { name: /Sort by Snapshot Price/i })
      .click();
    await priceDescResp;

    const firstDescRow = table.locator("tbody tr").first();
    await firstDescRow.getByText("599.00 EUR").waitFor({ state: "visible" });

    // Toggle to price asc -> 89.00 EUR first
    const priceAscResp = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/intelligence/products?") &&
        res.url().includes("sort_by=price") &&
        res.url().includes("sort_dir=asc") &&
        res.status() === 200,
    );
    await table
      .getByRole("button", { name: /Sort by Snapshot Price/i })
      .click();
    await priceAscResp;

    const firstAscRow = table.locator("tbody tr").first();
    await firstAscRow.getByText("89.00 EUR").waitFor({ state: "visible" });

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return await runAxeAndOverflowChecks(page);
  },
);

await runScenario(
  "15-id-disambiguated-category-filter",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(`${BASE}/products?store=demo_store_eu&${WINDOW_QUERY}`, {
      waitUntil: "networkidle",
    });

    const catInput = page.getByRole("textbox", { name: "Filter by category" });
    await catInput.click();
    const catResp = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/intelligence/products?") &&
        res.url().includes("external_category_id=cat-eu-storage-nvme") &&
        res.status() === 200,
    );
    await page.getByRole("option", { name: /storage-nvme/i }).click();
    await catResp;

    const table = page.getByRole("region", {
      name: "Selected store products table",
    });
    await table
      .getByRole("link", {
        name: "Demo Enterprise SSD 480GB NVMe",
        exact: true,
      })
      .waitFor({ state: "visible" });
    assert.equal(
      await table
        .getByRole("link", {
          name: "Demo Enterprise SSD 480GB SAS",
          exact: true,
        })
        .count(),
      0,
      "Disambiguated storage-nvme category must exclude colliding Storage (storage-sas) rows",
    );

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return await runAxeAndOverflowChecks(page);
  },
);

await runScenario(
  "16-all-stores-catalog-eur-usd-isolation",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(`${BASE}/products?store=demo_store_eu&${WINDOW_QUERY}`, {
      waitUntil: "networkidle",
    });

    const catalogResp = page.waitForResponse(
      (res) => res.url().includes("/api/v1/products?") && res.status() === 200,
    );
    await page.getByText("All Stores Catalog", { exact: true }).click();
    await catalogResp;

    const table = page.getByRole("region", {
      name: "All stores catalog table",
    });
    await table.getByText("399.00 EUR").waitFor({ state: "visible" });
    await table.getByText("449.00 USD").waitFor({ state: "visible" });
    assert.equal(await table.getByText("GSC Clicks").count(), 0);

    const allStoresAudit = await runAxeAndOverflowChecks(page, {
      shotName: "prod-8b2-all-stores-1440",
    });

    // Open US product detail from All Stores -> switches to demo_store_us & returns to All Stores
    await table
      .getByRole("link", {
        name: "Demo Pro Workstation 14 (US Edition)",
        exact: true,
      })
      .click();
    await page
      .getByRole("heading", {
        level: 2,
        name: "Demo Pro Workstation 14 (US Edition)",
      })
      .waitFor({ state: "visible" });
    assert.equal(
      new URL(page.url()).searchParams.get("store"),
      "demo_store_us",
    );
    await page.getByText("449.00 USD").first().waitFor({ state: "visible" });

    await page
      .getByRole("link", { name: /Back to All Stores Catalog/i })
      .click();
    await page.waitForFunction(
      () =>
        new URL(window.location.href).searchParams.get("scope") ===
        "all_stores",
    );

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return allStoresAudit;
  },
);

await runScenario(
  "17-ambiguity-non-observed-and-currency-withholding",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    // 1. Ambiguous SKU (#5 SSD)
    await page.goto(`${BASE}/products/5?store=demo_store_eu&${WINDOW_QUERY}`, {
      waitUntil: "networkidle",
    });
    await page
      .getByText("Attribution Caveats Active for This Product")
      .waitFor({ state: "visible" });
    await page
      .getByText(/multiple catalog products share that SKU/i)
      .first()
      .waitFor({ state: "visible" });
    const ambigAudit = await runAxeAndOverflowChecks(page);

    // 2. Non-observed Ads on #2 (DEMO-PRO-002): GSC/GA4 observed, Ads renders "—" not 0
    await page.goto(`${BASE}/products/2?store=demo_store_eu&${WINDOW_QUERY}`, {
      waitUntil: "networkidle",
    });
    await page.getByText("996.00 EUR").first().waitFor({ state: "visible" });
    await page
      .getByText("No observations")
      .first()
      .waitFor({ state: "visible" });

    // 3. Currency mismatch withholding on #8 with legacy USD GA4 property
    await page.goto(
      `${BASE}/products/8?store=demo_store_eu&ga4=demo-ga4-eu-usd-legacy&${WINDOW_QUERY}`,
      { waitUntil: "networkidle" },
    );
    await page
      .getByText(/Currency mismatch between catalog \(EUR\) and GA4 \(USD\)/i)
      .first()
      .waitFor({ state: "visible" });
    await page
      .getByRole("button", {
        name: /Inspect why GA4 Item Revenue is Withheld/i,
      })
      .waitFor({ state: "visible" });

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    const currencyAudit = await runAxeAndOverflowChecks(page);
    return { ambigAudit, currencyAudit };
  },
);

await runScenario(
  "18-mobile-detail-responsive-390",
  "real-synthetic-api",
  { width: 390, height: 844 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(`${BASE}/products/1?store=demo_store_eu&${WINDOW_QUERY}`, {
      waitUntil: "networkidle",
    });
    await page
      .getByRole("heading", {
        level: 2,
        name: "Demo Pro Workstation 14 (Refurbished)",
      })
      .waitFor({ state: "visible" });
    const detailMobileAudit = await runAxeAndOverflowChecks(page, {
      shotName: "prod-8b2-detail-mobile-390",
    });

    await page.getByRole("tab", { name: /WPML & Localized URLs/i }).click();
    await page
      .getByText("Genuine WPML translation")
      .first()
      .waitFor({ state: "visible" });

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    const wpmlMobileAudit = await runAxeAndOverflowChecks(page);
    return { detailMobileAudit, wpmlMobileAudit };
  },
);

await runScenario(
  "19-intercepted-pagination-html-entities-and-zero-vs-missing",
  "controlled-interception",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.route("**/api/v1/intelligence/products?*", async (route) => {
      const reqUrl = new URL(route.request().url());
      const reqPage = Number(reqUrl.searchParams.get("page") ?? "1");
      const reqPageSize = Number(reqUrl.searchParams.get("page_size") ?? "25");

      const item =
        reqPage === 2
          ? {
              canonical_product_id: 202,
              canonical_title: "Page Two &amp; Storage &#039;Node&#039;",
              canonical_slug: "page-two-node",
              confirmed_member_count: 1,
              source_product_id: 202,
              source_code: "demo_store_eu",
              source_name: "Demo Refurbished Hardware EU (Synthetic)",
              external_id: "9202",
              sku: "P2-NODE",
              category_name: "Enterprise &amp; Storage",
              status: "publish",
              stock_status: "instock",
              stock_quantity: 5,
              price_amount: "310.00",
              currency: "EUR",
              permalink: null,
              last_seen_at: "2026-11-23T09:00:00Z",
              source_modified_at: "2026-11-23T09:00:00Z",
              gsc_clicks: 0,
              gsc_impressions: 120,
              gsc_ctr: 0,
              gsc_avg_position: 8.5,
              gsc_availability: "matched_available",
              ga4_items_viewed: null,
              ga4_items_purchased: null,
              ga4_item_revenue: null,
              ga4_source_kind: "synthetic",
              ga4_availability: "no_observations_in_window",
              ads_cost: null,
              ads_roas: null,
              ads_availability: "no_observations_in_window",
            }
          : {
              canonical_product_id: 201,
              canonical_title: "Page One &amp; Rack Unit",
              canonical_slug: "page-one-rack",
              confirmed_member_count: 1,
              source_product_id: 201,
              source_code: "demo_store_eu",
              source_name: "Demo Refurbished Hardware EU (Synthetic)",
              external_id: "9201",
              sku: "P1-RACK",
              category_name: "Enterprise &amp; Storage",
              status: "publish",
              stock_status: "instock",
              stock_quantity: 12,
              price_amount: "199.00",
              currency: "EUR",
              permalink: null,
              last_seen_at: "2026-11-23T09:00:00Z",
              source_modified_at: "2026-11-23T09:00:00Z",
              gsc_clicks: 12,
              gsc_impressions: 300,
              gsc_ctr: 0.04,
              gsc_avg_position: 5.0,
              gsc_availability: "matched_available",
              ga4_items_viewed: 25,
              ga4_items_purchased: 1,
              ga4_item_revenue: "199.00",
              ga4_source_kind: "synthetic",
              ga4_availability: "matched_available",
              ads_cost: "10.000000",
              ads_roas: 19.9,
              ads_availability: "matched_available",
            };

      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: [item],
          total: 24,
          page: reqPage,
          page_size: reqPageSize,
          total_pages: 3,
          source_code: "demo_store_eu",
          gsc_availability: {
            state: "matched_available",
            source_kind: "synthetic",
            property_code: "demo-gsc-eu",
            last_import_at: "2026-11-23T09:00:00Z",
            last_import_status: "succeeded",
            latest_data_date: "2026-11-11",
            note: "GSC fixture.",
          },
          ga4_availability: {
            state: "matched_available",
            source_kind: "synthetic",
            property_code: "demo-ga4-eu",
            last_import_at: "2026-11-23T09:00:00Z",
            last_import_status: "succeeded",
            latest_data_date: "2026-11-10",
            note: "GA4 fixture.",
          },
          ads_availability: {
            state: "matched_available",
            source_kind: "synthetic",
            property_code: "demo-ads-eu",
            last_import_at: "2026-11-23T09:00:00Z",
            last_import_status: "succeeded",
            latest_data_date: "2026-11-10",
            note: "Ads fixture.",
          },
        }),
      });
    });

    await page.goto(
      `${BASE}/products?store=demo_store_eu&pageSize=10&${WINDOW_QUERY}`,
      { waitUntil: "networkidle" },
    );
    await page
      .getByRole("link", { name: "Page One & Rack Unit" })
      .first()
      .waitFor({ state: "visible" });

    await page.getByRole("button", { name: "Page 2" }).click();
    await page
      .getByRole("link", { name: "Page Two & Storage 'Node'" })
      .first()
      .waitFor({ state: "visible" });
    assert.equal(new URL(page.url()).searchParams.get("page"), "2");

    // Verify verified zero (0) vs not_observed (—) rendered cleanly without "(0 obs)"
    const table = page.getByRole("region", {
      name: "Selected store products table",
    });
    assert.equal(await table.getByText("(0 obs)").count(), 0);
    await table
      .getByLabel(/0 — Verified zero observation/i)
      .first()
      .waitFor({ state: "visible" });
    await table
      .getByLabel(/Not observed in reporting window/i)
      .first()
      .waitFor({ state: "visible" });

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return await runAxeAndOverflowChecks(page);
  },
);

// =============================================================================
// Phase 8B.2 Audit Remediation Scenarios (F01 - F07)
// =============================================================================

await runScenario(
  "20-f01-search-debounce-history-replace-and-back-race",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(`${BASE}/products?store=demo_store_eu&${WINDOW_QUERY}`, {
      waitUntil: "networkidle",
    });
    await page
      .getByRole("link", {
        name: "Demo Pro Workstation 14 (Refurbished)",
        exact: true,
      })
      .first()
      .waitFor({ state: "visible" });

    // Record history length before typing; debounced search & Enter MUST use replace:true
    const initialHistoryLen = await page.evaluate(() => window.history.length);
    const searchBox = page.getByRole("textbox", { name: /Search products/i });

    const firstSearchResp = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/intelligence/products?") &&
        res.url().includes("q=DEMO-PRO-001") &&
        res.status() === 200,
    );
    await searchBox.fill("DEMO-PRO-001");
    await firstSearchResp;

    await searchBox.press("Enter");
    await page.waitForTimeout(100);
    const afterSearchHistoryLen = await page.evaluate(
      () => window.history.length,
    );
    assert.equal(
      afterSearchHistoryLen,
      initialHistoryLen,
      `Debounced search/Enter must replace history instead of pushing entries (${initialHistoryLen} -> ${afterSearchHistoryLen})`,
    );

    // Push a real history entry via stock filter so we can test Back navigation during pending debounce
    const stockInput = page.getByRole("textbox", {
      name: "Filter by stock status",
    });
    await stockInput.click();
    const stockResp = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/intelligence/products?") &&
        res.url().includes("stock_status=instock") &&
        res.status() === 200,
    );
    await page.getByRole("option", { name: "In stock" }).click();
    await stockResp;

    // Begin typing a new search term, then immediately press Back BEFORE 300ms debounce settles
    await searchBox.fill("STALE-RACE-TERM");
    await page.goBack();
    await page.waitForFunction(
      () => !new URL(window.location.href).searchParams.has("stock"),
    );

    // Wait > 450ms and confirm stale debounced term did NOT overwrite navigated-back URL or input
    await page.waitForTimeout(450);
    const finalUrl = new URL(page.url());
    assert.equal(
      finalUrl.searchParams.get("q"),
      "DEMO-PRO-001",
      "Stale debounce timer must not overwrite Back navigation state",
    );
    assert.equal(await searchBox.inputValue(), "DEMO-PRO-001");

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return await runAxeAndOverflowChecks(page);
  },
);

await runScenario(
  "21-f02-page-recovery-selected-store",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(
      `${BASE}/products?store=demo_store_eu&${WINDOW_QUERY}&page=999`,
      { waitUntil: "networkidle" },
    );

    await page.waitForFunction(
      () => !new URL(window.location.href).searchParams.has("page"),
    );
    await page
      .getByText("Pagination recovered to page 1")
      .waitFor({ state: "visible" });
    await page
      .getByRole("link", {
        name: "Demo Pro Workstation 14 (Refurbished)",
        exact: true,
      })
      .first()
      .waitFor({ state: "visible" });
    assert.equal(
      await page.getByText("No matching products in this store").count(),
      0,
    );

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return await runAxeAndOverflowChecks(page);
  },
);

await runScenario(
  "22-f02-page-recovery-all-stores",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(
      `${BASE}/products?store=demo_store_eu&scope=all_stores&${WINDOW_QUERY}&page=999`,
      { waitUntil: "networkidle" },
    );

    await page.waitForFunction(
      () => !new URL(window.location.href).searchParams.has("page"),
    );
    await page
      .getByText("Pagination recovered to page 1")
      .waitFor({ state: "visible" });
    await page.getByText("449.00 USD").first().waitFor({ state: "visible" });
    assert.equal(
      await page.getByText("No matching catalog products").count(),
      0,
    );

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return await runAxeAndOverflowChecks(page);
  },
);

await runScenario(
  "23-f03-multi-member-scope-switching-consistent",
  "controlled-interception",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    const multiMemberDetail = {
      canonical_product_id: 1,
      canonical_title: "Multi-Listing Workstation 14",
      canonical_slug: "multi-listing-workstation-14",
      selected_source_code: "demo_store_eu",
      selected_member: {
        source_product_id: 1,
        source_code: "demo_store_eu",
        source_name: "Demo Refurbished Hardware EU (Synthetic)",
        external_id: "9001",
        sku: "MULTI-A-001",
        title: "Workstation 14 (16GB Grade A)",
        category_name: "Refurbished Laptops",
        status: "publish",
        stock_status: "instock",
        stock_quantity: 14,
        price_amount: "399.00",
        regular_price_amount: "449.00",
        sale_price_amount: "399.00",
        currency: "EUR",
        language_code: "es",
        permalink: "https://demo-eu.example.com/producto/workstation-14-a/",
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
          sku: "MULTI-A-001",
          title: "Workstation 14 (16GB Grade A)",
          category_name: "Refurbished Laptops",
          status: "publish",
          stock_status: "instock",
          stock_quantity: 14,
          price_amount: "399.00",
          regular_price_amount: "449.00",
          sale_price_amount: "399.00",
          currency: "EUR",
          language_code: "es",
          permalink: "https://demo-eu.example.com/producto/workstation-14-a/",
          is_active: true,
          last_seen_at: "2026-11-23T09:00:00Z",
          source_modified_at: "2026-11-23T09:00:00Z",
        },
        {
          source_product_id: 11,
          source_code: "demo_store_eu",
          source_name: "Demo Refurbished Hardware EU (Synthetic)",
          external_id: "9011",
          sku: "MULTI-B-011",
          title: "Workstation 14 (32GB Pro Bundle)",
          category_name: "Enterprise Bundles",
          status: "publish",
          stock_status: "onbackorder",
          stock_quantity: 2,
          price_amount: "549.00",
          regular_price_amount: "599.00",
          sale_price_amount: "549.00",
          currency: "EUR",
          language_code: "es",
          permalink: "https://demo-eu.example.com/producto/workstation-14-b/",
          is_active: true,
          last_seen_at: "2026-11-23T09:00:00Z",
          source_modified_at: "2026-11-23T09:00:00Z",
        },
      ],
      localized_urls: [
        {
          source_product_id: 1,
          language_code: "es",
          normalized_path: "/producto/workstation-14-a/",
          reference_url:
            "https://demo-eu.example.com/producto/workstation-14-a/",
          match_kind: "direct_permalink",
          verification_method: "source_products.permalink",
          provenance: "demo_store_eu#9001",
          is_active: true,
        },
        {
          source_product_id: 11,
          language_code: "es",
          normalized_path: "/producto/workstation-14-b/",
          reference_url:
            "https://demo-eu.example.com/producto/workstation-14-b/",
          match_kind: "direct_permalink",
          verification_method: "source_products.permalink",
          provenance: "demo_store_eu#9011",
          is_active: true,
        },
      ],
      catalog_last_import_at: "2026-11-23T09:00:00Z",
      catalog_freshness_note: "Controlled multi-member fixture.",
      categories: ["Refurbished Laptops", "Enterprise Bundles"],
    };

    await page.route("**/api/v1/intelligence/products/1?*", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(multiMemberDetail),
      });
    });

    await page.route(
      "**/api/v1/intelligence/products/1/performance?*",
      async (route) => {
        const reqUrl = new URL(route.request().url());
        const spId = reqUrl.searchParams.get("source_product_id");
        const clicks = spId === "11" ? 310 : spId === "1" ? 90 : 400;
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            canonical_product_id: 1,
            source_code: "demo_store_eu",
            source_product_id: spId ? Number(spId) : null,
            scope_kind: spId ? "source_product" : "canonical_group",
            date_from: "2026-10-01",
            date_to: "2026-11-29",
            gsc: {
              availability: {
                state: "matched_available",
                source_kind: "synthetic",
                property_code: "demo-gsc-eu",
                last_import_at: "2026-11-23T09:00:00Z",
                last_import_status: "succeeded",
                latest_data_date: "2026-11-11",
                note: "Controlled fixture.",
              },
              clicks,
              impressions: clicks * 20,
              ctr: 0.05,
              avg_position: 4.5,
              daily_trend: [],
              language_breakdown: [],
              observed_urls: [],
            },
            ga4: {
              availability: {
                state: "no_observations_in_window",
                source_kind: "synthetic",
                property_code: "demo-ga4-eu",
                last_import_at: "2026-11-23T09:00:00Z",
                last_import_status: "succeeded",
                latest_data_date: "2026-11-10",
                note: "No GA4 observations.",
              },
              is_synthetic: true,
              currency_code: "EUR",
              items_viewed: null,
              items_added_to_cart: null,
              items_purchased: null,
              item_revenue: null,
              daily_trend: [],
            },
            ads: {
              availability: {
                state: "no_observations_in_window",
                source_kind: "synthetic",
                property_code: "demo-ads-eu",
                last_import_at: "2026-11-23T09:00:00Z",
                last_import_status: "succeeded",
                latest_data_date: "2026-11-10",
                note: "No Ads observations.",
              },
              currency_code: "EUR",
              time_zone: "Europe/Madrid",
              impressions: null,
              clicks: null,
              cost: null,
              conversions: null,
              conversion_value: null,
              ctr: null,
              cpc: null,
              roas: null,
              daily_trend: [],
              feed_breakdown: [],
              matched_skus: [],
              ambiguous_skus: [],
            },
          }),
        });
      },
    );

    // 1. Canonical group shows representative snapshot & aggregated clicks (400)
    await page.goto(`${BASE}/products/1?store=demo_store_eu&${WINDOW_QUERY}`, {
      waitUntil: "networkidle",
    });
    await page
      .getByText("Representative Listing Snapshot")
      .waitFor({ state: "visible" });
    await page.getByText("400", { exact: true }).waitFor({ state: "visible" });

    // 2. Switch Product Scope to Member #9011 -> updates commercial snapshot (549.00 EUR, Backorder (2), SKU MULTI-B-011), URL ?sourceProductId=11, and GSC clicks (310)
    await page.getByRole("textbox", { name: "Product scope" }).click();
    await page.getByRole("option", { name: /Member #9011/i }).click();
    await page
      .getByRole("heading", {
        level: 2,
        name: "Workstation 14 (32GB Pro Bundle)",
      })
      .waitFor({ state: "visible" });
    await page
      .getByText("Selected Member Snapshot")
      .waitFor({ state: "visible" });
    await page.getByText("549.00 EUR").first().waitFor({ state: "visible" });
    await page.getByText("Backorder (2)").first().waitFor({ state: "visible" });
    await page.getByText("310", { exact: true }).waitFor({ state: "visible" });
    assert.equal(new URL(page.url()).searchParams.get("sourceProductId"), "11");

    // 3. Backward-compatible legacy ?member=11 upgrades cleanly to ?sourceProductId=11
    await page.goto(
      `${BASE}/products/1?store=demo_store_eu&${WINDOW_QUERY}&member=11`,
      { waitUntil: "networkidle" },
    );
    await page.waitForFunction(
      () =>
        new URL(window.location.href).searchParams.get("sourceProductId") ===
          "11" && !new URL(window.location.href).searchParams.has("member"),
    );

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return await runAxeAndOverflowChecks(page);
  },
);

await runScenario(
  "24-f03-invalid-and-cross-store-member-reconciliation",
  "controlled-interception",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    const perfRequestedSourceProductIds = [];
    await page.route("**/api/v1/intelligence/products/1?*", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          canonical_product_id: 1,
          canonical_title: "Cross-Store Linked Workstation",
          canonical_slug: "cross-store-workstation",
          selected_source_code: "demo_store_eu",
          selected_member: {
            source_product_id: 1,
            source_code: "demo_store_eu",
            source_name: "Demo Refurbished Hardware EU (Synthetic)",
            external_id: "9001",
            sku: "DEMO-PRO-001",
            title: "Cross-Store Linked Workstation (EU)",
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
          confirmed_members: [
            {
              source_product_id: 1,
              source_code: "demo_store_eu",
              source_name: "Demo Refurbished Hardware EU (Synthetic)",
              external_id: "9001",
              sku: "DEMO-PRO-001",
              title: "Cross-Store Linked Workstation (EU)",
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
            {
              source_product_id: 909,
              source_code: "demo_store_us",
              source_name: "Demo Refurbished Hardware US (Synthetic)",
              external_id: "9501",
              sku: "DEMO-PRO-001-US",
              title: "Cross-Store Linked Workstation (US)",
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
          localized_urls: [],
          catalog_last_import_at: "2026-11-23T09:00:00Z",
          catalog_freshness_note: "Controlled cross-store fixture.",
          categories: ["Refurbished Laptops"],
        }),
      });
    });

    await page.route(
      "**/api/v1/intelligence/products/1/performance?*",
      async (route) => {
        const reqUrl = new URL(route.request().url());
        perfRequestedSourceProductIds.push(
          reqUrl.searchParams.get("source_product_id"),
        );
        await route.continue();
      },
    );

    await page.goto(
      `${BASE}/products/1?store=demo_store_eu&${WINDOW_QUERY}&sourceProductId=909`,
      { waitUntil: "networkidle" },
    );

    await page
      .getByText("Product member scope reconciled")
      .waitFor({ state: "visible" });
    await page
      .getByText(/belongs to store 'demo_store_us'/i)
      .waitFor({ state: "visible" });
    assert.equal(
      new URL(page.url()).searchParams.has("sourceProductId"),
      false,
    );
    assert.equal(
      perfRequestedSourceProductIds.includes("909"),
      false,
      "Must never fire performance query with a cross-store source_product_id",
    );

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return await runAxeAndOverflowChecks(page);
  },
);

await runScenario(
  "25-f04-incompatible-non-null-monetary-fail-closed",
  "controlled-interception",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.route("**/api/v1/intelligence/products?*", async (route) => {
      const response = await route.fetch();
      const json = await response.json();
      if (json.items?.length > 0) {
        json.items[0].ga4_item_revenue = "888.88";
        json.items[0].ads_cost = "77.770000";
        json.items[0].ads_conversion_value = "666.660000";
      }
      json.quality = {
        ...(json.quality ?? {}),
        currency_compatible: false,
        catalog_currency: "EUR",
        ga4_currency: "USD",
        ads_currency_compatible: false,
        ads_currency: "USD",
      };
      await route.fulfill({ response, json });
    });

    await page.goto(`${BASE}/products?store=demo_store_eu&${WINDOW_QUERY}`, {
      waitUntil: "networkidle",
    });

    const table = page.getByRole("region", {
      name: "Selected store products table",
    });
    await table
      .getByRole("button", {
        name: /Inspect why GA4 Item Revenue is Withheld/i,
      })
      .first()
      .waitFor({ state: "visible" });
    await table
      .getByRole("button", {
        name: /Inspect why Google Ads Spend is Withheld/i,
      })
      .first()
      .waitFor({ state: "visible" });

    const bodyText = await page.locator("body").innerText();
    assert.equal(
      bodyText.includes("888.88"),
      false,
      "Incompatible non-null GA4 revenue must never be rendered",
    );
    assert.equal(
      bodyText.includes("77.77"),
      false,
      "Incompatible non-null Ads cost must never be rendered",
    );

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return await runAxeAndOverflowChecks(page);
  },
);

await runScenario(
  "26-f05-products-table-discoverability-1440",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(`${BASE}/products?store=demo_store_eu&${WINDOW_QUERY}`, {
      waitUntil: "networkidle",
    });
    const tableRegion = page.getByRole("region", {
      name: "Selected store products table",
    });
    await tableRegion
      .getByRole("link", {
        name: "Demo Pro Workstation 14 (Refurbished)",
        exact: true,
      })
      .waitFor({ state: "visible" });

    // Assert default All preset table has zero horizontal clipping at 1440x900
    const layoutMetrics = await tableRegion.evaluate((el) => {
      const table = el.querySelector("table");
      const lastHeader = el.querySelector("thead th:last-child");
      const containerRect = el.getBoundingClientRect();
      const lastRect = lastHeader?.getBoundingClientRect();
      return {
        containerClientWidth: el.clientWidth,
        tableScrollWidth: table ? table.scrollWidth : el.scrollWidth,
        lastHeaderText: lastHeader?.textContent?.trim() ?? "",
        lastHeaderClippedPx: lastRect
          ? Math.max(0, Math.round(lastRect.right - containerRect.right))
          : 0,
      };
    });

    assert.equal(
      layoutMetrics.lastHeaderClippedPx,
      0,
      `Expected rightmost column (${layoutMetrics.lastHeaderText}) to fit without clipping at 1440px, clipped by ${layoutMetrics.lastHeaderClippedPx}px`,
    );
    assert.ok(
      layoutMetrics.tableScrollWidth <= layoutMetrics.containerClientWidth + 1,
      `Expected table (${layoutMetrics.tableScrollWidth}px) <= container (${layoutMetrics.containerClientWidth}px)`,
    );

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    const audit = await runAxeAndOverflowChecks(page, {
      shotName: "prod-8b2-f05-products-1440",
    });
    return { ...audit, layoutMetrics };
  },
);

await runScenario(
  "27-f06-f07-copy-and-snapshot-semantics",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(`${BASE}/products/1?store=demo_store_eu&${WINDOW_QUERY}`, {
      waitUntil: "networkidle",
    });
    await page
      .getByRole("region", { name: "Organic Search GSC daily trend" })
      .waitFor({ state: "visible" });

    const bodyText = await page.locator("body").innerText();
    assert.ok(
      bodyText.includes("Snapshot Price"),
      "Expected explicit Snapshot Price label (F06)",
    );
    assert.equal(
      bodyText.includes("Current Price"),
      false,
      "Must not imply live pricing with 'Current Price' (F06)",
    );
    assert.ok(
      bodyText.includes(
        "Days without recorded observations remain blank, not zero.",
      ),
      "Expected plain analytical gap explanation (F07)",
    );
    assert.equal(
      bodyText.includes("connectNulls"),
      false,
      "Must not expose Recharts prop jargon in user-facing UI (F07)",
    );
    assert.equal(
      bodyText.includes("API-09"),
      false,
      "Must not expose internal issue codes in primary UI (F07)",
    );

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return await runAxeAndOverflowChecks(page, {
      shotName: "prod-8b2-f06-f07-detail-1440",
    });
  },
);

// =============================================================================
// Phase 8B.3 Contextual Product Comparison, Period Comparison & Cohort Scenarios
// =============================================================================

const COMPARE_WINDOW = "from=2026-10-15&to=2026-11-29";

await runScenario(
  "28-8b3-clean-empty-compare-state",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(`${BASE}/compare?store=demo_store_eu&${COMPARE_WINDOW}`, {
      waitUntil: "networkidle",
    });
    await page
      .getByText("Select 2 to 5 same-store products to compare")
      .waitFor({ state: "visible" });
    await page
      .getByRole("region", { name: "Same-store product picker" })
      .waitFor({ state: "visible" });
    assert.equal(
      await page
        .getByRole("region", { name: "Product comparison matrix" })
        .count(),
      0,
      "Empty compare must never silently substitute products",
    );
    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return await runAxeAndOverflowChecks(page);
  },
);

await runScenario(
  "29-8b3-select-first-second-and-launch-compare",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(`${BASE}/products?store=demo_store_eu&${COMPARE_WINDOW}`, {
      waitUntil: "networkidle",
    });
    const table = page.getByRole("region", {
      name: "Selected store products table",
    });
    await table
      .getByRole("checkbox", {
        name: /Select Demo Pro Workstation 14 \(Refurbished\) for comparison/i,
      })
      .click();

    const tray = page.getByRole("region", {
      name: "Comparison selection tray",
    });
    await tray.getByText("1 / 5 selected").waitFor({ state: "visible" });

    await table
      .getByRole("checkbox", {
        name: /Select Demo Ultrabook 13 \(Refurbished\) for comparison/i,
      })
      .click();
    await tray.getByText("2 / 5 selected").waitFor({ state: "visible" });

    const compareResp = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/intelligence/comparisons/products") &&
        res.status() === 200,
    );
    await tray.getByRole("link", { name: /Compare Selected \(2\)/i }).click();
    await compareResp;

    const matrix = page.getByRole("region", {
      name: "Product comparison matrix",
    });
    await matrix.getByText("399.00 EUR").waitFor({ state: "visible" });
    await matrix.getByText("249.00 EUR").waitFor({ state: "visible" });
    await matrix.getByText("2394.00 EUR").waitFor({ state: "visible" });
    await matrix.getByText("996.00 EUR").waitFor({ state: "visible" });
    await matrix
      .getByText(/vs base: -150\.00 EUR/i)
      .waitFor({ state: "visible" });

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return await runAxeAndOverflowChecks(page);
  },
);

await runScenario(
  "30-8b3-max-five-selection-and-deselect",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(`${BASE}/products?store=demo_store_eu&${COMPARE_WINDOW}`, {
      waitUntil: "networkidle",
    });
    const table = page.getByRole("region", {
      name: "Selected store products table",
    });
    const boxes = table.locator('input[type="checkbox"]');
    await boxes.first().waitFor({ state: "visible" });

    for (let i = 0; i < 5; i += 1) {
      await boxes.nth(i).click();
    }
    const tray = page.getByRole("region", {
      name: "Comparison selection tray",
    });
    await tray.getByText("5 / 5 selected").waitFor({ state: "visible" });
    assert.equal(
      await boxes.nth(5).isDisabled(),
      true,
      "6th product checkbox must be disabled when 5 products are selected",
    );

    // Deselect one via checkbox -> 4/5 selected and 6th re-enables
    await boxes.nth(4).click();
    await tray.getByText("4 / 5 selected").waitFor({ state: "visible" });
    assert.equal(await boxes.nth(5).isDisabled(), false);

    // Clear all removes tray
    await tray
      .getByRole("button", { name: "Clear all selected comparison products" })
      .click();
    await tray.waitFor({ state: "hidden" });

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return await runAxeAndOverflowChecks(page);
  },
);

await runScenario(
  "31-8b3-selection-persists-across-search",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(`${BASE}/products?store=demo_store_eu&${COMPARE_WINDOW}`, {
      waitUntil: "networkidle",
    });
    const table = page.getByRole("region", {
      name: "Selected store products table",
    });
    await table
      .getByRole("checkbox", {
        name: /Select Demo Pro Workstation 14 \(Refurbished\) for comparison/i,
      })
      .click();

    // Filter search to DEMO-PRO-002 (hiding #1 from visible rows)
    const searchBox = page.getByRole("textbox", { name: /Search products/i });
    const searchResp = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/intelligence/products?") &&
        res.url().includes("q=DEMO-PRO-002") &&
        res.status() === 200,
    );
    await searchBox.fill("DEMO-PRO-002");
    await searchResp;

    const tray = page.getByRole("region", {
      name: "Comparison selection tray",
    });
    await tray.getByText(/DEMO-PRO-001/i).waitFor({ state: "visible" });

    await table
      .getByRole("checkbox", {
        name: /Select Demo Ultrabook 13 \(Refurbished\) for comparison/i,
      })
      .click();
    await tray.getByText("2 / 5 selected").waitFor({ state: "visible" });
    assert.equal(new URL(page.url()).searchParams.get("ids"), "1,2");

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return await runAxeAndOverflowChecks(page);
  },
);

await runScenario(
  "32-8b3-launch-compare-from-detail-and-add-peer",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(
      `${BASE}/products/1?store=demo_store_eu&${COMPARE_WINDOW}`,
      { waitUntil: "networkidle" },
    );
    await page.getByRole("link", { name: "Compare with Another" }).click();

    await page
      .getByText("1 product selected — add at least 1 more to compare")
      .waitFor({ state: "visible" });
    const picker = page.getByRole("region", {
      name: "Same-store product picker",
    });
    const compareResp = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/intelligence/comparisons/products") &&
        res.status() === 200,
    );
    await picker
      .getByRole("button", {
        name: /Add Demo Ultrabook 13 \(Refurbished\) to comparison/i,
      })
      .click();
    await compareResp;

    await page
      .getByRole("region", { name: "Product comparison matrix" })
      .waitFor({ state: "visible" });

    // Return to original Product Detail
    await page
      .getByRole("link", { name: /Back to Demo Pro Workstation 14/i })
      .click();
    await page.waitForFunction(
      () => window.location.pathname === "/products/1",
    );

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return await runAxeAndOverflowChecks(page);
  },
);

await runScenario(
  "33-8b3-store-switch-reconciles-selection",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    let crossStorePostCount = 0;
    page.on("request", (req) => {
      if (req.url().includes("/api/v1/intelligence/comparisons/products")) {
        const body = req.postData() ?? "";
        if (
          body.includes("demo_store_us") &&
          body.includes('"canonical_product_id":1')
        ) {
          crossStorePostCount += 1;
        }
      }
    });

    await page.goto(
      `${BASE}/compare?mode=products&store=demo_store_eu&${COMPARE_WINDOW}&ids=1,2`,
      { waitUntil: "networkidle" },
    );
    await page
      .getByRole("region", { name: "Product comparison matrix" })
      .waitFor({ state: "visible" });

    await page.getByRole("textbox", { name: "Active store" }).click();
    await page
      .getByRole("option", { name: /Demo Refurbished Hardware US/i })
      .click();

    await page
      .getByText("Comparison selection cleared on store change")
      .waitFor({ state: "visible" });
    assert.equal(new URL(page.url()).searchParams.has("ids"), false);
    assert.equal(
      crossStorePostCount,
      0,
      "Must never POST previous-store IDs against the newly selected store",
    );

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return await runAxeAndOverflowChecks(page);
  },
);

await runScenario(
  "34-8b3-reload-valid-compare-url-and-numerical-correctness",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(
      `${BASE}/compare?mode=products&store=demo_store_eu&${COMPARE_WINDOW}&ids=1,2,5`,
      { waitUntil: "networkidle" },
    );
    await page.reload({ waitUntil: "networkidle" });

    const matrix = page.getByRole("region", {
      name: "Product comparison matrix",
    });
    await matrix.waitFor({ state: "visible" });
    await matrix.getByText("399.00 EUR").waitFor({ state: "visible" });
    await matrix.getByText("249.00 EUR").waitFor({ state: "visible" });
    await matrix.getByText("129.00 EUR").waitFor({ state: "visible" });
    await matrix.getByText("2394.00 EUR").waitFor({ state: "visible" });
    await matrix.getByText("996.00 EUR").waitFor({ state: "visible" });

    // Duplicate SKU #5 SSD shows Ambiguous SKU pills
    await matrix
      .getByRole("button", {
        name: /Inspect why GA4 Item Revenue.*Ambiguous SKU/i,
      })
      .first()
      .waitFor({ state: "visible" });

    // Expand All (19) metrics and toggle visual chart Show Data Table
    await page.getByRole("button", { name: /All \(19\)/i }).click();
    await matrix
      .getByText("Ads Conversions", { exact: true })
      .waitFor({ state: "visible" });
    await page.getByRole("button", { name: "Core KPIs" }).click();

    const chartRegion = page.getByRole("region", {
      name: "Product comparison chart",
    });
    await chartRegion.waitFor({ state: "visible" });
    const audit = await runAxeAndOverflowChecks(page, {
      shotName: "prod-8b3-compare-products-1440",
    });

    await chartRegion.getByRole("button", { name: "Show Data Table" }).click();
    await chartRegion
      .getByRole("region", { name: "Product comparison chart data table" })
      .waitFor({ state: "visible" });

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return audit;
  },
);

await runScenario(
  "35-8b3-invalid-compare-url-recovery",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(
      `${BASE}/compare?mode=invalid_mode&store=demo_store_eu&from=2026-01-01&to=2026-11-29&ids=bad,1,2,3,4,5,6,7`,
      { waitUntil: "networkidle" },
    );

    await page
      .getByText("URL parameters recovered safely")
      .waitFor({ state: "visible" });
    const u = new URL(page.url());
    assert.equal(u.searchParams.get("ids"), "1,2,3,4,5");
    assert.equal(u.searchParams.has("mode"), false);

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return await runAxeAndOverflowChecks(page);
  },
);

await runScenario(
  "36-8b3-period-comparison-equal-duration-and-woo-incompatible",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(
      `${BASE}/compare?mode=periods&store=demo_store_eu&from=2026-11-01&to=2026-11-28&target=1`,
      { waitUntil: "networkidle" },
    );

    await page
      .getByText("28-day equal-duration comparison (max 180d)")
      .waitFor({ state: "visible" });
    await page
      .getByText(/2026-10-04 → 2026-10-31/)
      .first()
      .waitFor({ state: "visible" });

    const table = page.getByRole("region", {
      name: "Reporting period comparison table",
    });
    await table.getByText("399.00 EUR").first().waitFor({ state: "visible" });
    await table
      .getByRole("button", {
        name: /Inspect why .*Period Delta is Not comparable/i,
      })
      .first()
      .waitFor({ state: "visible" });

    const chart = page.getByRole("region", {
      name: "Period comparison Day 1 to N trend chart",
    });
    await chart.waitFor({ state: "visible" });
    const audit = await runAxeAndOverflowChecks(page, {
      shotName: "prod-8b3-compare-periods-1440",
    });

    await chart.getByRole("button", { name: "Show Data Table" }).click();
    const overlayTable = chart.getByRole("region", {
      name: "Period overlay daily data table",
    });
    await overlayTable.getByText("2026-11-10").waitFor({ state: "visible" });
    await overlayTable.getByText("65").waitFor({ state: "visible" });

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return audit;
  },
);

await runScenario(
  "37-8b3-cohort-benchmark-real-target-quartiles-and-insufficient",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(
      `${BASE}/compare?mode=cohort&store=demo_store_eu&${COMPARE_WINDOW}&target=1`,
      { waitUntil: "networkidle" },
    );

    // Switch to Store Catalog (Published) cohort so woo_price has 7/7 observed peers
    const catalogCohortResp = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/intelligence/comparisons/cohort") &&
        res.status() === 200,
    );
    await page.getByText("Store Catalog (Published)", { exact: true }).click();
    await catalogCohortResp;

    const table = page.getByRole("region", {
      name: "Cohort benchmark distribution table",
    });
    await table.getByText("7 / 7").first().waitFor({ state: "visible" });
    await table.getByText("P85.7").first().waitFor({ state: "visible" });
    await table.getByText("149.00 EUR").first().waitFor({ state: "visible" });

    // gsc_clicks has 1/7 observed (< 3) -> MUST withhold P100.0 and render Insufficient pill
    assert.equal(await table.getByText("P100.0").count(), 0);
    await table
      .getByRole("button", {
        name: /Inspect why Cohort Organic Clicks is Insufficient/i,
      })
      .waitFor({ state: "visible" });

    const audit = await runAxeAndOverflowChecks(page, {
      shotName: "prod-8b3-compare-cohort-1440",
    });

    // Also verify Same Category on #3 (Enterprise Hardware: 3/3 woo_price P33.3)
    await page.goto(
      `${BASE}/compare?mode=cohort&store=demo_store_eu&${COMPARE_WINDOW}&target=3`,
      { waitUntil: "networkidle" },
    );
    const enterpriseTable = page.getByRole("region", {
      name: "Cohort benchmark distribution table",
    });
    await enterpriseTable
      .getByText("3 / 3")
      .first()
      .waitFor({ state: "visible" });
    await enterpriseTable
      .getByText("P33.3")
      .first()
      .waitFor({ state: "visible" });

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return audit;
  },
);

await runScenario(
  "38-8b3-currency-mismatch-withholding-in-compare",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(
      `${BASE}/compare?mode=products&store=demo_store_eu&ga4=demo-ga4-eu-usd-legacy&${COMPARE_WINDOW}&ids=1,8`,
      { waitUntil: "networkidle" },
    );

    await page
      .getByText(
        /GA4 currency mismatch: catalog is EUR while GA4 property is USD/i,
      )
      .waitFor({ state: "visible" });
    const matrix = page.getByRole("region", {
      name: "Product comparison matrix",
    });
    await matrix
      .getByRole("button", { name: /Inspect why GA4 Item Revenue.*Withheld/i })
      .first()
      .waitFor({ state: "visible" });

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return await runAxeAndOverflowChecks(page);
  },
);

await runScenario(
  "39-8b3-provenance-coverage-and-active-refresh",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(
      `${BASE}/compare?mode=products&store=demo_store_eu&${COMPARE_WINDOW}&ids=1,2`,
      { waitUntil: "networkidle" },
    );
    await page
      .getByRole("region", { name: "Product comparison matrix" })
      .waitFor({ state: "visible" });

    await page.getByRole("button", { name: /Provenance & Coverage/i }).click();
    const drawer = page.getByRole("dialog");
    await drawer
      .getByText("Product Comparison (2 products)")
      .waitFor({ state: "visible" });
    await drawer
      .getByText("STORE/PROPERTY WINDOW COVERAGE", { exact: false })
      .waitFor({ state: "visible" });
    const drawerAudit = await runAxeAndOverflowChecks(page);

    // Escape closes ProvenanceDrawer cleanly (keyboard operability)
    await page.keyboard.press("Escape");
    await page
      .getByText("Product Comparison (2 products)")
      .waitFor({ state: "hidden" });

    // Explicit Refresh from API refetches active comparison POST query
    const refreshCmpResp = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/intelligence/comparisons/products") &&
        res.status() === 200,
    );
    await page.getByRole("button", { name: "Refresh from API" }).click();
    await refreshCmpResp;

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return drawerAudit;
  },
);

await runScenario(
  "40-8b3-mobile-390-and-dark-theme-compare",
  "real-synthetic-api",
  { width: 390, height: 844 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(
      `${BASE}/compare?mode=products&store=demo_store_eu&${COMPARE_WINDOW}&ids=1,2`,
      { waitUntil: "networkidle" },
    );
    await page
      .getByRole("region", { name: "Mobile product comparison cards" })
      .or(page.locator('[aria-label="Mobile product comparison cards"]'))
      .waitFor({ state: "visible" });
    const mobileProductsAudit = await runAxeAndOverflowChecks(page, {
      shotName: "prod-8b3-compare-mobile-390",
    });

    await page.goto(
      `${BASE}/compare?mode=cohort&store=demo_store_eu&${COMPARE_WINDOW}&target=3`,
      { waitUntil: "networkidle" },
    );
    await page
      .locator('[aria-label="Mobile cohort benchmark cards"]')
      .waitFor({ state: "visible" });
    const mobileCohortAudit = await runAxeAndOverflowChecks(page);

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return { mobileProductsAudit, mobileCohortAudit };
  },
);

await runScenario(
  "41-8b3-dark-theme-compare-1440",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.addInitScript(() =>
      window.localStorage.setItem("pip.colorScheme", "dark"),
    );
    await page.goto(
      `${BASE}/compare?mode=products&store=demo_store_eu&${COMPARE_WINDOW}&ids=1,2,5`,
      { waitUntil: "networkidle" },
    );
    await page
      .getByRole("region", { name: "Product comparison matrix" })
      .waitFor({ state: "visible" });

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return await runAxeAndOverflowChecks(page, {
      shotName: "prod-8b3-compare-dark-1440",
    });
  },
);

// =============================================================================
// Phase 8B.4 Channel Investigation Scenarios (GSC, GA4, Google Ads)
// =============================================================================

await runScenario(
  "42-8b4-gsc-investigation-and-detail-return",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(
      `${BASE}/channels/gsc?store=demo_store_eu&${WINDOW_QUERY}`,
      { waitUntil: "networkidle" },
    );

    // Numerical summary assertions against synthetic demo_store_eu GSC
    await page.getByText("130", { exact: true }).first().waitFor({
      state: "visible",
    });
    await page.getByText("2,750", { exact: true }).first().waitFor({
      state: "visible",
    });

    const gscTable = page.getByRole("region", {
      name: "GSC attributed products table",
    });
    await gscTable
      .getByRole("link", { name: "Demo Pro Workstation 14 (Refurbished)" })
      .waitFor({ state: "visible" });

    const gscAudit = await runAxeAndOverflowChecks(page, {
      shotName: "prod-8b4-channels-gsc-1440",
    });

    // Switch to Page Observations and inspect observed URL path
    const pagesResp = page.waitForResponse(
      (res) => res.url().includes("/api/v1/gsc/pages?") && res.status() === 200,
    );
    await page.getByText("Page Observations (URLs)", { exact: true }).click();
    await pagesResp;

    const pagesTable = page.getByRole("region", {
      name: "GSC page observations table",
    });
    await pagesTable
      .getByText("/producto/demo-pro-workstation-14/")
      .waitFor({ state: "visible" });

    // Drill into Product Detail and return cleanly to Channels (GSC)
    await pagesTable
      .getByRole("link", { name: "Inspect Product" })
      .first()
      .click();
    await page.waitForFunction(
      () => window.location.pathname === "/products/1",
    );
    await page.getByRole("link", { name: /Back to Channels \(GSC\)/i }).click();
    await page.waitForFunction(
      () =>
        window.location.pathname === "/channels/gsc" &&
        new URL(window.location.href).searchParams.get("view") ===
          "observations",
    );

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return gscAudit;
  },
);

await runScenario(
  "43-8b4-ga4-ranking-legacy-currency-and-ambiguity",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(
      `${BASE}/channels/ga4?store=demo_store_eu&${WINDOW_QUERY}`,
      { waitUntil: "networkidle" },
    );

    // Preferred active EUR GA4 property: 690 reported views, 3777.00 EUR reported revenue
    await page.getByText("690", { exact: true }).first().waitFor({
      state: "visible",
    });
    await page.getByText("3777.00 EUR").first().waitFor({ state: "visible" });
    await page
      .getByText(/Event-based \(not WooCommerce orders\)/i)
      .waitFor({ state: "visible" });

    const rankedTable = page.getByRole("region", {
      name: "GA4 ranked products table",
    });
    await rankedTable.getByText("2394.00 EUR").waitFor({ state: "visible" });

    const ga4Audit = await runAxeAndOverflowChecks(page, {
      shotName: "prod-8b4-channels-ga4-1440",
    });

    // Click Ambiguous SKU bucket in composition bar -> switches to Item Attribution filtered to SSD
    const ambigResp = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/analytics/items?") &&
        res.url().includes("status=ambiguous") &&
        res.status() === 200,
    );
    await page
      .getByRole("region", { name: "GA4 item attribution coverage" })
      .getByRole("button", { name: /Filter by Ambiguous SKU/i })
      .click();
    await ambigResp;

    const itemTable = page.getByRole("region", {
      name: "GA4 item attribution table",
    });
    await itemTable.getByText("SSD", { exact: true }).waitFor({
      state: "visible",
    });

    // Switch to legacy USD property -> explicit currency mismatch & legacy disclosure
    const legacyResp = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/analytics/summary?") &&
        res.url().includes("property_code=demo-ga4-eu-usd-legacy") &&
        res.status() === 200,
    );
    await page.getByRole("textbox", { name: "GA4 property" }).click();
    await page.getByRole("option", { name: /Incompatible USD/i }).click();
    await legacyResp;

    await page
      .getByText(/Currency mismatch \(USD property vs EUR catalog\)/i)
      .waitFor({ state: "visible" });

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return ga4Audit;
  },
);

await runScenario(
  "44-8b4-ads-campaign-vs-shopping-sorting-and-drillthrough",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(
      `${BASE}/channels/ads?store=demo_store_eu&${WINDOW_QUERY}`,
      { waitUntil: "networkidle" },
    );

    // Explicit separation: 90.00 EUR campaign vs 70.00 EUR Shopping vs 20.00 EUR residual
    await page.getByText("90.00 EUR").first().waitFor({ state: "visible" });
    await page.getByText("70.00 EUR").first().waitFor({ state: "visible" });
    await page.getByText("20.00 EUR").first().waitFor({ state: "visible" });

    const offersTable = page.getByRole("region", {
      name: "Google Ads Shopping offers table",
    });
    await offersTable
      .getByRole("link", { name: "Demo Pro Workstation 14 (Refurbished)" })
      .waitFor({ state: "visible" });
    await offersTable.getByText("DEMO-UNMATCHED-AD").first().waitFor({
      state: "visible",
    });

    const adsAudit = await runAxeAndOverflowChecks(page, {
      shotName: "prod-8b4-channels-ads-1440",
    });

    // Server-side sort by ROAS (API-10): DEMO-UNMATCHED-AD (17.92x) ranks first
    const roasSortResp = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/ads/products?") &&
        res.url().includes("sort_by=roas") &&
        res.url().includes("sort_dir=desc") &&
        res.status() === 200,
    );
    await offersTable.getByRole("button", { name: "Sort by ROAS" }).click();
    await roasSortResp;

    const firstRoasRow = offersTable.locator("tbody tr").first();
    await firstRoasRow.getByText("DEMO-UNMATCHED-AD").first().waitFor({
      state: "visible",
    });

    // Switch to Campaigns tab -> verify Search residual campaign visible
    const campResp = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/ads/campaigns?") && res.status() === 200,
    );
    await page.getByText("Campaigns", { exact: true }).click();
    await campResp;
    await page
      .getByRole("region", { name: "Google Ads campaigns table" })
      .getByText("Demo_EU_Search_Residual")
      .waitFor({ state: "visible" });

    // Switch back to Shopping Offers, inspect product #1, then jump back via View in Ads ->
    await page.getByText("Shopping Offers (SKU)", { exact: true }).click();
    await offersTable
      .getByRole("link", { name: "Demo Pro Workstation 14 (Refurbished)" })
      .click();
    await page.waitForFunction(
      () => window.location.pathname === "/products/1",
    );
    await page.getByRole("link", { name: "View in Ads →" }).click();
    await page.waitForFunction(
      () =>
        window.location.pathname === "/channels/ads" &&
        new URL(window.location.href).searchParams.get("q") === "DEMO-PRO-001",
    );
    await page
      .getByRole("link", { name: /Back to Demo Pro Workstation 14/i })
      .waitFor({ state: "visible" });

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return adsAudit;
  },
);

await runScenario(
  "45-8b4-channels-mobile-390-and-dark-theme",
  "real-synthetic-api",
  { width: 390, height: 844 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(
      `${BASE}/channels/ads?store=demo_store_eu&${WINDOW_QUERY}`,
      { waitUntil: "networkidle" },
    );
    await page
      .locator('[aria-label="Google Ads Shopping offers list"]')
      .waitFor({ state: "visible" });
    const mobileAudit = await runAxeAndOverflowChecks(page, {
      shotName: "prod-8b4-channels-mobile-390",
    });

    // Verify 1440 dark theme on Channels (Ads)
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.evaluate(() =>
      window.localStorage.setItem("pip.colorScheme", "dark"),
    );
    await page.reload({ waitUntil: "networkidle" });
    await page
      .getByRole("region", { name: "Google Ads Shopping offers table" })
      .waitFor({ state: "visible" });
    const darkAudit = await runAxeAndOverflowChecks(page, {
      shotName: "prod-8b4-channels-dark-1440",
    });

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return { mobileAudit, darkAudit };
  },
);

// =============================================================================
// Phase 8B.5 — Actionable Store Pulse (/overview) & Data Stewardship (/stewardship)
// =============================================================================

await runScenario(
  "46-8b5-store-pulse-signals-and-drillthrough",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(`${BASE}/overview?store=demo_store_eu&${WINDOW_QUERY}`, {
      waitUntil: "networkidle",
    });

    await page
      .getByRole("heading", { level: 2, name: "Store Pulse" })
      .waitFor({ state: "visible" });
    await page
      .getByTestId("pulse-signal-ads-spend-and-attribution")
      .waitFor({ state: "visible" });

    // Verify factual 4-grain summary numbers from live synthetic DB
    await page.getByText("130 clicks").waitFor({ state: "visible" });
    await page.getByText("690 views").waitFor({ state: "visible" });
    await page.getByText("90.00 EUR").waitFor({ state: "visible" });

    const pulseAudit = await runAxeAndOverflowChecks(page, {
      shotName: "prod-8b5-store-pulse-1440",
    });

    // Switch Top Observed Products channel lens to Paid Ads & verify Shopping offer
    await page
      .locator('[aria-label="Top products channel lens"]')
      .getByText("Paid Ads (Shopping Spend)")
      .click();
    await page
      .getByRole("table", { name: "Top Shopping offers by Google Ads spend" })
      .getByText("DEMO-PRO-001")
      .first()
      .waitFor({ state: "visible" });

    // Signal drill-through 1: Filter duplicate SKU 'SSD' -> Products -> Return to Store Pulse
    await page.getByRole("link", { name: /Filter Products by 'SSD'/i }).click();
    await page.waitForURL(/\/products\?.*q=SSD/);
    await page
      .getByRole("link", { name: /Back to Store Pulse/i })
      .waitFor({ state: "visible" });
    await page.getByRole("link", { name: /Back to Store Pulse/i }).click();
    await page.waitForURL(/\/overview\?.*store=demo_store_eu/);

    // Signal drill-through 2: Review Unmatched Shopping Offers -> Ads filtered to unmatched
    await page
      .getByRole("link", { name: /Review Unmatched Shopping Offers/i })
      .click();
    await page.waitForURL(/\/channels\/ads\?.*match=unmatched/);
    await page
      .getByRole("region", { name: "Google Ads Shopping offers table" })
      .getByText("DEMO-UNMATCHED-AD")
      .first()
      .waitFor({ state: "visible" });
    await page.getByRole("link", { name: /Back to Store Pulse/i }).click();
    await page.waitForURL(/\/overview\?.*store=demo_store_eu/);

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return pulseAudit;
  },
);

await runScenario(
  "47-8b5-stewardship-pagination-evidence-and-cli-copy",
  "real-synthetic-api",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    await page.goto(`${BASE}/stewardship?store=demo_store_eu&${WINDOW_QUERY}`, {
      waitUntil: "networkidle",
    });

    await page
      .getByRole("heading", { level: 2, name: "Data Stewardship" })
      .waitFor({ state: "visible" });
    await page.getByTestId("candidate-card-1").waitFor({ state: "visible" });

    // Verify source registry, reconciliation candidate evidence, and synthetic fixture badge
    await page
      .getByRole("table", { name: "Registered catalog sources" })
      .getByText("demo_store_eu")
      .waitFor({ state: "visible" });
    await page
      .getByTestId("candidate-card-1")
      .getByText("exact_sku_gtin")
      .waitFor({ state: "visible" });
    await page
      .getByTestId("candidate-card-1")
      .getByText("Synthetic demo")
      .waitFor({ state: "visible" });

    const stewardshipAudit = await runAxeAndOverflowChecks(page, {
      shotName: "prod-8b5-stewardship-1440",
    });

    // Expand raw evidence JSON & verify CLI command switching
    await page.getByRole("button", { name: /Show raw evidence JSON/i }).click();
    await page
      .getByText(/"gtin": "8400000000011"/)
      .waitFor({ state: "visible" });

    await page
      .getByTestId("candidate-card-1")
      .getByText("Reject Candidate")
      .click();
    const cliText = await page.getByTestId("cli-command-1").innerText();
    assert.ok(
      cliText.includes("product_intelligence.cli reject-candidate 1"),
      `Expected accurate reject-candidate CLI command, got: ${cliText}`,
    );

    // Real Copy CLI click produces honest status feedback (Copied or explicit failure)
    await page
      .getByTestId("candidate-card-1")
      .getByRole("button", { name: /Copy CLI/i })
      .click();
    await page
      .getByTestId("candidate-card-1")
      .locator('[role="status"]')
      .waitFor({ state: "visible" });

    // Cross-screen link: Inspect Left Product -> Product Detail -> Back to Data Stewardship
    await page
      .getByTestId("candidate-card-1")
      .getByRole("link", { name: "Inspect" })
      .first()
      .click();
    await page.waitForURL(/\/products\/1\?.*store=demo_store_eu/);
    await page.getByRole("link", { name: /Back to Data Stewardship/i }).click();
    await page.waitForURL(/\/stewardship\?.*store=demo_store_eu/);

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return stewardshipAudit;
  },
);

await runScenario(
  "48-8b5-pulse-catalog-only-and-mobile-390",
  "controlled-interception",
  { width: 1440, height: 900 },
  async (page, { consoleErrors, pageErrors }) => {
    // 1. Controlled interception: catalog-only store on /overview shows no empty telemetry cards
    await page.route("**/api/v1/intelligence/context*", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          sources: [
            {
              code: "catalog_only_demo",
              name: "Catalog-Only Demo Store",
              source_type: "woocommerce",
              product_count: 12,
              last_import_at: "2026-11-23T09:00:00Z",
            },
          ],
          gsc_properties: [],
          ga4_properties: [],
          ads_accounts: [],
          categories: [],
          category_options: [],
        }),
      });
    });

    await page.goto(
      `${BASE}/overview?store=catalog_only_demo&${WINDOW_QUERY}`,
      { waitUntil: "networkidle" },
    );
    await page
      .getByText(
        /No analytical telemetry configured for Catalog-Only Demo Store/i,
      )
      .waitFor({ state: "visible" });
    assert.equal(
      await page.getByText("Organic Search (GSC)").count(),
      0,
      "Catalog-only Store Pulse must not render empty telemetry cards",
    );
    const catalogOnlyAudit = await runAxeAndOverflowChecks(page, {
      shotName: "prod-8b5-pulse-catalog-only-1440",
    });

    // Unroute to run real-synthetic-API mobile 390px audit on /overview & /stewardship
    await page.unroute("**/api/v1/intelligence/context*");
    await page.setViewportSize({ width: 390, height: 844 });

    await page.goto(`${BASE}/overview?store=demo_store_eu&${WINDOW_QUERY}`, {
      waitUntil: "networkidle",
    });
    await page
      .getByTestId("pulse-signal-ads-spend-and-attribution")
      .waitFor({ state: "visible" });
    const mobilePulseAudit = await runAxeAndOverflowChecks(page, {
      shotName: "prod-8b5-pulse-mobile-390",
    });

    await page.goto(`${BASE}/stewardship?store=demo_store_eu&${WINDOW_QUERY}`, {
      waitUntil: "networkidle",
    });
    await page.getByTestId("candidate-card-1").waitFor({ state: "visible" });
    const mobileStewardshipAudit = await runAxeAndOverflowChecks(page, {
      shotName: "prod-8b5-stewardship-mobile-390",
    });

    assert.equal(consoleErrors.length, 0);
    assert.equal(pageErrors.length, 0);
    return { catalogOnlyAudit, mobilePulseAudit, mobileStewardshipAudit };
  },
);

await browser.close();

const summary = {
  baseUrl: BASE,
  outputDir: OUT_DIR,
  passed: scenarioResults.filter((r) => r.status === "PASS").length,
  failed: failedCount,
  total: scenarioResults.length,
  scenarios: scenarioResults,
};

fs.writeFileSync(
  path.join(OUT_DIR, "e2e-report.json"),
  JSON.stringify(summary, null, 2),
);
console.log(JSON.stringify(summary, null, 2));

if (failedCount > 0) {
  process.exit(1);
}
