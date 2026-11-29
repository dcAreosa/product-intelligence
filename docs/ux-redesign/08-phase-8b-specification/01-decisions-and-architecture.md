# 01 — Final Product & Architecture Decisions (Phase 8B.0 Closure)

This document records all **accepted**, **revised**, and **deferred** product and architectural decisions governing Phase 8B implementation. It resolves `SD-01` through `SD-09` from earlier research and supersedes conflicting proposals in `docs/ux-redesign/05-design/` and Phase 8A/8A.2 exploration notes.

---

## 1. Decision Register Summary

| ID | Topic | Status | Authoritative Decision |
| :--- | :--- | :--- | :--- |
| **ADR 0011** | Frontend component & visualization stack | **Accepted** | **Mantine v8 (`AppShell`) + TanStack Table + lazy-loaded Recharts + React Router v7 + TanStack Query v5 + Zod + generated `schema.ts`**. Historical `shadcn/ui` preference is superseded. Do not reopen without a demonstrable blocker. |
| **IA-01** | Information architecture pattern | **Accepted (Revised)** | Task-Centered Hub-and-Spoke IA with 4 primary areas (**Products**, **Channels**, **Overview / Store Pulse**, **Data Stewardship**) and 5 supporting workspaces (`Product Detail`, `Product Comparison`, `Period Comparison`, `Cohort Benchmarking`, `Contextual Provenance`). |
| **SD-01** | Initial default landing screen | **Revised** | **`Products` (`/products`) is the initial default landing for Phase 8B** across all stores. Retain `Overview / Store Pulse` (`/overview`) as a destination, but do NOT promote it to default until promotion criteria (§2.5) are satisfied. |
| **SD-02** | Reconciliation & Data Stewardship scope | **Accepted (Read-Only)** | `Data Stewardship` remains **read-only** over HTTP (`GET /api/v1/reconciliation/candidates/page`, `/reconciliation/summary`, `/ingestion/*`). No reconciliation mutation HTTP API is authorized in Phase 8B. CLI command helpers must be accurate and strictly non-executing. |
| **SD-03** | Catalog vs. Explorer consolidation | **Accepted (Amended)** | Merge Catalog and Explorer into one **`Products`** workspace with two explicit modes: **`Selected Store`** (multi-channel or capability-driven catalog-only) and **`All Stores Catalog`** (cross-store catalog attributes via `GET /api/v1/products`, zero currency aggregation). |
| **SD-04** | Embedded AI Analyst dock | **Deferred** | Deferred from Phase 8B acceptance. Do not ship a stubbed or nonfunctional chat panel as a completed feature. Keep contextual AI contracts documented for a later milestone once an approved inference provider is operational (`ADR 0010`). |
| **SD-05** | Catalog-only store experience | **Accepted (Amended)** | **Capability-driven** — never hardcode `digalco_woocommerce` as permanently catalog-only. Derive analytical availability dynamically from `GET /api/v1/intelligence/context` property/account bindings, and provide meaningful catalog-only workflows. |
| **SD-06** | DAM `?embed=1` framing | **Deferred** | Deferred until a concrete DAM integration contract exists. Avoid scattering preemptive `?embed=1` conditionals across Phase 8B routes and components. |
| **SD-07** | Client cache & data freshness policy | **Revised** | Reject a single universal `2–5 min` cache lifetime. Use **query-specific staleness/refresh policies** (§4.3) and clearly distinguish browser cache freshness, last API fetch, last successful ingestion, and reporting-window coverage. |
| **SD-08** | Comparison & Cohort KPI selection | **Accepted (Refined)** | Default to a contextual core metric preset of approximately **6–8 metrics** where appropriate (do not force exactly 8 across every mode), with organized opt-in metric groups respecting source coverage, currencies, and comparability. |
| **SD-09** | Theme mode & accessibility baseline | **Accepted** | Light-first restrained Mantine v8 analytical aesthetic with verified dark mode support and mandatory hardened WCAG 2.2 AA contrast tokens (`0` serious/critical Axe violations). |

---

## 2. Overview / Store Pulse Amendment (`SD-01` Revision)

Earlier Phase 8A.2 research recommended `Overview / Store Pulse` as the default landing for telemetry-enabled stores. Phase 8B.0 **revises** this: **`Products` is the initial default landing for Phase 8B.**

### 2.1 Intended Analytical Purpose
`Overview / Store Pulse` (`/overview`) is an **evidence-backed investigation launchpad** for a single selected store within the active reporting window. Its job is to surface concrete, verifiable analytical signals and route operators directly into `Products`, `Product Detail`, `Channels`, or `Data Stewardship` with context preserved.

It MUST NOT become:
- A static collection of decorative KPI trophy cards without drill-through;
- Primarily a wall of data-quality warnings;
- An opaque "Opportunity Score" engine (`ADR 0005` prohibits opaque composite scores);
- A claim of causal attribution or confirmed WooCommerce order revenue/profitability where only GA4 item events or Ads attributed conversion value exist.

### 2.2 Required Actionable Signals
A production-ready Overview answers six concrete analytical questions using factual observations:

1. **Which products merit immediate attention?** Top products by verified organic clicks/impressions or Shopping spend alongside explicit stock/attribution status, with direct `Inspect Product` drill-through.
2. **Which products show substantial organic visibility?** High-impression / top-click GSC products (and unmatched product-like URLs from `/api/v1/gsc/pages`) linking directly into `Products` or `Channels > GSC`.
3. **Where is paid spend concentrated?** Top Google Ads Shopping spend SKUs (`GET /api/v1/ads/products`) contrasted with non-Shopping residual campaign spend (`GET /api/v1/ads/summary` + `/campaigns`), linking directly into `Channels > Ads` or `Product Detail`.
4. **Which observations suggest weak engagement or incomplete attribution?** High-impression / zero-click or active-spend / zero-conversion verified-zero observations (strictly labeled as observed values, never opaque scores) plus unmatched/ambiguous channel observations (`unmatched_potential_product`, ambiguous GA4 `itemId`, unmatched Shopping SKU).
5. **What coverage or identity problems materially affect interpretation?** Compact disclosure of `partial` / `outside_coverage` source windows, legacy vs. preferred GA4 property warnings (`zoca-es` vs `zoca-ga4`), `is_historical_commercial_context`, and active duplicate-SKU collisions (e.g., `ambiguous_skus`).
6. **Which findings can the user investigate immediately?** Every signal card or row MUST carry an explicit, clearly labeled contextual action (e.g., `Inspect Product`, `Filter Products by 'SSD'`, `Open Unmatched Shopping SKUs`, `Review Pending Candidates`) that preserves store, reporting window, and return-origin state.

### 2.3 Supporting Existing API Endpoints & Missing Capabilities
- **Available today (parallel fan-out via TanStack Query — no single `/overview` endpoint exists):**
  - `GET /api/v1/intelligence/context` (store capabilities, active properties, freshness/coverage context)
  - `GET /api/v1/intelligence/products` (top products sorted by `gsc_clicks`, `gsc_impressions`, `ads_cost`, `ads_conversion_value`)
  - `GET /api/v1/gsc/summary`, `GET /api/v1/analytics/summary`, `GET /api/v1/ads/summary` (4-grain channel summaries and attribution totals)
  - `GET /api/v1/ads/products`, `GET /api/v1/gsc/pages`, `GET /api/v1/analytics/items` (channel exception counts/samples)
  - `GET /api/v1/reconciliation/summary`, `GET /api/v1/ingestion/sources` (stewardship and sync status)
- **Missing capabilities affecting Overview richness:**
  - `API-09`: `/api/v1/intelligence/products` cannot yet sort by `ga4_items_viewed`, `ga4_items_purchased`, `ga4_item_revenue`, or `ads_roas` (workaround: source GA4 top-product signal from `GET /api/v1/analytics/products`).
  - `API-10`: `GET /api/v1/ads/products` lacks server-side `sort_by` (cannot guarantee global top-spend Shopping offer across multiple pages without backend sort support).
  - No dedicated `/api/v1/overview` aggregation endpoint (acceptable in Stage 8B.5 using bounded parallel TanStack Query calls; evaluate only if measured p95 latency exceeds acceptable thresholds).

### 2.4 Drill-Through Behavior
- Clicking a product signal navigates to `/products/:canonicalId` with active store, window, and `from=overview` return breadcrumb (`← Back to Store Pulse`).
- Clicking a filtered discovery signal (e.g., ambiguous SKU `'SSD'`) navigates to `/products?store=...&q=SSD&from=...&to=...`.
- Clicking a channel attribution signal navigates to `/channels/{gsc|ga4|ads}` pre-filtered to the relevant match status (`unmatched`, `ambiguous`) with active store, property, and window preserved.
- Clicking a stewardship signal navigates to `/stewardship` with the relevant status/query filter applied.

### 2.5 Conditions to Promote Overview to Default Landing Later
`Overview / Store Pulse` may be promoted from a secondary destination to the default landing for telemetry-enabled stores **only after** all of the following conditions are verified in production against real/seeded datasets:
1. Stage 8B.5 ships all six evidence-backed signal classes above with live API backing and zero placeholder/static metrics.
2. Every signal executes a real, context-preserving drill-through verified by automated browser tests.
3. Initial Overview load meets interactive responsiveness targets (avoiding `> 5s` uncached blocking waits from `API-01`/`API-02` fan-out).
4. Capability-driven gating guarantees catalog-only stores still land cleanly on `Products` without empty telemetry chrome.
5. Product owner explicitly signs off on promotion after reviewing the live Stage 8B.5 Overview in the browser.

---

## 3. Products Workspace, Store Scoping & Capability-Driven Catalog-Only Mode (`SD-03`, `SD-05`)

Catalog and Product Explorer are merged into a single **`Products`** workspace (`/products`) with two explicit operating modes:

### 3.1 Mode A — `Selected Store` (Default)
- **Backing API:** `GET /api/v1/intelligence/products` (`source_code`, `date_from`, `date_to` required; supports `q`, `category`/`external_category_id`, `status`, `stock_status`, `sort_by`, `sort_dir`, `page`, `page_size <= 100`).
- **Behavior:** Shows commercial catalog snapshot attributes alongside authorized GSC, GA4, and Google Ads observations for the selected store and reporting window.
- **Isolation:** Strictly scoped to one `source_code`, one currency, and compatible store-bound analytical properties returned by `GET /api/v1/intelligence/context`.

### 3.2 Mode B — `All Stores Catalog`
- **Backing API:** `GET /api/v1/products` (`source_code` omitted; supports `q`, `status`, `stock_status`, `page`, `page_size <= 100`).
- **Scope & Limitations (Explicitly Disclosed):**
  - Displays **catalog snapshot attributes only** across authorized stores (Store badge, Canonical/Source identity, SKU, Title, Price with per-row currency, Stock status/quantity, Publish status).
  - **Explicitly excludes** channel telemetry columns (GSC, GA4, Ads), category dropdown filtering (not supported cross-store on `GET /api/v1/products`), server-side metric sorting (not supported on `GET /api/v1/products`), cross-store product comparison selection, and **never aggregates prices or totals across currencies (`EUR` vs `USD`)**.
  - Explicitly distinguishes **source-product identity** (`source_code` + `external_id`) from **canonical product identity** (`canonical_product_id` + `confirmed_members`), never implying source IDs are interchangeable across stores.
  - Selecting `Inspect` on an All Stores row navigates to `/products/:canonicalId` scoped to that row's store (`source_code`) while preserving a `"← Back to Products (All Stores Catalog)"` return trail.
  - Respects `PrincipalContext` store authorization enforced server-side on `GET /api/v1/products`.

### 3.3 Capability-Driven Catalog-Only Mode
- **Zero hardcoded store rules:** Never hardcode `source_code === "digalco_woocommerce"` to disable analytics.
- **Dynamic capability derivation:** Read eligible `gsc_properties`, `ga4_properties`, and `ads_accounts` for the selected `source_code` from `GET /api/v1/intelligence/context`:
  - `hasGsc = compatibleGscProperties.length > 0`
  - `hasGa4 = compatibleGa4Properties.length > 0`
  - `hasAds = compatibleAdsAccounts.length > 0`
  - `hasAnyTelemetry = hasGsc || hasGa4 || hasAds`
- **Adaptive behavior:**
  - If `hasAnyTelemetry === false`, hide empty telemetry columns in `Products`, disable or gracefully explain `Channels` and `Store Pulse` (auto-routing to `Products` if the user switches from a telemetry store to a catalog-only store while on `Channels`/`Overview`), and adapt automatically the moment any GSC, GA4, or Ads property is configured for that store in the future.
  - If only a subset of channels is configured (e.g., GSC + GA4 without Ads), show only the configured channel columns/tabs cleanly.
- **Meaningful Catalog-Only Tasks Supported (Not Merely Hidden Analytics):**
  1. Fast catalog search by SKU, title, or `external_id`, plus filtering by `external_category_id`, publish `status`, and snapshot `stock_status`.
  2. Snapshot price and stock auditing (including `is_historical_commercial_context` disclosure and `catalog_synced_at` timestamp).
  3. Product Detail inspection: canonical vs. source product mapping, `confirmed_members` cross-store links, WPML localized URLs (`wpml_translation` vs `wpml_display_fallback`), and SKU/identity warnings.
  4. Cross-store lookup via `All Stores Catalog` and cross-store match candidate review in `Data Stewardship`.

---

## 4. Finalized Deferred & Operational Policy Decisions (§12)

### 4.1 Read-Only Data Stewardship (`SD-02`)
- `Data Stewardship` (`/stewardship`) is strictly **read-only** over HTTP, consuming `GET /api/v1/ingestion/sources`, `GET /api/v1/ingestion/runs`, `GET /api/v1/reconciliation/summary`, and `GET /api/v1/reconciliation/candidates/page`.
- No authenticated reconciliation write endpoints (`accept`/`reject`/`split`) are authorized in Phase 8B (`ADR 0003` boundary preserved).
- CLI command helpers MUST generate accurate, copyable read-only-inspected CLI strings (matching `backend/src/product_intelligence/cli.py`), NEVER execute mutations automatically, and ONLY report `"Copied"` when `navigator.clipboard.writeText(...)` resolves (providing a selectable `<Code>` fallback when clipboard access is denied/unavailable).

### 4.2 Deferred DAM Embedding (`SD-06`)
- Defer `?embed=1`, iframe chromeless modes, and postMessage bridges until an authoritative DAM integration contract is defined.
- Keep `AppShell` and routes cleanly structured without scattering speculative `?embed=1` conditionals through Phase 8B components.

### 4.3 Query-Specific Data Freshness & Staleness Policy (`SD-07` Revision)
Do NOT apply one blanket `2–5 min` TanStack Query `staleTime` across all endpoints. Use query-specific caching matched to data volatility:

| Query Category | Endpoints | Recommended `staleTime` | `gcTime` | Refresh Behavior |
| :--- | :--- | :--- | :--- | :--- |
| **Store / Property / Context Metadata** | `GET /api/v1/intelligence/context`, `/gsc/properties`, `/analytics/properties`, `/ads/accounts`, `/ingestion/sources` | `15 min` | `60 min` | Revalidated on explicit `Refresh` or manual reload; rarely changes within a session. |
| **Historical Analytical Windows (`date_to < today`)** | `/intelligence/products`, `/products/{id}/performance`, `/comparisons/*`, `/gsc/*`, `/analytics/*`, `/ads/*` | `10 min` | `30 min` | Window observations change only after a new CLI ingestion run; avoids redundant heavy GSC/Explorer fetches when navigating back/forward. |
| **Recent / Rolling Windows (`date_to >= today - 2d`)** | Same analytical endpoints when window touches recent days | `3 min` | `15 min` | Shorter client staleness so newly ingested runs appear promptly without refetching on every focus event (`refetchOnWindowFocus: false`). |
| **Operational Stewardship & Runs** | `GET /api/v1/ingestion/runs`, `/reconciliation/summary`, `/reconciliation/candidates/page` | `1 min` | `10 min` | Operators checking a newly completed CLI import or candidate run see current DB state rapidly. |

**Mandatory Four-Way Freshness Distinction in UI Copy:**
Every freshness indicator and `ProvenanceDrawer` MUST clearly separate:
1. **Browser cache freshness** — whether the view is served from TanStack Query memory cache (`cached` vs `fetching`).
2. **Last API fetch** — exact local timestamp when the browser last queried FastAPI (`Fetched HH:MM:SS`).
3. **Last successful source ingestion** — backend-reported timestamp of the latest completed CLI import per source (WooCommerce catalog snapshot, GSC, GA4, Ads).
4. **Reporting-window coverage** — exact `covered_from..covered_to` and `covered_days / requested_days` (`complete`, `partial`, `outside_coverage`) per source timezone.

**Honest `Refresh` Control Rule:** The UI `Refresh` button MUST be labeled/tooltipped cleanly as **`Refresh from API`** (e.g., tooltip: *"Re-queries the PIP API for latest stored data; does not trigger external WooCommerce, GSC, GA4, or Google Ads imports"*).

### 4.4 Deferred Embedded AI Analyst Dock (`SD-04`)
- `POST /api/v1/intelligence/analyst/query` exists in OpenAPI v1, but an approved live inference provider is not yet benchmarked or deployed (`ADR 0010` Phase 7.1B.2 pending).
- Therefore, the Embedded AI Analyst Dock is **explicitly deferred** from Phase 8B.1–8B.6 acceptance. Do not render a dead/stubbed chat drawer in production during Phase 8B.
- Retain the contextual handoff contract (`source_code`, `date_from`, `date_to`, optional `canonical_product_id`, `executed_tools`, `supporting_metrics` deep-links, and `403`/`503` fail-closed handling) in this specification for the subsequent AI UI milestone.
