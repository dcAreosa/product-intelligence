# Frontend Agent Instructions (`frontend/`)

Production React 19 + TypeScript (strict) + Vite SPA rules under `frontend/`.
Authoritative architecture and UX specifications:

- [ADR 0011: Frontend Design System & Component Stack](../docs/adr/0011-frontend-design-system-and-component-stack.md) (**Accepted**)
- [Phase 8B Frontend Specification](../docs/ux-redesign/08-phase-8b-specification/README.md)

## 1. Component Stack & Architecture

- **Primary UI system:** **Mantine v8** (`@mantine/core`, `@mantine/hooks`) with `AppShell` (`frontend/src/components/layout/PipAppShell.tsx`) for layout, navigation, buttons, inputs, selects, tabs, drawers, alerts, badges, and tooltips. Do not add competing UI libraries (Tailwind CSS, shadcn/ui, MUI, Ant Design) or duplicate icon packs; use `lucide-react`.
- **Centralized theme tokens:** Keep color-scheme, WCAG 2.2 AA contrast, typography, and semantic tone overrides in `frontend/src/theme/pipTheme.ts` (`pipTheme` + `pipCssVariablesResolver`).
- **Workspace structure (`frontend/src/`):**
  - `pages/`: `ProductsPage` (`/products`, default landing), `ProductDetailPage` (`/products/:canonicalId`), `ComparePage` (`/compare`), `ChannelsPage` (`/channels/:channel`), `StorePulsePage` (`/overview`), `StewardshipPage` (`/stewardship`).
  - `components/`: `analytical/` (`MetricValue`, `SemanticPill`, `CoverageIndicator`, `ProvenanceDrawer`, `AnalyticalState`), `layout/` (`PipAppShell`, `ReportingWindowControl`, `ErrorBoundary`), `products/`, `compare/`, `channels/`, `stewardship/`.
  - `domain/`: Pure analytical formatting (`analyticalFormat.ts`), capability derivation (`capabilities.ts`), comparison/trend helpers (`comparisonPresentation.ts`, `trendSeries.ts`), Store Pulse signal derivation (`storePulseSignals.ts`), and non-executing CLI builders (`stewardshipCli.ts`).
  - `routing/`: `appRoutes.tsx`, Zod-validated URL state (`urlState.ts`), and history-safe hook (`useAnalyticalUrlState.ts`).
  - `query/`: Centralized query keys (`queryKeys.ts`), query-specific staleness policies (`queryPolicies.ts`), error translation (`errorTranslation.ts`), and TanStack Query v5 hooks (`useFoundationQueries.ts`, `useProductQueries.ts`, `useComparisonQueries.ts`, `useChannelQueries.ts`, `useStewardshipQueries.ts`).
  - `api/`: Relative `/api/v1/...` HTTP wrappers (`client.ts`, `generated/schema.ts`, `health.ts`, `products.ts`, `intelligence.ts`, `intelligenceFormat.ts`, `gsc.ts`, `analytics.ts`, `ads.ts`, `observability.ts`).
- **Lazy charting:** Keep Recharts visualizers (`ProductTrendCharts`, `CompareVisualCharts`, `ChannelTrendChart`) behind `React.lazy` dynamic imports with `"Show Data Table"` toggles and `connectNulls={false}`.

## 2. Routing, URL State & Server State

- **Single source of truth for URL state:** Store shareable context (`store`, `scope`, `from`, `to`, `gsc`, `ga4`, `ads`, `q`, filters, sort, pagination, comparison `mode`/`ids`/`target`/`cohort`, channel `view`/`match`/`csort`/`lang`/`feed`, stewardship `cstatus`/`pair`/`rule`/`minConf`/`maxConf`) in React Router URL search params validated via Zod. Recover gracefully from invalid params without infinite replace loops.
- **Default landing:** `/` routes to `/products`. `/overview` (Store Pulse) remains a primary destination and is only promoted to default landing after Product Owner sign-off and production-scale latency validation.
- **Query-specific caching:** Never use one universal cache lifetime; keep `contextMetadata` (15m), `historicalWindow` (10m), `recentWindow` (3m), `stewardshipOps` (1m), and `health` (30s) in `queryPolicies.ts`, propagating `AbortSignal`.
- **Four-way freshness honesty:** Always distinguish browser cache state, last API fetch, last source ingestion, and reporting-window coverage. `"Refresh from API"` re-queries stored PostgreSQL records and never triggers external syncs.
- **Dynamic capabilities:** Derive channel availability solely from `GET /api/v1/intelligence/context` via `capabilities.ts`. Never hardcode store codes as permanently catalog-only.

## 3. Analytical Semantics, Read-Only Boundaries & Accessibility

- **Seven metric states:** Preserve `observed`, `observed_zero` (clean numeric `0` with accessible `"Verified zero"` context), `not_observed` (`—`, never `0`), `ambiguous_identity`, `withheld`, `incompatible`, and `insufficient_evidence`.
- **Grain & revenue honesty:** Never mix stores, currencies, GA4 properties, or Ads accounts. Explicitly distinguish GA4 item revenue (event telemetry) and Google Ads attributed conversion value (platform attribution) from authoritative WooCommerce orders (not yet ingested). GSC remains page/day URL grain only (search query strings are not ingested).
- **Strictly read-only HTTP:** Data Stewardship (`/stewardship`) never mutates state over HTTP (`ADR 0003`); operator CLI helpers only generate copyable commands matching `backend/src/product_intelligence/cli.py` and report `"Copied"` only when `navigator.clipboard.writeText` resolves.
- **Deferred capabilities:** Embedded AI Analyst UI (`POST /api/v1/intelligence/analyst/query`), authoritative WooCommerce order/refund analytics, and optional backend optimizations (`API-01`, `API-02`, `API-09`) remain deferred until separately prioritized and validated.
- **WCAG 2.2 AA & responsive gates:** Maintain keyboard accessibility (including focusable scrollable table regions), visible focus, `tabular-nums`, `0 px` horizontal document overflow, and `0` Axe violations across desktop (`1920px`/`1440px`), tablet (`768px`), and mobile (`390px`) in light and dark modes.

## 4. Development & Verification Commands

- Use `pnpm` exclusively (`frontend/pnpm-lock.yaml`). Strict TypeScript (`strict: true`, `noUncheckedIndexedAccess: true`, no `any`).
- Run after edits:
  ```bash
  cd frontend
  pnpm lint && pnpm format:check && pnpm typecheck && pnpm check:api-types && pnpm test && pnpm build
  ```
- Playwright + Axe browser regression suite (`frontend/e2e/run-regression.mjs`):
  ```bash
  cd frontend && pnpm test:e2e
  ```
  Targets local synthetic demo backend (`127.0.0.1:8001`) and frontend (`127.0.0.1:5175`); generated artifacts write to the gitignored `e2e-artifacts/` folder under `frontend/`.
- Leave historical `docs/ux-redesign/00..07` and unrelated `.agents/skills/` untouched.
