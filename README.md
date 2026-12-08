# Product Intelligence Platform (PIP)

**Multi-source product intelligence platform for ecommerce** — unifying WooCommerce catalogs, WPML localized URLs, Google Search Console (GSC), Google Analytics 4 (GA4), and Google Ads Shopping analytics on PostgreSQL with deterministic cross-source identity reconciliation and an evidence-first React/TypeScript analytical workspace.

- **Project Website:** https://dcareosa.github.io/product-intelligence/
- **Living Presentation (`es-ES`):** https://dcareosa.github.io/product-intelligence/slides/
- **Current Public Distribution:** [`v0.2.0`](https://github.com/dcAreosa/product-intelligence/releases/tag/v0.2.0) (initial public release [`v0.1.0-mvp`](https://github.com/dcAreosa/product-intelligence/tree/v0.1.0-mvp) preserved)

> **Synthetic Demo Notice:** All screenshots, seeded metrics, SKUs, and store records in this repository are **100% synthetic demonstration data** generated offline (`demo_store_eu` / `demo_store_us`). No real commercial data, credentials, or external accounts are required.

> **Distribution Scope:** This repository currently distributes the curated open-source **`v0.2.0`** snapshot (`6` workspaces, `32` OpenAPI v1 endpoints, `21` PostgreSQL tables, `14` migrations). Subsequent capabilities validated in active development are clearly separated under [Development Maturity](#development-maturity).

---

## Product Purpose & Analytical Contracts

Ecommerce teams normally investigate products across disconnected tools—storefront catalogs (WooCommerce + WPML), Search Console, GA4, and Google Ads—each with different grains, currencies, timezones, and identifier conventions. Naive dashboards silently coerce missing data to zero, mix incompatible properties or currencies, double-count colliding SKUs, or invent cross-grain conversion rates.

PIP enforces domain-level contracts across every workspace and API response:
- **Deterministic identity & explicit ambiguity:** Storefront listings (`source_products`) stay separate from canonical cross-store products (`canonical_products`). Colliding SKUs (e.g., `SSD`) withhold attribution explicitly rather than guessing (`ADR 0002`, `ADR 0003`, `ADR 0008`).
- **Strict grain & currency isolation:** Point-in-time catalog snapshots, page/day GSC URLs, item/day GA4 events, and Ads Shopping SKU vs. residual campaign spend are never blended across stores, properties, or currencies (`ADR 0004`, `ADR 0005`).
- **Seven explicit metric states:** Every analytical metric resolves to one of seven `AiMetricStatus` states—`observed`, `observed_zero`, `not_observed`, `ambiguous_identity`, `withheld`, `incompatible`, or `insufficient_evidence`—kept independent of reporting-window coverage (`complete`, `partial`, `outside_coverage`).

---

## Representative Screenshots (`v0.2.0` Synthetic Demo)

| Products Explorer (`/products`) | Product Detail (`/products/1`) |
| :---: | :---: |
| ![Products Explorer showing multi-channel synthetic metrics and explicit SKU ambiguity](docs/screenshots/01-products-explorer.png) | ![Product Detail showing isolated 4-grain KPIs and gap-honest daily trend chart](docs/screenshots/02-product-detail.png) |

| Product Comparison (`/compare`) | Channel Investigation — Paid Ads (`/channels/ads`) |
| :---: | :---: |
| ![Side-by-side product comparison with explicit partial coverage and comparability badges](docs/screenshots/03-product-comparison.png) | ![Google Ads channel workspace separating Campaign, Shopping SKU, and Residual spend](docs/screenshots/04-channel-investigation.png) |

---

## Main Capabilities Included in `v0.2.0`

- **Products Explorer & Product Detail (`/products`, `/products/:id`):** Unified single-store multi-channel catalog table with product thumbnails, `All Stores Catalog` snapshot view (zero cross-currency rollups), dynamic `Commercial Catalog Mode`, 4-grain KPI cards, expandable product imagery, gap-honest daily trend charts (`connectNulls={false}`) with accessible data tables, and WPML URL attribution.
- **Compare & Cohort Benchmarking (`/compare`):** Same-store product comparison (`2–5` products), equal-length period comparison (`Day 1..N`), and category-disambiguated quartile cohort benchmarking.
- **Channel Investigation & Store Pulse (`/channels/{gsc,ga4,ads}`, `/overview`):** Property-isolated GSC, GA4, and Google Ads workspaces (explicitly separating Shopping SKU spend from residual campaign spend) plus factual, criteria-transparent commercial signals with drill-through actions.
- **Read-Only Data Stewardship & Provenance (`/stewardship`):** Source registry, ingestion and channel import run history, paginated cross-store reconciliation candidates with side-by-side imagery and copyable CLI commands, plus a global Provenance Drawer on every screen.
- **CLI Ingestion, Reconciliation & AI/MCP Foundations:** `24` CLI subcommands for WooCommerce, WPML, GSC, GA4, and Ads ingestion, image backfill, audited reconciliation (`accept-candidate`, `reject-candidate`, `split-product`), offline synthetic demo seeding (`seed-demo`), read-only AI Analyst backend (`POST /api/v1/intelligence/analyst/query`, 7 typed tools, 19-case offline evaluator), and a local read-only `stdio` MCP server (`serve-mcp`).

---

## Installation & Synthetic Demo Quick Start

No real store credentials or Google accounts are needed.

### Option A — Full-Container Quick Start (Docker Only)

**Prerequisites:** Git, Docker, and Docker Compose v2+.

```bash
git clone https://github.com/dcAreosa/product-intelligence.git
cd product-intelligence
cp .env.example .env
./scripts/task.sh up-full
docker compose --profile full exec backend python -m product_intelligence.cli seed-demo
```

Open **http://127.0.0.1:5173** in your browser.
- **Demo window tip (`v0.2.0`):** `seed-demo` populates `demo_store_eu` (`EUR`) and `demo_store_us` (`USD`) across `2026-10-19`–`2026-11-22` (covering store/currency isolation, colliding SKU `SSD`, legacy GA4 withholding, verified zero vs. unobserved SKUs, Shopping vs. residual Ads spend, and a cross-store reconciliation candidate). Select a reporting window such as `2026-10-26` to `2026-11-22` to inspect populated multi-channel observations.
- **Stop containers (keeping DB volume):** `./scripts/task.sh down`

### Option B — Hybrid Local Development Mode (Hot Reload)

**Prerequisites:** Docker & Compose v2+, Python 3.13 + `uv`, Node.js 22+ + `pnpm` 10+.

```bash
cp .env.example .env
(cd backend && uv sync) && (cd frontend && pnpm install)
./scripts/task.sh up && ./scripts/task.sh migrate && ./scripts/task.sh seed-demo
./scripts/task.sh dev
```

Local URLs: Frontend `http://127.0.0.1:5173` · Backend readiness `http://127.0.0.1:8000/api/v1/health/ready` · OpenAPI docs (non-production only) `http://127.0.0.1:8000/api/docs`.

> **Local Auth Note:** `.env.example` defaults to `APP_ENV=development` and `AUTH_MODE=local_dev` bound to `127.0.0.1` for local demonstration only. Production requires fail-closed authentication (`AUTH_MODE=token` in `v0.2.0`) and hardened credentials.

---

## Architecture & Technology Stack (`v0.2.0`)

PIP is a modular monolith (`api -> application -> domain <- infrastructure`) separating its read-only HTTP serving plane from its audited CLI write plane:

```text
Browser SPA (Nginx :5173 -> /api/* reverse proxy, strict CSP)
        │
        ▼
FastAPI /api/v1 (PrincipalContext + READ ONLY PostgreSQL transactions + statement_timeout)
        │
        ▼
PostgreSQL 17 ◄── Audited CLI Control Plane (Alembic, source syncs, reconciliation, seed-demo)
```

| Layer | Technologies (`v0.2.0`) |
| :--- | :--- |
| **Frontend** | React 19, TypeScript (strict), Vite 8, Mantine v8, React Router v7, TanStack Query v5, TanStack Table v8, Recharts, Zod |
| **Backend** | Python 3.13, FastAPI, Pydantic v2, SQLAlchemy 2.x (async), Alembic (`14` migrations), psycopg 3 |
| **Data & Serving** | PostgreSQL 17 (`21` application tables in `v0.2.0`), Docker Compose, unprivileged Nginx with templated CSP |
| **AI & Local Tooling** | Provider-neutral `LlmClient` (`llama.cpp` loopback / opt-in OpenAI Responses), official MCP Python SDK (`serve-mcp`) |
| **Quality & CI** | Ruff, Pyright (strict), pytest, ESLint, Prettier, Vitest, Playwright + `@axe-core/playwright`, GitHub Actions (`./scripts/task.sh lint typecheck openapi-check test build`) |

---

## Development Maturity

PIP is an active, operationally validated product intelligence platform. To keep documentation accurate for anyone cloning this repository, maturity is divided into three explicit tiers:

### 1. Publicly Distributed in This Repository (`v0.2.0`)
- Full runnable synthetic demo stack, 6 analytical workspaces, 32 OpenAPI v1 routes, 21 PostgreSQL tables (14 migrations), CLI ingestion/reconciliation, product imagery, read-only AI Analyst backend, local `stdio` MCP server, and green CI.

### 2. Implemented & Locally Validated Beyond `v0.2.0` *(not yet exported to a new public release)*
- **Commercial Explorer & Catalog Metadata:** 19-field server-side sorting, composable metric filters, 6 commercial workflow presets, WooCommerce category hierarchy, verified price tax basis, and payload minimization.
- **Coverage-Aware Default Reporting Windows:** Common processed ingestion coverage metadata on `/api/v1/intelligence/context`, coverage-aligned 28-day defaults and presets (7/14/28/90d), compact partial/stale-source notices, and observed-fact vs. processed-coverage provenance separation.
- **Automated Single-Worker Sync & Data Sources Workspace:** Dedicated scheduled `sync-worker` with gap recovery and runtime heartbeats, `/data-sources` monitoring UI, and policy-bounded operator sync enqueue.
- **Portable Revision-Pinned Operations & OIDC BFF:** Self-contained release packaging separated from the development checkout with restore-verified backups, plus OIDC Authorization Code + PKCE server-side PostgreSQL sessions (`Analyst`/`Operator` default-deny scopes) locally verified with RS256 and HTTPS.

### 3. Planned / Pending External Milestones
- **Shared Cloud Deployment & Real Microsoft Entra ID:** Single-VM cloud deployment, production HTTPS termination, off-host automated backups, live Microsoft Entra ID security acceptance, and controlled internal team adoption are **not yet completed**.
- **Future Product Extensions:** Empirical AI model benchmark and embedded conversational UI, authoritative WooCommerce orders and refunds ingestion, additional storefronts, and DAM integration.

---

## Detailed Documentation & Project Links

- **Project Website:** https://dcareosa.github.io/product-intelligence/
- **Living Spanish Presentation (`es-ES`):** https://dcareosa.github.io/product-intelligence/slides/
- **Original Release Video (`v0.1.0-mvp`):** https://dcareosa.github.io/product-intelligence/video/
- **Architecture & Data Contracts:** [System Architecture](docs/architecture.md) · [Module Map](docs/architecture/module-map.md) · [Analytical Data Contracts](docs/architecture/data-contracts.md) · [OpenAPI v1](docs/api/openapi.v1.json)
- **Decisions & Engineering Guides:** [ADRs (0001–0011)](docs/adr/0001-hybrid-dev-and-modular-monolith.md) · [Offline Demo Setup](docs/engineering/demo-offline-setup.md) · [Auth & Deployment Topology](docs/engineering/auth-and-deployment-topology.md) · [Development Workflow](docs/engineering/development-workflow.md) · [Phase 8B Frontend Spec](docs/ux-redesign/08-phase-8b-specification/README.md)
