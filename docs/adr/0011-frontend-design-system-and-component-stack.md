# ADR 0011: Frontend Design System, Component Stack, and Visualization Foundation

- **Status:** Accepted (Phase 8B.0 Product Owner Approval; supersedes historical `shadcn/ui` stack proposals in earlier Phase 8A and pre-Phase 8A research)
- **Date:** 2026-11-27

## Context

The Product Intelligence Platform (PIP) frontend (`frontend/package.json`) is a strict TypeScript React 19 + Vite single-page application consuming the read-only `/api/v1/*` analytical API (`docs/api/openapi.v1.json`) through generated OpenAPI TypeScript contracts (`frontend/src/api/generated/schema.ts`).

The Phase 8A current-state audit (`docs/ux-redesign/02-current-state-audit/findings-register.md`) and comparative React ecosystem research established four structural problems in the existing frontend (`frontend/src/App.tsx` and custom stylesheets):

1. **Manual UI primitive maintenance and CSS regressions:** Tables, tabs, badges, responsive drawers, error banners, and form controls are hand-styled in global CSS, producing cascade overrides on narrow viewports, contrast defects, and inconsistent focus/ARIA semantics.
2. **State and routing fragmentation:** Application views, filters, active stores, reporting windows, and comparison selections live in ephemeral React state without URL routing, shareable deep links, or a server-state query cache.
3. **Analytical integrity presentation risks:** PIP operates across four strictly isolated analytical grains (WooCommerce point-in-time catalog snapshots, GSC URL/day, GA4 item/day, and Google Ads Shopping vs. campaign totals) and seven `AiMetricStatus` states (`observed`, `observed_zero`, `not_observed`, `ambiguous_identity`, `withheld`, `incompatible`, `insufficient_evidence`). Ad-hoc chart and table wrappers previously risked zero-filling omitted dates or obscuring withheld/ambiguous series.
4. **Need for a durable, cohesive B2B analytical foundation:** PIP requires mature, MIT-licensed React 19-compatible components that eliminate hand-built UI primitives while preserving a calm, restrained, high-density analytical workspace rather than a generic admin template.

## Decision

PIP formally adopts **Mantine v8 (`@mantine/core` v8 + `AppShell`)** paired with **TanStack Table (`@tanstack/react-table`)** as its primary frontend component and data-grid foundation, supported by the following cohesive React 19 stack:

1. **Primary UI Component System & Shell:** `@mantine/core` v8 (`v8.3.x`, MIT), `@mantine/hooks`, and `@mantine/dates` (for validated reporting-window controls). Mantine `AppShell` provides the responsive application layout (header, collapsible navigation rail, main workspace, contextual footer tray, and slide-over provenance `Drawer`).
2. **Complex Data Tables:** `@tanstack/react-table` v8 (MIT) rendered inside Mantine `Table` markup and accessible keyboard-focusable horizontal scroll containers. We intentionally use `@tanstack/react-table` directly rather than third-party wrappers (`mantine-react-table` upstream is stalled).
3. **Initial Charting Foundation:** `recharts` v3 (MIT), strictly lazy-loaded (`React.lazy`) so charting code stays off the initial application bundle, enforcing `connectNulls={false}` (gap-honest time series) and paired with accessible numerical table toggles. Compact distribution visualizations (such as Cohort IQR/median bullet displays) may use small semantic HTML/SVG components owned by PIP rather than importing a second heavy charting framework.
4. **Routing & Validated URL State:** `react-router` v7 (library mode, MIT, compatible with React `^19.0.0`) combined with `zod` (MIT) schemas for parsing, validating, and recovering shareable URL parameters (store, mode, filters, sort, pagination, reporting window, comparison IDs, and channel context).
5. **Server State & API Contracts:** `@tanstack/react-query` v5 (MIT) with query-specific staleness/refresh policies and request cancellation (`AbortSignal`), consuming the existing generated OpenAPI TypeScript schema (`frontend/src/api/generated/schema.ts`) as the single authoritative wire contract.
6. **Icons:** `lucide-react` (ISC/MIT) for clean, consistent analytical iconography.

## Alternatives Evaluated

| Candidate | Summary Evaluation | Outcome |
| :--- | :--- | :--- |
| **Mantine v8 + TanStack Table** | 100% MIT; comprehensive `100+` React 19-compatible primitives (`AppShell`, `Drawer`, `Select`, `SegmentedControl`, `Tabs`, `@mantine/dates`), calm B2B analytical aesthetic confirmed in live side-by-side prototype review, strong agent/developer ergonomics (`llms.txt`, Styles API). Requires explicit WCAG AA contrast token overrides. | **Accepted** |
| **shadcn/ui (Radix + Tailwind CSS v4) + TanStack Table** | 100% MIT; smallest CSS footprint (`~4.4 kB` gzip) and full source ownership, previously recommended in earlier Phase 8A research and `docs/ux-redesign/03-external-research/frontend-technology-landscape.md`. Rejected after live visual review in favor of Mantine's cohesive built-in `AppShell`, date/form primitives, and lower boilerplate for analytical screens. | **Superseded** (historical research preserved for traceability) |
| **MUI + MUI X** | Mature ecosystem and React 19 support, but advanced Data Grid features (pinning, multi-sort) and Date Range Pickers sit behind commercial Open-Core Pro/Premium licensing and impose a strong Material Design aesthetic. | **Rejected** |
| **Ant Design + ProComponents** | Rich dense back-office tables, but carries a rigid, unmistakable Ant Design visual imprint, heavier override cost for PIP's restrained editorial tone, and coupled ProComponents upgrade paths. | **Rejected** |
| **AG Grid / ECharts / Tremor** | AG Grid Enterprise features require commercial licensing (unnecessary for PIP's 15–50 row server-paginated tables); ECharts Canvas rendering is heavier and requires extra accessibility work for PIP's 4 chart shapes; legacy `@tremor/react` npm package is pinned to React 18. | **Rejected / Deferred** |

## Reasons for Selecting Mantine v8

- **Complete MIT primitive coverage without lock-in:** Mantine v8 supplies `AppShell`, `NavLink`, `Drawer`, `Modal`, `Select`, `Combobox`, `SegmentedControl`, `Tabs`, `Tooltip`, `Alert`, `Badge`, and `@mantine/dates` under a permissive MIT license, eliminating custom reimplementation of standard UI primitives.
- **Validated visual clarity:** In side-by-side prototype review (`1440px`, `1920px`, `390px`, light and dark modes), Mantine's restrained spacing, crisp hairline borders, and predictable form controls delivered the clearest analytical hierarchy for PIP's multi-channel workflows.
- **Clean separation from analytical complexity:** Pairing Mantine's UI chrome with headless `@tanstack/react-table` and `@tanstack/react-query` keeps sorting, column visibility, URL synchronization, and server pagination decoupled from styling.

## Component Ownership Rules

1. **Reuse Mantine v8 first:** Standard layout, navigation, buttons, inputs, selects, tabs, drawers, modals, alerts, badges, tooltips, checkboxes, and loading skeletons MUST use Mantine v8 components. Never hand-build raw `<div role="dialog">`, custom popovers, or ad-hoc CSS grids/tabs.
2. **Thin domain-specific analytical wrappers only:** PIP owns a small, strictly typed analytical presentation layer built on top of Mantine, TanStack Table, and Recharts:
   - `MetricValueCell` — enforces the 7 `AiMetricStatus` states (`0` rendered cleanly without `(0 obs)` clutter, `—` for `not_observed`, clickable `Ambiguous SKU` / `Withheld` triggers, `tabular-nums`, and accessible tooltips/ARIA labels).
   - `SemanticPill` — high-contrast status chips consistent across light and dark schemes.
   - `ProvenanceDrawer` — contextual slide-over explaining metric status, `WindowCoverageReport`, source timezones, and grain limitations without leaving the active table or detail screen.
   - `AnalyticalDataTable` — TanStack Table adapter with keyboard-focusable horizontal scroll container (`tabIndex={0}`, `role="region"`), explicit `aria-sort`, column presets, and safe desktop density.
   - `GapHonestTrendChart` & `CohortBulletPanel` — lazy-loaded Recharts wrapper (`connectNulls={false}`, withheld series exclusion, `"Show Data Table"` toggle) and Type-7 quartile distribution display (`n < 3` insufficient-evidence guard).
3. **No secondary UI libraries:** Do not introduce Tailwind utility layers, MUI, Ant Design, Chakra, or duplicate icon packs alongside Mantine v8.

## Theme, Token, and Accessibility Strategy

Out-of-the-box Mantine v8 default tokens (`indigo[6]` `#4c6ef5`, `--mantine-color-dimmed` `#868e96`, light `yellow` `Alert`, and `<a data-disabled>` `NavLink` opacity) produced WCAG 2.2 AA `color-contrast` failures during Phase 8A automated Axe audits. Production implementation MUST ship with a hardened Mantine `createTheme` + `cssVariablesResolver` configuration from Stage 8B.1 onward:

- **Primary & interactive contrast:** Set `primaryShade: { light: 8, dark: 5 }` and explicit CSS variables (`--mantine-color-indigo-filled: #364fc7`, `--mantine-color-indigo-light-color: #2b42b5` in light mode; `#3b5bdb` / `#dbe4ff` in dark mode) guaranteeing `>= 4.5:1` contrast for filled badges, buttons, subtle links, and active `NavLink` items.
- **Secondary/dimmed copy:** Override `--mantine-color-dimmed` globally to `#475569` (light) and `#cbd5e1` (dark).
- **Warning surfaces:** Style amber/warning `Alert` and `SemanticPill` surfaces explicitly (`#78350f` on `#fef3c7` in light mode; `#fde68a` on `#451a03` in dark mode) instead of Mantine's default light-yellow foreground.
- **Semantic interactive elements:** Render `NavLink` with `component="button" type="button"` (native disabled semantics where capability-gated) and use responsive `height: { base: "auto", sm: ... }` on `AppShell.Header` and `AppShell.Footer` to prevent mobile clipping.
- **Typography:** System/Inter sans-serif UI typography, monospace (`JetBrains Mono` / system monospace) for SKUs, URLs, and request IDs, and `font-variant-numeric: tabular-nums` across all numeric KPIs and table columns.
- **Automated gate:** Zero serious or critical `@axe-core/playwright` WCAG 2.2 AA violations across all completed views in light, dark, desktop (`1440px`), and mobile (`390px`) viewports.

## Consequences and Trade-Offs

- **Positive:** Rapid, consistent delivery across Phase 8B.1–8B.6; zero commercial licensing traps; accessible focus/portal behavior out of the box; clear separation between UI kit (`@mantine/core`), table logic (`@tanstack/react-table`), server cache (`@tanstack/react-query`), and URL state (`react-router` + `zod`).
- **Trade-offs accepted:**
  - Base CSS bundle (`~30 kB` gzip for full `@mantine/core/styles.css`) is larger than utility-purged CSS (`~4.4 kB`), which is acceptable for an internal B2B analytical console over broadband/localhost and mitigated by lazy-loading chart chunks.
  - Mantine v8 (`v8.3.x`) is pinned rather than Mantine v9 until the project intentionally upgrades its React peer floor to `>= 19.2.0`.
  - Default Mantine contrast tokens must never be relied upon unverified; all semantic tokens live in one centralized theme module verified by automated Axe runs.

## Conditions Justifying Revisiting This Decision

This ADR should remain stable throughout Phase 8B and only be reopened if one of the following demonstrable blockers occurs:

1. **React/TypeScript incompatibility:** Mantine v8 ceases security/compatibility maintenance for React 19 before PIP is ready to migrate to Mantine v9+.
2. **Charting bottleneck:** Lazy-loaded Recharts v3 exhibits unacceptable rendering latency, layout defects, or accessibility blockers on real multi-series PIP datasets (in which case only the charting layer—not Mantine or TanStack Table—would migrate to `@visx/*` or ECharts).
3. **Unresolvable accessibility or bundle blocker:** A core Mantine component fails WCAG 2.2 AA compliance without a clean Styles API or wrapper fix, or client bundle constraints become a measured user blocker.

## References

- Authoritative Phase 8B Frontend Specification: `docs/ux-redesign/08-phase-8b-specification/README.md`
- Historical (partially superseded) UX research & library comparisons: `docs/ux-redesign/README.md`, `docs/ux-redesign/03-external-research/frontend-technology-landscape.md`
- Analytical invariants & comparison contract: [ADR 0005](0005-analytical-quality-and-comparison-contract.md)
- API contracts & auth topology: [ADR 0009](0009-api-contracts-auth-topology-and-operations.md)
- Provider-neutral AI inference (deferred UI integration): [ADR 0010](0010-provider-neutral-ai-inference.md)
