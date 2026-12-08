# Product Intelligence Platform (PIP)

**Multi-source product intelligence platform for ecommerce** — unifying WooCommerce catalogs, WPML localized URLs, Google Search Console (GSC), Google Analytics 4 (GA4), and Google Ads Shopping analytics on PostgreSQL with deterministic identity reconciliation, coverage-aware reporting windows, automated single-worker synchronization, and generic OIDC session authentication.

- **Project Website:** https://dcareosa.github.io/product-intelligence/
- **Living Presentation (`es-ES`):** https://dcareosa.github.io/product-intelligence/slides/
- **Release History:** `v0.3.0` (release candidate) · [`v0.2.0`](https://github.com/dcAreosa/product-intelligence/releases/tag/v0.2.0) · Initial public release [`v0.1.0-mvp`](https://github.com/dcAreosa/product-intelligence/tree/v0.1.0-mvp)

> **Synthetic Demo Notice:** All screenshots, seeded metrics, SKUs, and store records in this repository are **100% synthetic demonstration data** generated offline (`demo_store_eu` / `demo_store_us`). No real commercial data, credentials, or external accounts are required.

---

## Product Purpose & Analytical Contracts

Ecommerce teams typically inspect products across disconnected tools—storefront catalogs (WooCommerce + WPML), Search Console, GA4, and Google Ads—each operating at a different grain, timezone, currency, and identifier convention. Naive dashboards silently coerce missing data to zero, mix incompatible properties or currencies, double-count colliding SKUs, or invent cross-grain conversion rates.

PIP enforces domain-level contracts across every workspace and API response:
- **Deterministic identity & explicit ambiguity:** Storefront listings (`source_products`) stay separate from canonical cross-store products (`canonical_products`). Colliding SKUs (e.g., `SSD`) withhold attribution explicitly rather than guessing (`ADR 0002`, `ADR 0003`, `ADR 0008`).
- **Strict grain & currency isolation:** Point-in-time catalog snapshots, page/day GSC URLs, item/day GA4 events, and Ads Shopping SKU vs. residual campaign spend are never blended across stores, properties, or currencies (`ADR 0004`, `ADR 0005`).
- **Seven explicit metric states:** Every analytical metric resolves to one of seven `AiMetricStatus` states—`observed`, `observed_zero`, `not_observed`, `ambiguous_identity`, `withheld`, `incompatible`, or `insufficient_evidence`—kept independent of reporting-window coverage (`complete`, `partial`, `outside_coverage`).
- **Coverage-aligned reporting windows:** Default 28-day windows and relative presets (`7d`/`14d`/`28d`/`90d`) align to common processed ingestion coverage before issuing analytical queries, surfacing compact partial-coverage or stale-source notices rather than landing on unimported trailing days.

---

## Representative Screenshots (`v0.3.0` Synthetic Demo)

| Products Explorer (`/products`) | Data Sources & Sync Operations (`/data-sources`) |
| :---: | :---: |
| ![Products Explorer showing commercial presets, composable filters, coverage-aligned window, and SKU ambiguity](docs/screenshots/01-products-explorer.png) | ![Data Sources workspace showing sync health, schedule policies, and worker runtime availability](docs/screenshots/06-data-sources.png) |

| Product Detail (`/products/1`) | Product Comparison (`/compare`) |
| :---: | :---: |
| ![Product Detail showing verified tax basis, isolated 4-grain KPIs, and gap-honest daily trend chart](docs/screenshots/02-product-detail.png) | ![Side-by-side product comparison with explicit partial coverage and comparability badges](docs/screenshots/03-product-comparison.png) |

| Channel Investigation — Paid Ads (`/channels/ads`) | Store Pulse (`/overview`) |
| :---: | :---: |
| ![Google Ads channel workspace separating Campaign, Shopping SKU, and Residual spend](docs/screenshots/04-channel-investigation.png) | ![Store Pulse showing factual commercial signals with transparent criteria and drill-through actions](docs/screenshots/05-store-pulse.png) |

---

## Main Capabilities (`v0.3.0`)

- **Products Explorer & Product Detail (`/products`, `/products/:id`):** Unified single-store multi-channel catalog table with product thumbnails, `19`-field server-side sorting, composable AND metric filters, `6` URL-backed commercial workflow presets, category hierarchy paths, verified catalog price tax basis (`Excl. tax`/`Incl. tax`/`Tax unspecified`), `All Stores Catalog` snapshot view, expandable product imagery, gap-honest daily trend charts (`connectNulls={false}`) with accessible data tables, and WPML URL attribution.
- **Compare, Channels & Store Pulse (`/compare`, `/channels/{gsc,ga4,ads}`, `/overview`):** Same-store product comparison (`2–5` products), equal-length period comparison (`Day 1..N`), category-disambiguated quartile cohort benchmarking, property-isolated GSC/GA4/Ads views (separating Shopping SKU spend from residual campaign spend), and factual commercial signals.
- **4-Tab Data Stewardship & Provenance (`/stewardship`):** Read-only operational hub covering catalog source registry & import history, intra-store identity diagnostics, cross-channel attribution quality, paginated cross-store reconciliation candidates with side-by-side imagery and copyable CLI commands, scoped decision history, and a global Provenance Drawer separating browser cache, observed facts, and processed ingestion coverage.
- **Automated Single-Worker Sync & Data Sources (`/data-sources`):** Dedicated scheduled `sync-worker` with timezone-aware schedules, gap recovery, advisory locks, runtime heartbeats, live status & paginated job history UI, and policy-bounded operator sync enqueue (`ADR 0012`).
- **Generic OIDC Sessions & Analyst/Operator Authorization:** FastAPI `AUTH_MODE=oidc_session` BFF (`GET /api/v1/auth/{login,callback,me}`, CSRF-guarded `POST /api/v1/auth/logout`) with Authorization Code + PKCE `S256`, opaque PostgreSQL sessions, default-deny `OIDC_ACCESS_ASSIGNMENTS_JSON` scopes, and React `AuthProvider` lifecycle with cross-tab revalidation (`ADR 0013`).
- **Portable Operational Deployment (`deploy/ops/`):** Host-independent `pip-ops.sh`, revision-pinned release packaging (`package-release` / `verify-manifest`), restore-verified backups, retention pruning, and fail-closed `trusted_loopback`, `synthetic_local`, and `shared_oidc` profiles.
- **CLI Control Plane, AI Analyst Backend & Local MCP Server:** `37` CLI subcommands (WooCommerce, WPML REST/snapshot, GSC, GA4, Ads sync, payload minimization, category/tax metadata, image backfill, audited reconciliation, `seed-demo`, session management), read-only AI Analyst backend (`POST /api/v1/intelligence/analyst/query`, `7` typed tools, `19`-case offline evaluator), and local read-only `stdio` MCP server (`serve-mcp`).

---

## Installation & Synthetic Demo Quick Start

No real store credentials, Google accounts, or identity providers are required.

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
- **Coverage-aligned synthetic demo:** `seed-demo` populates `demo_store_eu` (`EUR`) and `demo_store_us` (`USD`) across `2026-10-19`–`2026-11-22` (covering store/currency isolation, colliding SKU `SSD`, legacy GA4 withholding, verified zero vs. unobserved SKUs, Shopping vs. residual Ads spend, and a cross-store reconciliation candidate). Opening `/products` automatically aligns the default 28-day reporting window to `2026-10-26`–`2026-11-22`.
- **Optional synthetic sync overview:** Run `docker compose --profile full exec backend python -m product_intelligence.cli sync-bootstrap` to populate dataset schedules for `/data-sources`.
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

> **Local Auth Note:** `.env.example` defaults to `APP_ENV=development` and `AUTH_MODE=local_dev` bound to `127.0.0.1` for local demonstration only. Production enforces fail-closed authentication (`AUTH_MODE=token` or `AUTH_MODE=oidc_session`) and hardened credentials. For self-contained operational deployment profiles, see [deploy/ops/INSTALL.md](deploy/ops/INSTALL.md) and [docs/engineering/shared-oidc-deployment.md](docs/engineering/shared-oidc-deployment.md).

---

## Architecture & Technology Stack

PIP is a modular monolith (`api -> application -> domain <- infrastructure`) keeping all analytical HTTP endpoints strictly read-only while isolating mutations to the CLI/worker plane and two narrowly bounded HTTP write exceptions (`POST /api/v1/sync/trigger*` per `ADR 0012` and `/api/v1/auth/*` sessions per `ADR 0013`):

```text
Browser SPA (Nginx -> /api/* reverse proxy, strict CSP)
        │
        ▼
FastAPI /api/v1 (43 routes: PrincipalContext + READ ONLY analytical sessions + bounded sync enqueue & OIDC BFF)
        │
        ▼
PostgreSQL 17 (26 application tables, 18 Alembic migrations)
        ▲
        └── Audited CLI & Dedicated Single-Worker Sync Plane (sync-worker, migrations, reconciliation, seed-demo)
```

| Layer | Stack (`v0.3.0`) |
| :--- | :--- |
| **Frontend** | React 19, TypeScript (strict), Vite 8, Mantine v8, React Router v7, TanStack Query v5, TanStack Table v8, lazy-loaded Recharts, Zod |
| **Backend** | Python 3.13, FastAPI, Pydantic v2, SQLAlchemy 2.x (async), Alembic (`18` migrations), psycopg 3, Authlib / joserfc |
| **Data & Ops** | PostgreSQL 17 (`26` application tables), Docker Compose, unprivileged Nginx (templated CSP), portable `deploy/ops/pip-ops.sh` |
| **AI & Local Tooling** | Provider-neutral `LlmClient` (`llama.cpp` loopback / opt-in OpenAI Responses), official MCP Python SDK (`serve-mcp` stdio) |
| **Quality & CI** | Ruff, Pyright (strict), pytest, ESLint, Prettier, Vitest, Playwright + `@axe-core/playwright`, GitHub Actions (`./scripts/task.sh lint typecheck openapi-check test build`) |

---

## Development Maturity

- **Implemented & Verified in `v0.3.0`:** Full 7-workspace analytical web application, coverage-aware reporting windows, automated single-worker synchronization, 43 OpenAPI v1 routes, 26 application tables across 18 migrations, read-only AI Analyst backend (`7` tools, `19`-case offline evaluator), local synthetic-default `stdio` MCP server, host-independent portable operational deployment (`deploy/ops/`), and generic OIDC Authorization Code + PKCE BFF sessions (`AUTH_MODE=oidc_session`) locally verified with RS256 and HTTPS.
- **Pending Production Acceptance *(not yet completed)*:** Real Microsoft Entra ID integration acceptance, production HTTPS edge termination, shared Google Cloud single-VM deployment, automated off-host backup replication, and controlled multi-user team rollout.
- **Future Product Capabilities:** Empirical local/remote AI model benchmark (`ADR 0010`) and embedded browser chat UI, authoritative WooCommerce orders and refunds ingestion, additional storefronts, and DAM integration.

---

## Documentation & Project Links

- **Project Website:** https://dcareosa.github.io/product-intelligence/
- **Living Spanish Presentation (`es-ES`):** https://dcareosa.github.io/product-intelligence/slides/
- **Original Release Video (`v0.1.0-mvp`):** https://dcareosa.github.io/product-intelligence/video/
- **Architecture & Data Contracts:** [System Architecture](docs/architecture.md) · [Module Map](docs/architecture/module-map.md) · [Analytical Data Contracts](docs/architecture/data-contracts.md) · [OpenAPI v1](docs/api/openapi.v1.json)
- **Decisions & Operations:** [ADRs (0001–0013)](docs/adr/0001-hybrid-dev-and-modular-monolith.md) · [Auth & Deployment Topology](docs/engineering/auth-and-deployment-topology.md) · [Shared OIDC Deployment](docs/engineering/shared-oidc-deployment.md) · [Portable Ops Install Guide](deploy/ops/INSTALL.md)
- **Development & Demo:** [Offline Demo Setup](docs/engineering/demo-offline-setup.md) · [Development Workflow](docs/engineering/development-workflow.md) · [Changelog](CHANGELOG.md) · [Phase 8B Frontend Spec](docs/ux-redesign/08-phase-8b-specification/README.md)
