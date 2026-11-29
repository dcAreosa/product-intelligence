# Approved Mantine v8 Design Reference (Candidate B)

- **Authoritative Specification:** [`../README.md`](../README.md)
- **Accepted Stack ADR:** [`docs/adr/0011-frontend-design-system-and-component-stack.md`](../../../adr/0011-frontend-design-system-and-component-stack.md)
- **Purpose:** Durable, project-owned visual and token reference preserved from the approved Phase 8A / 8B.0 Candidate B Mantine v8 prototype (`0` serious/critical Axe violations across all 12 audited views).

> **Synthetic-Only Visual Reference:** Every screenshot in `screenshots/` depicts synthetic demonstration fixtures (`demo_store_eu`, `demo_store_us`, `demo_catalog_only`) and serves solely as a visual/layout reference. Do not copy prototype fixture arrays into production code.

---

## 1. Preserved Visual Reference Captures (`screenshots/`)

| Capture | Viewport / Scheme | Reference Scope |
| :--- | :--- | :--- |
| [`mantine-v3-products-default-1440.png`](screenshots/mantine-v3-products-default-1440.png) | `1440×900` Light | Default `Products` landing, header context, compact coverage strip, rail order, clean `0` formatting (`Demo Managed Switch 24P`), non-clipping stock & status pills |
| [`mantine-v3-all-stores-1440.png`](screenshots/mantine-v3-all-stores-1440.png) | `1440×900` Light | `All Stores Catalog` mode showing cross-store catalog attributes (`EUR` + `USD`) without telemetry columns or cross-currency totals |
| [`mantine-v3-detail-1440.png`](screenshots/mantine-v3-detail-1440.png) | `1440×900` Light | `Product Detail` header, dynamic back breadcrumb, 4-grain KPI strip, channel jump links, and tabbed evidence |
| [`mantine-v3-compare-selected-1440.png`](screenshots/mantine-v3-compare-selected-1440.png) | `1440×900` Light | `Compare & Cohort` with row-owned metric units (`Metric` header, no global `(EUR)` suffix) and explicit `Ambiguous SKU` handling |
| [`mantine-v3-channels-ads-1440.png`](screenshots/mantine-v3-channels-ads-1440.png) | `1440×900` Light | `Channels > Paid Ads` exception table with bidirectional product drill-through |
| [`mantine-v3-pulse-1440.png`](screenshots/mantine-v3-pulse-1440.png) | `1440×900` Light | `Overview / Store Pulse` actionable signal launchpad (Stage 8B.5 destination) |
| [`mantine-v3-stewardship-1440.png`](screenshots/mantine-v3-stewardship-1440.png) | `1440×900` Light | Read-only `Data Stewardship` candidate triage with honest CLI copy helper |
| [`mantine-v3-catalog-only-1440.png`](screenshots/mantine-v3-catalog-only-1440.png) | `1440×900` Light | Capability-driven `Commercial Catalog Mode` with readable disabled telemetry nav entries |
| [`mantine-v3-products-dark-1440.png`](screenshots/mantine-v3-products-dark-1440.png) | `1440×900` Dark | Dark-mode semantic palette and verified contrast tokens |
| [`mantine-v3-products-390.png`](screenshots/mantine-v3-products-390.png) | `390×844` Mobile | Responsive `AppShell` header (`height: { base: "auto", sm: 62 }`), mobile burger navigation, and zero horizontal document overflow |

---

## 2. Preserved Theme & Token Decisions

These WCAG 2.2 AA-hardened Mantine v8 tokens are codified in production under `frontend/src/theme/pipTheme.ts`:

- **Primary accent:** `indigo` with `primaryShade: { light: 8, dark: 5 }`.
- **Light mode CSS variables:** `--mantine-color-dimmed: #475569`, `--mantine-color-indigo-filled: #364fc7`, `--mantine-color-indigo-filled-hover: #2b42b5`, `--mantine-color-indigo-light: #e8edff`, `--mantine-color-indigo-light-color: #2b42b5`, `--mantine-color-indigo-text: #364fc7`.
- **Dark mode CSS variables:** `--mantine-color-dimmed: #cbd5e1`, `--mantine-color-indigo-filled: #3b5bdb`, `--mantine-color-indigo-filled-hover: #4263eb`, `--mantine-color-indigo-light: rgba(76, 110, 245, 0.22)`, `--mantine-color-indigo-light-color: #dbe4ff`, `--mantine-color-indigo-text: #bac8ff`.
- **High-contrast warning surfaces:** Light `#78350f` text on `#fef3c7` (`#f59e0b` border); Dark `#fde68a` text on `#451a03` (`#b45309` border).
- **Typography:** Inter / system sans UI stack, JetBrains Mono / system monospace for SKUs, identifiers, and request IDs, and `font-variant-numeric: tabular-nums` for numeric values.

---

## 3. Preserved Layout & Component Patterns

- **AppShell structure:** Responsive `header={{ height: { base: "auto", sm: 62 } }}`, collapsible desktop/mobile `navbar={{ width: 240, breakpoint: "md" }}`, max-width `1560px` centered main workspace container, and right-hand slide-over `ProvenanceDrawer`.
- **Semantic navigation:** `NavLink` items rendered with native interactive elements (or React Router `Link` / `<button type="button">`) and readable muted surface styling (never `opacity: 0.4` low-contrast dimming) for capability-unavailable destinations.
- **Analytical primitives:** `MetricValue` (7 `AiMetricStatus` states with clean `0` and explicit `—` for `not_observed`), `SemanticPill` (`overflow: visible`, `white-space: nowrap`), `CoverageIndicator`, `ProvenanceDrawer`, and `AnalyticalState`.
