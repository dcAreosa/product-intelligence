# Product Intelligence Platform (PIP)

**Master's Software Engineering MVP (`v0.1.0-mvp`)** — A read-only, multi-source analytical platform that unifies ecommerce product catalogs, localized URLs, organic search, behavioral analytics, and paid shopping data into PostgreSQL with deterministic cross-source reconciliation and an evidence-first React/TypeScript analytical workspace.

> **Demo Provenance Notice:** All screenshots, seeded metrics, SKUs, and store records in the public quick start are **100% synthetic demonstration data** generated offline (`demo_store_eu` / `demo_store_us`). They are not real commercial figures and require no private credentials or external accounts.

---

## The Problem PIP Solves

Ecommerce teams typically inspect products across disconnected tools—storefront catalogs (WooCommerce + WPML), Google Search Console (GSC), Google Analytics 4 (GA4), and Google Ads—each operating at a different analytical grain, timezone, currency, and identifier convention. Naive BI rollups silently coerce missing data to zero, mix incompatible GA4 properties or currencies, double-count colliding SKUs, or imply causal conversion rates across unrelated grains.

PIP addresses this with strict domain contracts:
- **Deterministic identity & explicit ambiguity:** Source listings and canonical cross-store products stay distinct; colliding SKUs (e.g., `SSD`) withhold attribution rather than guessing (`ADR 0002`, `ADR 0003`, `ADR 0008`).
- **Grain & currency isolation:** Point-in-time catalog snapshots, page/day GSC URLs, item/day GA4 events, and Ads Shopping SKU vs. residual campaign spend are never blended across stores, properties, or currencies (`ADR 0004`, `ADR 0005`).
- **Seven explicit metric states:** Verified zero (`0`) remains distinct from not observed (`—`), ambiguous identity (`!`), withheld (`⊘`), incompatible (`≠`), and insufficient evidence (`?`).

---

## Implemented MVP Functionality

### Analytical Web Application (React 19 + TypeScript + Mantine v8)
- **Products Explorer (`/products`, default landing):** Unified single-store multi-channel table, `All Stores Catalog` cross-store snapshot mode (zero cross-currency aggregation), and dynamic capability-driven `Commercial Catalog Mode` for stores without configured telemetry.
- **Product Detail (`/products/:canonicalId`):** 4-grain KPI cards, explicit member scope selector, lazy-loaded gap-honest Recharts trend charts (`connectNulls={false}`) with accessible `"Show Data Table"` toggles, WPML translation vs. fallback URLs, and identity caveats.
- **Compare & Cohort Benchmarking (`/compare`):** Same-store product comparison (`2–5` products), equal-length period comparison (`Day 1..N` aligned charts respecting non-comparable catalog snapshots), and category-disambiguated Type-7 quartile cohort benchmarking.
- **Channel Investigation (`/channels/{gsc,ga4,ads}`):** Dedicated GSC URL attribution, GA4 property-isolated engagement & purchasing (explicitly separating preferred vs. legacy/currency-mismatched properties), and Google Ads campaign vs. Shopping SKU spend + residual non-Shopping spend with server-side sorting.
- **Store Pulse (`/overview`):** Evidence-backed single-store launchpad surfacing factual, criteria-transparent signals and context-preserving drill-through actions (remains a secondary route until production-scale latency validation and Product Owner promotion).
- **Data Stewardship (`/stewardship`):** Strictly read-only operational hub for catalog source registry, ingestion run telemetry, on-demand channel import history, server-paginated cross-store reconciliation candidates (`GET /api/v1/reconciliation/candidates/page`), raw evidence inspection, and copyable non-executing operator CLI commands.
- **Provenance Drawer:** Accessible from every screen, disclosing four-way freshness (browser cache state, last API fetch, last source ingestion, reporting-window coverage) and grain boundaries.

### Backend Platform, CLI & AI Foundations (FastAPI + PostgreSQL 17)
- **Modular Monolith (`api -> application -> domain <- infrastructure`):** Read-only `/api/v1/*` HTTP analytical API backed by PostgreSQL read-only transactions, `statement_timeout`, bounded reporting windows (`366d` overview / `180d` comparison & cohort), and server-side `PrincipalContext` scoping (`ADR 0007`, `ADR 0009`).
- **Audited CLI Ingestion & Reconciliation (`product_intelligence.cli`):** Deterministic WooCommerce, WPML, GSC, GA4, and Google Ads sync pipelines, append-only identifier history, auditable reconciliation decisions (`accept-candidate`, `reject-candidate`, `split-product`), and offline synthetic demo seeder (`seed-demo`).
- **API Contract Stability:** Committed OpenAPI v1 schema ([docs/api/openapi.v1.json](docs/api/openapi.v1.json)) with automated drift checking against FastAPI routes and generated TypeScript types (`frontend/src/api/generated/schema.ts`).
- **AI Analyst Backend Foundations & Local MCP Server (Backend Only):** Read-only `POST /api/v1/intelligence/analyst/query` orchestration over 7 strictly typed analytical tools, fail-closed remote execution policies, offline evaluation harness (`ADR 0006`, `ADR 0010`), and a local read-only `stdio` MCP server (`serve-mcp`).

---

## Screenshots (Synthetic Demo Dataset)

| Products Explorer (`/products`) | Product Detail (`/products/1`) |
| :---: | :---: |
| ![Products Explorer showing multi-channel synthetic metrics and explicit SKU ambiguity](docs/screenshots/01-products-explorer.png) | ![Product Detail showing isolated 4-grain KPIs and gap-honest daily trend chart](docs/screenshots/02-product-detail.png) |

| Product Comparison (`/compare`) | Channel Investigation — Paid Ads (`/channels/ads`) |
| :---: | :---: |
| ![Side-by-side product comparison with explicit partial coverage and comparability badges](docs/screenshots/03-product-comparison.png) | ![Google Ads channel workspace separating Campaign, Shopping SKU, and Residual spend](docs/screenshots/04-channel-investigation.png) |

| Store Pulse (`/overview`) |
| :---: |
| ![Store Pulse showing evidence-backed signals with transparent criteria and direct drill-through actions](docs/screenshots/05-store-pulse.png) |

---

## Main Technologies

| Layer | Stack |
| :--- | :--- |
| **Frontend** | React 19, TypeScript (strict), Vite 8, Mantine v8, React Router v7, TanStack Query v5, TanStack Table v8, lazy-loaded Recharts, Zod, Lucide |
| **Backend** | Python 3.13, FastAPI, Pydantic v2, SQLAlchemy 2.x (async), Alembic, psycopg 3 |
| **Database & Serving** | PostgreSQL 17, Docker Compose, Nginx (`nginxinc/nginx-unprivileged:1.27-alpine`) |
| **Quality & CI** | Ruff, Pyright (strict), pytest, ESLint, Prettier, Vitest, Playwright + `@axe-core/playwright`, GitHub Actions |

---

## High-Level Architecture

PIP strictly separates its **read-only HTTP serving plane** from its **CLI write/ingestion plane**:

```text
Browser SPA (Nginx :5173 -> /api/* reverse proxy)
        │
        ▼
FastAPI /api/v1 (PrincipalContext + READ ONLY PostgreSQL transactions + statement_timeout)
        │
        ▼
PostgreSQL 17 ◄── Audited CLI Control Plane (Alembic migrations, source syncs, reconciliation, seed-demo)
```

For full architectural detail, see:
- [System Architecture Overview](docs/architecture.md) & [Module Map](docs/architecture/module-map.md)
- [Analytical Data Contracts & Grains](docs/architecture/data-contracts.md)
- [OpenAPI v1 Specification](docs/api/openapi.v1.json)
- [Architecture Decision Records (ADR 0001 – ADR 0011)](docs/adr/0001-hybrid-dev-and-modular-monolith.md)
- [Phase 8B Frontend UX & Engineering Specification](docs/ux-redesign/08-phase-8b-specification/README.md)

---

## Fresh-Clone Quick Start (Offline Synthetic Demo)

No real store credentials, Google accounts, or private keys are required.

### Option A — Full-Container Quick Start (Recommended for Reviewers; Docker Only)

**Prerequisites:** Git, Docker, and Docker Compose v2+.

```bash
# 1. Clone the repository and enter it
git clone <repository-url>
cd product-intelligence

# 2. Copy the placeholder local environment file
cp .env.example .env

# 3. Build and start PostgreSQL, Alembic migrations, FastAPI, and Nginx-served React
./scripts/task.sh up-full

# 4. Seed the deterministic offline synthetic multi-store demo dataset
docker compose --profile full exec backend python -m product_intelligence.cli seed-demo
```

Open **http://127.0.0.1:5173** in your browser.
- **Tip:** The synthetic demo spans `2026-10-19` through `2026-11-22`. Select a reporting window covering those dates (e.g., `2026-10-01` to `2026-11-29`) to explore populated GSC, GA4, Google Ads, comparison, and Store Pulse observations.
- **Stop containers (preserving DB volume):** `./scripts/task.sh down`

### Option B — Hybrid Local Development Mode (Hot Reload)

**Prerequisites:** Docker & Docker Compose v2+, Python 3.13 + `uv`, Node.js 22+ + `pnpm` 10+.

```bash
cp .env.example .env
cd backend && uv sync && cd ..
cd frontend && pnpm install && cd ..

./scripts/task.sh up
./scripts/task.sh migrate
./scripts/task.sh seed-demo
./scripts/task.sh dev
```

Application URLs in local dev:
- **Frontend:** `http://127.0.0.1:5173`
- **Backend Health:** `http://127.0.0.1:8000/api/v1/health/ready`
- **OpenAPI Docs (non-production only):** `http://127.0.0.1:8000/api/docs`

> **Local Demo Auth Warning:** `.env.example` defaults to `APP_ENV=development` and `AUTH_MODE=local_dev` bound to `127.0.0.1` for single-operator local demonstration only. **This is not a production deployment configuration.**

---

## Demo Data & Provenance

`seed-demo` idempotently populates two synthetic stores (`demo_store_eu` in `EUR` and `demo_store_us` in `USD`) plus synthetic GSC, GA4, and Google Ads observations (`2026-10-19`..`2026-11-22`) designed to demonstrate PIP's analytical invariants:
- **Store & currency isolation:** `demo_store_eu` (`EUR`) vs. `demo_store_us` (`USD`) with shared SKU `DEMO-PRO-001`.
- **Ambiguous duplicate SKU:** Two EU listings sharing SKU `SSD` (GA4/Ads metrics withheld explicitly instead of double-counted).
- **Legacy currency withholding:** Active preferred `demo-ga4-eu` (`EUR`) vs. legacy `demo-ga4-eu-usd-legacy` (`USD`).
- **Verified zero vs. not observed vs. missing SKU:** Dedicated products (`DEMO-ZERO-003`, missing-SKU `#9004`) plus identifier-reassignment history (`DEMO-CONFLICT-005`).
- **Paid Ads reconciliation:** Campaign total spend (`90.00 EUR`) explicitly separated into Shopping offer spend (`70.00 EUR`) and residual non-Shopping spend (`20.00 EUR`), with matched, ambiguous, and unmatched offers.
- **Cross-store reconciliation queue:** Pending `exact_sku_gtin` candidate linking EU `#9001` and US `#9501` for read-only Stewardship review.

See [Offline Multi-Store Demo Setup](docs/engineering/demo-offline-setup.md) for the complete scenario table.

---

## Security & Authorization Approach

- **Fail-closed production auth:** `APP_ENV=production` rejects startup unless `AUTH_MODE=token`, `API_AUTH_TOKENS_JSON` defines active scoped bearer tokens, and `POSTGRES_PASSWORD` overrides the development placeholder. OpenAPI docs are disabled in production.
- **Server-side least-privilege scoping:** Every non-health endpoint enforces `PrincipalContext` store/property scopes in SQL inside read-only PostgreSQL sessions (`open_readonly_session` + `statement_timeout`).
- **Reverse-proxy browser auth boundary & hardened headers:** FastAPI exposes zero wildcard CORS; Nginx serves the SPA same-origin with strict security headers (`X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `script-src 'self'`, `style-src-attr 'none'`, and `style-src-elem 'self' 'unsafe-inline'` for Mantine v8 runtime styles). Under `AUTH_MODE=token`, an authenticating reverse proxy injects `Authorization: Bearer <token>` on proxied `/api/` requests.

See [Auth Matrix & Deployment Topology](docs/engineering/auth-and-deployment-topology.md).

---

## Tests & Continuous Integration

GitHub Actions ([.github/workflows/ci.yml](.github/workflows/ci.yml)) and `./scripts/task.sh` verify:

```bash
./scripts/task.sh lint           # Backend Ruff + Frontend ESLint & Prettier
./scripts/task.sh typecheck      # Backend Pyright (strict) + Frontend tsc
./scripts/task.sh openapi-check  # FastAPI <-> openapi.v1.json <-> schema.ts parity
./scripts/task.sh test           # Backend pytest (unit + isolated test DB) + Frontend Vitest
./scripts/task.sh build          # Frontend production bundle (tsc -b && vite build)
```

Additional browser verification (`cd frontend && pnpm test:e2e`) runs the project-owned Playwright + `@axe-core/playwright` WCAG 2.2 AA suite against the synthetic demo stack. See [Development Workflow & Verification Matrix](docs/engineering/development-workflow.md).

---

## Known Limitations & Deferred Roadmap

The following capabilities are **intentionally deferred beyond `v0.1.0-mvp`** and are not represented as implemented:

| Area | Current MVP Status | Planned Next Step |
| :--- | :--- | :--- |
| **Authoritative WooCommerce Orders & Refunds** | Not yet implemented; GA4 item revenue (event telemetry) and Ads conversion value (platform attribution) remain explicitly separated. | Dedicated backend transactional ingestion milestone. |
| **Embedded AI Analyst UI & Live Provider** | Read-only backend orchestration, 7 analytical tools, offline eval harness, and stdio MCP server exist (`Phase 7.1A/B.1`, `7.2A`); no conversational UI or approved live inference provider yet. | Live local/remote model benchmark (`ADR 0010` Phase 7.1B.2) followed by contextual AI Analyst UI dock. |
| **GSC Search-Query Text** | Page/day URL grain only; search query strings are not ingested. | Optional separate query-grain pipeline if storage/attribution bounds warrant it. |
| **Reconciliation Mutations** | Strictly CLI-only (`accept-candidate`, `reject-candidate`, `split-product`); HTTP remains read-only (`ADR 0003`). | Authenticated write workflow only if multi-operator web triage is authorized later. |
| **Production-Scale Latency Validation** | Verified on synthetic demo and container smoke tests; large commercial catalogs (10k+ SKUs / 90–366d windows) require staging measurement before promoting `/overview` to default landing. | Measure real-volume p95 latency in staging before prioritizing `API-01`/`API-02`/`API-09`. |
