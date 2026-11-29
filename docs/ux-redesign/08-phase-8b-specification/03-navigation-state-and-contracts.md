# 03 — Production Navigation, State Ownership, Comparison Rules & Prototype-vs-Production Contract

This document defines the exact production state model (`react-router` v7 + `zod` + `@tanstack/react-query` v5), required navigation acceptance scenarios (§6), Comparison & Cohort behavioral contracts (§5), Prototype-vs-Production discrepancy matrix (§10), and canonical fixture testing strategy.

---

## 1. Production State Ownership Contract (Single Source of Truth)

No piece of state may be duplicated across conflicting stores. Every analytical and UI state value has **exactly one** authoritative owner:

| State Value | Authoritative Owner | URL Param / Key Format | Validation & Recovery Rule |
| :--- | :--- | :--- | :--- |
| **Selected store** | **Shareable URL state** | `?store=<source_code>` | Validated against `GET /api/v1/intelligence/context` authorized sources. If missing or invalid/unauthorized, fall back cleanly to first authorized store and show a dismissible recovery notice (never crash). |
| **Products scope mode** | **Shareable URL state** | `?scope=selected_store\|all_stores` | Zod enum defaulting to `selected_store`. Switching to `all_stores` clears single-store `category`, telemetry `preset`, and disables compare checkboxes cleanly. |
| **Reporting date window** | **Shareable URL state** | `?from=YYYY-MM-DD&to=YYYY-MM-DD` | Zod schema enforcing `from <= to`, valid ISO dates, and `AnalyticalWindowPolicy` (`<= 366d` overview/products/channels; `<= 180d` compare/cohort). Invalid URL dates recover to default window with non-blocking inline banner. |
| **Search query** | **Shareable URL state** (debounced write) | `?q=<string>` | Trimmed string (`<= 120` chars); typing uses local input draft (transient) and commits to URL (`replace: true`) after `300ms` debounce or `Enter`, resetting `page=1`. |
| **Filters (category, stock, status, channel match status, candidate filters)** | **Shareable URL state** | `?category=<external_category_id>&stock=<stock_status>&status=<pub_status>&match=<match_status>` | Validated against allowed enums / store `category_options`; obsolete `category` on store switch is stripped cleanly and resets `page=1`. |
| **Sort field & direction** | **Shareable URL state** | `?sort=<field>&dir=asc\|desc` | Zod enum strictly restricted to backend-supported fields on the active endpoint (e.g., `10` fields on `GET /api/v1/intelligence/products`). Invalid sort values fall back to default sort without firing `422`. |
| **Page & page size** | **Shareable URL state** | `?page=<int>&pageSize=<int>` | Positive integers clamped to endpoint max (`pageSize <= 100`, default `25`). Out-of-range page recovers to `page=1`. |
| **Selected product** | **Shareable URL path** | `/products/:canonicalId` (plus optional `?sourceProductId=<id>`) | Positive integer path param; `404` or unauthorized store scope renders an explicit recovery card linking back to `/products`. |
| **Comparison selections** | **Shareable URL state** on `/compare` + **Router/Session store** when browsing `/products` (mirrored to URL on Compare launch) | `?ids=101,102,105` (on `/compare`); lightweight in-memory session selection provider across `/products` -> `/compare` | Deduplicated integers (`2–5` required for comparison). Reconciled automatically whenever `store` changes (removing IDs outside the new store with an explicit notice). Never silently substitutes unselected products. |
| **Comparison mode & target** | **Shareable URL state** | `?mode=products\|periods\|cohort&target=<canonicalId>` | Zod enum defaulting to `products`; `periods` and `cohort` require valid `target` (or prompt user to select a target product). |
| **Channel & property/account context** | **Shareable URL path + params** | `/channels/:channel` (`gsc\|ga4\|ads`) + `?gsc=<id>&ga4=<id>&ads=<id>` | Validated against compatible properties/accounts for the active `store`. Legacy GA4 property (`zoca-es`) is never auto-selected over preferred `zoca-ga4` unless explicitly requested in URL. |
| **Return-to-origin trail** | **Router location state** (`location.state.returnTo` + `returnLabel`) with safe URL fallback | Transient router navigation state (e.g., `{ returnTo: "/products?store=zoca&q=SSD&page=2", returnLabel: "Products (filtered \"SSD\")" }`) | If user reloads `/products/:id` directly in a new tab (empty `location.state`), `← Back to Products` gracefully links to `/products?store=<active>&from=<from>&to=<to>` preserving active store/window. |
| **API responses & freshness timestamps** | **TanStack Query cache** | Structured query keys `["intelligence", "products", store, from, to, ...]` | Query-specific `staleTime` (`01-decisions-and-architecture.md` §4.3); `AbortSignal` cancels superseded in-flight requests; `dataUpdatedAt` drives `"Last API fetch"`. |
| **Transient UI chrome** | **Local React component state** | Drawer open/closed, focused explanation payload, active chart vs table toggle, filter draft input, clipboard status | Ephemeral per mount; never stored in URL or localStorage. |
| **Persistent UI preferences** | **`localStorage`** | `pip.colorScheme` (`light\|dark`), `pip.products.columnPreset`, `pip.products.pageSize`, `pip.compare.metricGroups` | Strictly non-analytical UX defaults; URL params always override saved preferences on deep links. |

---

## 2. Required Production Navigation Acceptance Scenarios (§6)

Stages **8B.1–8B.3** MUST verify all nine scenarios via automated integration / Playwright browser tests (using real `react-router` v7 navigation, never simulated in-memory tab switching):

| # | Scenario | Required Production Behavior & Pass Criterion | Owner Stage |
| :--- | :--- | :--- | :--- |
| **1** | **Open a filtered Products URL in a new tab** | Navigating directly to `/products?store=demo_store_eu&q=SSD&stock=instock&sort=gsc_clicks&dir=desc&page=1` hydrates exact inputs, issues one matching API query, and renders filtered rows. | 8B.1 / 8B.2 |
| **2** | **Open a Product Detail from that list** | Clicking `Inspect` navigates to `/products/:id?store=demo_store_eu&from=...&to=...` carrying `location.state.returnTo` for the exact filtered list URL. | 8B.2 |
| **3** | **Return to the original filtered list** | Clicking `← Back to Products (filtered "SSD")` restores exact `q`, `category`, `stock`, `sort`, `dir`, and `page` URL params and serves cached results immediately (`0ms` flash-free via TanStack Query). | 8B.2 |
| **4** | **Reload Product Detail directly** | Hard-refreshing `/products/:id?store=...&from=...&to=...` reloads product detail cleanly from API and renders safe fallback `← Back to Products` preserving store and window. | 8B.2 |
| **5** | **Use browser Back and Forward** | Native browser Back/Forward buttons traverse `Products` -> `Product Detail` -> `Compare` -> `Channels` without broken states, stale store data, or infinite redirects. | 8B.1 / 8B.2 |
| **6** | **Change store while a comparison selection exists** | Switching `store` reconciles selected `compareIds`: IDs belonging to the previous store are cleared/filtered with a clear non-blocking status message; no cross-store comparison POST is ever issued. | 8B.3 |
| **7** | **Open a valid comparison deep link** | Opening `/compare?mode=products&store=demo_store_eu&from=...&to=...&ids=101,102,103` directly in a fresh browser tab validates IDs and fetches `POST /api/v1/intelligence/comparisons/products` immediately. | 8B.3 |
| **8** | **Recover gracefully from invalid or obsolete URL parameters** | Malformed dates (`from > to`, `> 366d`), invalid `sort`, unknown `store`, non-numeric `ids`, or `< 2` IDs on `/compare` never crash or fire `422` loops — URL recovers cleanly with explicit user guidance. | 8B.1 / 8B.3 |
| **9** | **Navigate between channel and product investigations without reconstructing context** | Jumping `Channels > Ads` -> `Inspect Product` -> `Compare with Peers` -> `← Back` preserves active `store`, `from..to`, compatible property/account IDs, and channel filter origin throughout. | 8B.2 / 8B.4 |

---

## 3. Comparison & Cohort Workflow Contracts (§5)

### 3.1 Discoverability & Entry Points
Comparison MUST be directly discoverable from:
1. `Products` row checkboxes + contextual `Comparison Tray` (`Compare (N)`).
2. `Product Detail` action buttons (`Compare with Peers`, `Compare Periods`, `Benchmark in Cohort`).
3. Nested navigation entry **`Compare & Cohort`** under `Products` (showing live count of valid selected products).
4. Directly bookmarkable `/compare` URLs (`/compare?mode=products&ids=...`, `/compare?mode=periods&target=...`, `/compare?mode=cohort&target=...`).

### 3.2 Product Comparison Selection Rules
- **Clean cold start:** Begin with **0 selected products** unless valid `?ids=...` exist in the URL or were explicitly selected by the user during the session.
- **2–5 valid same-store products required:** Enforce `2 <= validIds.length <= 5` within the active `store`.
- **Zero silent substitution:** Never silently replace missing or invalid selections with arbitrary catalog rows (`slice(0, 3)`).
- **Clear empty & invalid states:** When `0` or `1` product is selected (or URL IDs are invalid/cross-store), render an informative state with direct actions: **`Browse Products to Select`** and inline product search/picker to add valid same-store SKUs.
- **Store/scope reconciliation:** Changing `store` or entering `All Stores Catalog` reconciles selection cleanly so mixed-store or mixed-currency comparisons can never occur.

### 3.3 Cohort Benchmarking Rules
- **Actual target resolution:** Always call `POST /api/v1/intelligence/comparisons/cohort` for the actual investigated `target` product (`canonical_product_id` + `source_code` + reporting window).
- **Never substitute an unrelated cohort:** If the target product has no resolvable category or cohort peers are unavailable, display the exact backend reason/status rather than falling back to a default product's cohort.
- **Preserve insufficient evidence:** Respect `MIN_BENCHMARK_OBSERVED_SIZE = 3` (`ADR 0005`): show `observed_count / eligible_size`, withhold percentiles when `n < 3`, and render explicit `Insufficient evidence` status rather than misleading ranks.

### 3.4 Contextual Core KPI Selection (`SD-08`)
- Default comparison and cohort tables to a **contextual core metric preset (~6–8 metrics)** tailored to the active store's configured sources (do not force exactly 8 rows if a store only has GSC + GA4 or catalog-only attributes).
- Provide organized optional metric group chips (**Commercial Snapshot**, **Organic Search (GSC)**, **Behavioral (GA4)**, **Paid Shopping (Ads)**) so analysts can expand up to all 19 `METRIC_REGISTRY` metrics on demand while respecting per-metric comparability, currencies, and coverage.

---

## 4. Prototype-vs-Production Discrepancy Matrix (§10)

The isolated Mantine v8 prototype (`http://localhost:5174/`, located outside the repository in scratch storage) validated visual direction, layout hierarchy, and WCAG 2.2 AA contrast tokens. It MUST NOT be mistaken for production implementation:

| Capability | Implemented in Prototype | Simulated in Prototype | Specified for Production (Phase 8B) | Supported by Current API (`openapi.v1.json`) | Requires Further Implementation |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Mantine v8 AppShell + WCAG AA Theme (`0` Axe)** | Yes (`createTheme` + `cssVariablesResolver`, `12/12` views `0` Axe) | No | Yes (Stage 8B.1 production theme module) | N/A (Frontend) | Port hardened theme tokens into `frontend/src/` (Stage 8B.1) |
| **URL Routing & Back/Forward State** | Partial (`window.location.search` initial read only) | In-memory React `useState` navigation | Full `react-router` v7 + `zod` URL state & 9 acceptance scenarios | N/A (Frontend) | Implement router + URL state hooks (Stage 8B.1–8B.3) |
| **Global Reporting Date Window** | Static display (`Demo Window (Fixed Synthetic): 2026-10-26 → 2026-11-22`) | Fixed synthetic dates | Interactive `@mantine/dates` range picker + presets + Zod `366d`/`180d` bounds | Yes (`date_from`, `date_to` on all analytical routes) | Build interactive validated Date Window picker (Stage 8B.1) |
| **Products (`Selected Store` vs `All Stores Catalog`)** | Yes (synthetic `10`-row toggle; hides telemetry in `All Stores`) | Client-side array filtering/sorting | Server-paginated `GET /api/v1/intelligence/products` & `GET /api/v1/products` | Yes (Note `API-09`: missing GA4 & `ads_roas` sort) | Wire TanStack Query + server pagination/sorting (Stage 8B.2) |
| **Capability-Driven Catalog-Only Mode** | Yes (`hasTelemetry` flag on `demo_catalog_only`) | Synthetic boolean | Derived from `GET /api/v1/intelligence/context` properties/accounts | Yes (`GET /api/v1/intelligence/context`) | Wire dynamic capability hook (Stage 8B.1–8B.2) |
| **Product Detail & Gap-Honest Charts** | Yes (`connectNulls={false}`, `Show Data Table`, WPML tab) | Static 14-day synthetic arrays | Live `/intelligence/products/{id}` + `/performance` + `Product Scope` selector | Yes (`API-04` store-vs-product quality note) | Wire lazy-loaded Recharts + scope selector (Stage 8B.2) |
| **Product Comparison (`2–5` explicit selection)** | Yes (empty default, zero silent fallback, row-owned units, explicit Demo button) | Synthetic client lookup | Live `POST /api/v1/intelligence/comparisons/products` + URL `?ids=` + KPI group toggles | Yes | Wire API + picker + store reconciliation (Stage 8B.3) |
| **Period Comparison & Cohort Benchmark** | Static design examples explicitly labeled `#9001` | Fixed synthetic data for `#9001` | Live `POST /comparisons/periods` & `/comparisons/cohort` for actual target product | Yes | Wire live target resolution & `n < 3` states (Stage 8B.3) |
| **Channels (`GSC`, `GA4`, `Paid Ads`)** | Yes (exception drill-through table) | Static `10`-row synthetic exceptions | Full `/gsc/*`, `/analytics/*`, `/ads/*` incl. `/ads/products` & Attribution Composition Bar | Yes (`API-10`: `/ads/products` lacks `sort_by`) | Wire all 3 channel workbenches & property selectors (Stage 8B.4) |
| **Overview / Store Pulse** | Yes (secondary nav destination with drill-through cards) | Static summary numbers | Evidence-backed Stage 8B.5 launchpad fanning out to live summary/top/exception APIs | Yes (parallel fan-out; no single `/overview` route) | Implement live signals & verify promotion criteria (Stage 8B.5) |
| **Data Stewardship & Clipboard Helper** | Yes (real `navigator.clipboard.writeText` + `<Code>` fallback) | Static 2-row synthetic candidates | Live `/ingestion/{sources,runs}`, `/reconciliation/summary`, `/reconciliation/candidates/page` | Yes (`API-11`: identifier history has no HTTP route) | Wire paginated candidate triage & accurate CLI builder (Stage 8B.5) |
| **Embedded AI Analyst Dock** | Not built (intentionally omitted) | N/A | Deferred from Phase 8B acceptance (`SD-04`) | Endpoint exists (`POST /intelligence/analyst/query`); live inference deferred (`ADR 0010`) | Separate later milestone after Phase 7.1B.2 |

---

## 5. Canonical Fixture & Integration Testing Strategy (§10)

Prototype fixture IDs (`#9001`–`#9801` in `syntheticFixtures.ts`) are **design-only identifiers** and MUST NOT be assumed to match database primary keys or live API payload shapes.

Production Phase 8B testing MUST follow one canonical three-tier fixture strategy:
1. **Unit & Component Tests (`Vitest` + Testing Library):** Construct strictly typed fixtures imported directly from `frontend/src/api/generated/schema.ts` (zero hand-invented wire shapes) covering all 7 `AiMetricStatus` states, 3 `AiCoverageStatus` states, `observed_zero` formatting, `not_observed` gaps, and invalid URL recovery.
2. **Backend-Backed Browser & E2E Tests (`Playwright` + `@axe-core/playwright`):** Target a dedicated local test PostgreSQL database (`TEST_POSTGRES_DB` containing `test`, never `product_intelligence`) populated exclusively via PIP's deterministic CLI seeder (`uv run python -m product_intelligence.cli seed-demo`, `infrastructure/db/demo_seeder.py`). Tests resolve canonical IDs dynamically from `GET /api/v1/intelligence/products` or `GET /api/v1/products` by known synthetic SKU (`DEMO-PRO-001`, `SSD`, `DEMO-ZERO-003`, `DEMO-CURR-006`) rather than hardcoding database autoincrement IDs.
3. **Zero Commercial Data Exposure:** Never capture, commit, or assert against live Zoca or Digalco commercial catalog titles, SKUs, or metrics in automated test suites or repository screenshots.
