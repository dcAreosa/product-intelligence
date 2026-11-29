# 05 — Final Phase 8B Implementation Roadmap (Stages 8B.1–8B.6)

This document defines the approved six-stage production implementation sequence for rebuilding PIP's frontend in `frontend/src/` on **Mantine v8 + TanStack Table + lazy-loaded Recharts + React Router v7 + TanStack Query v5 + Zod** (`ADR 0011`).

**Governance Rule:** Do not begin Stage 8B.1 until the Product Owner has reviewed and approved Phase 8B.0 closure. **Embedded AI Analyst UI remains a separate later milestone** outside Phase 8B acceptance.

---

## Stage Sequencing & Stage-Gate Acceptance Criteria

### Stage 8B.1 — Design-System and Application Foundation
- **Scope:**
  - Install approved MIT dependencies (`@mantine/core@^8.3.18`, `@mantine/hooks`, `@mantine/dates`, `@tanstack/react-table`, `@tanstack/react-query`, `react-router@^7`, `zod`, `recharts`, `lucide-react`) while preserving `frontend/src/api/generated/schema.ts`.
  - Author centralized hardened Mantine v8 theme (`createTheme` + `cssVariablesResolver` WCAG 2.2 AA contrast tokens for light and dark schemes, `tabular-nums`, amber alert styles).
  - Build `AppShell` navigation layout (4 primary areas: `Products` default, `Channels`, `Overview / Store Pulse`, `Data Stewardship` + nested `Compare & Cohort`), compact Context Strip, `Refresh from API` control, and `ProvenanceDrawer`.
  - Implement `react-router` v7 + `zod` URL state parsing/validation/recovery (`store`, `scope`, `from`, `to`, `q`, `category`, `stock`, `sort`, `dir`, `page`, `pageSize`, `ids`, `mode`, `target`, property IDs) and capability derivation from `GET /api/v1/intelligence/context`.
  - Configure TanStack Query client with query-specific `staleTime`/`gcTime` policies (`01-decisions-and-architecture.md` §4.3), `AbortSignal` propagation, and typed API wrappers bound to `generated/schema.ts`.
  - Build core analytical primitives: `MetricValueCell` (all 7 `AiMetricStatus` states, clean `0` without `(0 obs)`), `SemanticPill`, `CoverageStrip`, `ApiErrorBanner` (`detail` + collapsible `request_id`), and `AnalyticalDataTable` shell.
- **Acceptance Criteria:**
  - `pnpm lint && pnpm format:check && pnpm typecheck && pnpm check:api-types && pnpm test && pnpm build` pass cleanly.
  - Unit tests cover all 7 `AiMetricStatus` states, 3 `AiCoverageStatus` states, Zod URL validation/recovery (Scenario 8), and capability derivation (no hardcoded `digalco_woocommerce` check).
  - Reviewable browser output: interactive Mantine shell in light/dark/mobile (`1440px` & `390px`) with live `GET /api/v1/intelligence/context`, `0` console errors, `0 px` doc overflow, and `0` serious/critical Axe violations.

### Stage 8B.2 — Product Discovery and Investigation (`Products` & `Product Detail`)
- **Scope:**
  - Implement unified **`Products` (`/products`)** as the default landing route:
    - `Selected Store` mode wired to `GET /api/v1/intelligence/products` (server-side search with `300ms` debounce, `external_category_id` filter, stock/status filter, honest server-side sorting on the `10` supported fields with `API-09` non-sortable disclosure + GA4 pivot, server pagination, column presets, sticky `Product`/`Inspect`, desktop density without cell clipping).
    - `All Stores Catalog` mode wired to `GET /api/v1/products` (cross-store catalog attributes only, per-row currency, zero cross-currency totals, explicit source vs canonical identity).
    - Capability-driven `Commercial Catalog Mode` for stores without configured telemetry (hiding empty telemetry columns cleanly while supporting search, filtering, snapshot inspection, and detail drill-in).
  - Implement **`Product Detail` (`/products/:canonicalId`)** wired to `GET /api/v1/intelligence/products/{id}` and `/performance`:
    - Dynamic `← Back to [Origin]` breadcrumb preserving list URL state and graceful reload fallback.
    - `Product Scope` selector when multiple `confirmed_members` exist.
    - 4-grain KPI cards with explicit revenue semantics (GA4 Item Revenue vs Ads Attributed Conv. Value vs unimplemented WooCommerce orders) and `"View in [Channel] →"` links.
    - Lazy-loaded `GapHonestTrendChart` (`connectNulls={false}`, `"Show Data Table"` toggle), `WPML & URLs` tab (`wpml_translation` vs `wpml_display_fallback`), and `Caveats & Identity` tab.
    - Clickable status badges opening `ProvenanceDrawer` in place; contextual `Compare with Peers`, `Compare Periods`, and `Benchmark in Cohort` actions.
- **Acceptance Criteria:**
  - Navigation Scenarios **1, 2, 3, 4, 5, and 8** pass in automated browser tests against `seed-demo`.
  - Zero `null -> 0` coercions; `&amp;` titles decoded safely (`API-03` frontend safeguard); `Products` default landing works cleanly on both telemetry and catalog-only stores.
  - Reviewable browser output: live `Products` (`Selected Store`, `All Stores Catalog`, `Catalog-Only`) and `Product Detail` with `0` serious/critical Axe violations.

### Stage 8B.3 — Contextual Comparison (`Products`, `Periods`, `Cohort`)
- **Scope:**
  - Implement `Comparison Tray` + **`Compare & Cohort` (`/compare`)** wired to `POST /api/v1/intelligence/comparisons/{products,periods,cohort}` (`max 180d` Zod enforcement):
    - Clean empty start (`0` pre-selected products), explicit `2–5` same-store selection enforcement, zero silent fallback substitution, inline SKU selector/search, and store-switch selection reconciliation.
    - Contextual core KPI preset (~6–8 metrics) with organized opt-in metric groups (`Commercial`, `Organic`, `Behavioral`, `Paid`), row-owned units (no global `Metric (EUR)` header), and withheld series exclusion on comparison charts.
    - `Periods` mode: equal-length prior window, `Day 1..N` aligned overlay, `WindowCoverageReport` overlap banner, and `≠ Not comparable` handling for `woo_*` snapshots.
    - `Cohort` mode: resolves actual target product's category cohort, Type-7 quartile bullet panel + numerical table toggle, and `MIN_BENCHMARK_OBSERVED_SIZE = 3` (`? Insufficient`) preservation.
- **Acceptance Criteria:**
  - Navigation Scenarios **6, 7, and 8** pass in automated browser tests against `seed-demo`.
  - Switching stores reconciles selected IDs cleanly without firing cross-store API requests; `Cohort` never displays an unrelated fallback product's distribution.
  - Reviewable browser output: live `/compare` across empty state, valid `2–5` product matrix/charts, `Day 1..N` period overlay, and `Cohort` distribution with `0` serious/critical Axe violations.

### Stage 8B.4 — Channel Investigation (`GSC`, `GA4`, `Paid Ads`)
- **Scope:**
  - Implement **`Channels` (`/channels/gsc`, `/channels/ga4`, `/channels/ads`)** (capability-gated per configured source):
    - **Organic Search (GSC):** `/gsc/{properties,summary,products,pages,imports}`, 100% Attribution Composition Bar (matched vs unmatched potential product vs non-product), `pagination_complete` disclosure, and `Inspect Product →` / `Search in Products` drill-through.
    - **Behavioral (GA4):** `/analytics/{properties,summary,products,items,daily,imports}`, explicit property selector isolating preferred `zoca-ga4` vs legacy `zoca-es` warnings, GA4 product ranking (serving as the clean pivot for `API-09`), and unmatched/ambiguous `itemId` drill-through.
    - **Paid Ads (Google Ads):** `/ads/{accounts,summary,campaigns,products,imports}`, separating Campaign totals vs Shopping SKU totals + residual non-Shopping spend, wiring previously unexposed **`GET /api/v1/ads/products`** with `match_status`, `product_language`, `product_feed_label`, and `q` filters (respecting `API-10` without fake single-page client ranking), plus bidirectional drill-through to `Product Detail` and `Products`.
- **Acceptance Criteria:**
  - Navigation Scenario **9** passes in automated browser tests (`Channels` <-> `Product Detail` <-> `Products` preserving store, window, property, and return origin).
  - Zero cross-property GA4 mixing or Campaign-vs-Shopping impression blending.
  - Reviewable browser output: all 3 live Channel workbenches with working drill-through and `0` serious/critical Axe violations.

### Stage 8B.5 — Actionable Overview (`Store Pulse`) and `Data Stewardship`
- **Scope:**
  - Implement **`Overview / Store Pulse` (`/overview`)** (capability-gated; remains secondary destination until promotion criteria in `01-decisions-and-architecture.md` §2.5 are met):
    - Parallel TanStack Query fan-out to `/intelligence/context`, `/gsc/summary`, `/analytics/summary`, `/ads/summary`, `/intelligence/products`, `/analytics/products`, `/ads/products`, `/reconciliation/summary`, and `/ingestion/sources`.
    - Surfaces all six required factual signal classes (attention-worthy products, substantial organic visibility, paid spend concentration + residual spend, verified-zero / attribution exceptions, material coverage/identity caveats, and immediate context-preserving drill-through actions) with zero opaque opportunity scores and zero false WooCommerce order claims.
  - Implement read-only **`Data Stewardship` (`/stewardship`)**:
    - Source Registry (`/ingestion/sources`), Ingestion Runs (`/ingestion/runs`), Reconciliation Summary (`/reconciliation/summary`), and previously unwired paginated **`GET /api/v1/reconciliation/candidates/page`** (`status`, `source_pair`, `rule_name`, confidence bounds, `q`).
    - Accurate, non-executing CLI resolution command builder (`accept-candidate`, `reject-candidate`) using honest `navigator.clipboard.writeText` feedback + selectable `<Code>` fallback.
  - Ensure consistent 4-way freshness disclosure (cache freshness, last API fetch, last ingestion, window coverage) across `ProvenanceDrawer`, `Store Pulse`, and `Data Stewardship`.
- **Acceptance Criteria:**
  - Every `Store Pulse` signal drills cleanly into its target workspace and returns via `← Back to Store Pulse`.
  - `Data Stewardship` paginates large candidate sets cleanly via server `limit`/`offset`, exposes zero HTTP mutation actions (`ADR 0003`), and never falsely reports `"Copied"` when clipboard fails.
  - Product owner reviews live `Store Pulse` against the 5 promotion criteria to decide whether to promote `/overview` to default landing later.

### Stage 8B.6 — End-to-End Verification & Production Cutover Gate
- **Scope:**
  - Retire superseded legacy monoliths and custom global CSS in `frontend/src/` once all routes are verified on Mantine v8.
  - Execute full automated regression suite against deterministic `seed-demo` PostgreSQL test database:
    - Functional analytical journeys **J1–J13** and Navigation Scenarios **1–9**.
    - Responsive sweeps (`1920px`, `1440px`, `1280px`, `768px`, `390px`) confirming `0 px` horizontal document overflow and clean mobile usability.
    - Automated `@axe-core/playwright` WCAG 2.2 AA audit confirming **`0` serious/critical violations** across all routes in light and dark modes.
    - Bundle & performance verification (confirming Recharts lazy-chunk separation, `AbortSignal` cancellation, and query-specific caching).
    - Full CI parity checks (`./scripts/task.sh check-frontend`, backend `test_documentation_integrity.py`, `openapi-check`).
- **Acceptance Criteria:**
  - Every check above runs after the final edit and passes with zero regressions.
  - `frontend/AGENTS.md` and project docs updated to reflect the production Mantine v8 frontend accurately.

---

## Separate Later Milestone (Post-Phase 8B) — Embedded AI Analyst UI
- Deferred until Phase 7.1B.2 live model evaluation (`ADR 0010`) approves an operational inference provider.
- Will wire `POST /api/v1/intelligence/analyst/query` into a collapsible right-hand `AiAnalystDock` reading active `store`, `from..to`, and optional `canonical_product_id` context, surfacing `executed_tools`, deep-linkable `supporting_metrics`, `limitations`, elapsed timing, cancellation, and explicit `403`/`503` fail-closed banners.
