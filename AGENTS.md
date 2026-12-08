# AGENTS.md — Product Intelligence Platform (PIP)

Canonical project instructions for all AI coding agents (Codex CLI, Antigravity CLI, IDE assistants) and human contributors.
Scoped `AGENTS.md` files exist in `backend/`, `backend/src/product_intelligence/{domain,application,infrastructure,api}/`, `backend/alembic/`, and `frontend/` with local layer rules.

## 1. Project Purpose & Implemented vs. Planned Boundary

PIP is a modular-monolith analytical platform integrating **WooCommerce** catalogs, **WPML** localized URLs/identities, **Google Search Console (GSC)**, **Google Analytics 4 (GA4)** ecommerce items, and **Google Ads** Shopping product analytics into PostgreSQL with deterministic cross-source reconciliation and a read-only FastAPI + React/TypeScript analytical interface.

For current branch state, active workstreams, latest verified checks, operational baselines, and open decisions in the internal development repository, see `docs/STATUS.md` (when present; live Git state and directly observed evidence always take precedence).

- **Durable platform capabilities:**
  - Read-only CLI ingestion and dedicated single-worker automated scheduling (`sync-worker`, `sync_dataset_states`, `sync_jobs`, `sync_worker_runtime`) for WooCommerce (`simple` `es` products, category hierarchy, verified price tax basis, allowlisted payload minimization), WPML REST/snapshot localization, GSC, GA4, and Google Ads; deterministic reconciliation (`match_candidates` + auditable `reconciliation_decisions` + `source_product_identifier_history`).
  - Analytical `/api/v1/*` HTTP endpoints (`products`, `ingestion`, `reconciliation`, `stewardship`, `analytics`, `gsc`, `ads`, `intelligence` explorer/detail/performance, product/period/cohort comparisons) running strictly read-only sessions, plus two narrowly bounded HTTP write exceptions: authenticated policy-bounded sync enqueue (`POST /api/v1/sync/trigger`, `POST /api/v1/sync/trigger-all` per [ADR 0012](docs/adr/0012-controlled-sync-enqueue-authorization.md)) and OIDC authentication flow/session persistence (`GET /api/v1/auth/login`, `GET /api/v1/auth/callback`, `GET /api/v1/auth/me`, `POST /api/v1/auth/logout` per [ADR 0013](docs/adr/0013-oidc-authentication-and-server-side-sessions.md)).
  - Individual OIDC authentication BFF (`AUTH_MODE=oidc_session`), PostgreSQL opaque server-side sessions (`0018_auth_sessions`), default-deny `OIDC_ACCESS_ASSIGNMENTS_JSON` Analyst/Operator scopes, frontend auth lifecycle (`AuthContext.tsx`, `AuthBoundaryScreens.tsx`), and portable self-contained release packaging (`trusted_loopback`, `synthetic_local`, `shared_oidc` profiles via `deploy/ops/pip-ops.sh`; locally verified with RS256/HTTPS — real Microsoft Entra ID & production HTTPS acceptance pending Phase 4D).
  - Read-only AI Analyst backend (`POST /api/v1/intelligence/analyst/query`): 7 strictly typed tools (`AiToolRegistry`), deterministic evidence normalization (`AiEvidenceNormalizer`), bounded orchestration (`AiAnalystService`), provider-neutral `LlmClient` port with local loopback `LlamaCppHttpClient` and opt-in `OpenAiResponsesHttpClient` (`AI_ANALYST_ALLOW_REMOTE` + `AI_ANALYST_ALLOW_REAL_DATA_REMOTE` fail-closed guards via `AiRemoteExecutionPolicy`), plus offline cost estimator (`ai_cost.py`), 19-case evaluation harness (`ai_eval_runner.py`), and `evaluate-ai-analyst` CLI command.
  - Read-only local `stdio` MCP server (`infrastructure/mcp/server.py`, `serve-mcp` CLI command, workspace `.agents/mcp_config.json`): exposes strictly the 7 `AiToolRegistry` tools to Antigravity CLI and standards-compliant MCP clients with stderr-only logging, non-escalating `PrincipalContext` resolution, and fail-closed `AiMcpDataExposurePolicy` (`AI_MCP_ALLOW_REAL_DATA=false` synthetic-only default).
  - React 19 + TypeScript + Mantine v8 analytical frontend (`ADR 0011`, [Phase 8B specification](docs/ux-redesign/08-phase-8b-specification/README.md), and [frontend/AGENTS.md](frontend/AGENTS.md)) including Product Explorer (19-field sorting, composable metric filters, commercial presets, imagery), Detail, Overview, Channels, Compare, Data Stewardship, and Data Sources workspaces.
- **Planned / NOT yet implemented:**
  - Production Google Cloud shared deployment & live Microsoft Entra ID / HTTPS edge acceptance (Phase 4D), live WooCommerce orders/refunds integration, live DAM multiplatform production integration, Digalco operational onboarding, AI Analyst conversational React frontend, live local/remote model benchmark execution & empirical comparison (`ADR 0010`), and distributed multi-worker/microservice architectures.
  - Never document or code against planned functionality as though it exists today.
- **Protected local / parallel workstream paths (do not disturb):** Historical UX discovery archives (`docs/ux-redesign/00..07/`, `evidence/`), redesign-local skills (`.agents/skills/{impeccable,vercel-composition-patterns,web-design-guidelines,webapp-testing}/`), local presentation assets, and `.env` must remain untouched unless explicitly instructed. Tracked Phase 8B frontend specs live under `docs/ux-redesign/08-phase-8b-specification/`.

## 2. Architecture & Layer Boundaries

Strictly maintain `api -> application -> domain <- infrastructure`:
- `domain/` (`backend/src/product_intelligence/domain/`): Pure immutable types, domain math, `METRIC_REGISTRY`, `PrincipalContext`, and `Protocol` ports. Zero outer-layer or framework imports.
- `application/` (`backend/src/product_intelligence/application/`): Orchestration, use cases, AI tool registry/normalizer/analyst service depending only on `domain` ports and math. Zero SQLAlchemy, HTTPX, FastAPI, or concrete LLM adapters.
- `infrastructure/` (`backend/src/product_intelligence/infrastructure/`): SQLAlchemy 2.x repositories/readers, shared catalog lookup queries (`catalog_lookups.py`), external HTTP connectors, Alembic session/settings (`pydantic-settings`), and LLM adapters (`infrastructure/llm/`).
- `api/` (`backend/src/product_intelligence/api/`): Thin `/api/v1` FastAPI routers, dependency wiring (`dependencies.py`), Pydantic wire schemas, and standardized `ApiErrorResponse` handling.
- `frontend/` (`frontend/src/`): Strict TypeScript React 19 + Vite + Mantine v8 SPA (`ADR 0011`); `src/api/` -> `src/query/` -> `src/pages/` & `src/components/`, using relative `/api/...` proxy paths.

See [Module Map](docs/architecture/module-map.md) for exact modules and dependencies.

## 3. Non-Negotiable Engineering & Analytical Invariants

1. **Single Metric Registry (`METRIC_REGISTRY`):** All 19 analytical metrics live in `backend/src/product_intelligence/domain/comparison.py`. Never add shadow metric registries, opaque confidence/opportunity scores, or hardcoded business thresholds (`ADR 0005`).
2. **Store, Property & Account Isolation:** Never mix `zoca_woocommerce` vs `digalco_woocommerce`, legacy `zoca-es` vs preferred `zoca-ga4` GA4 properties, different currencies, or separate Google Ads accounts (`ADR 0004`, `ADR 0005`).
3. **Strict Attribution Grains:** Respect point-in-time WooCommerce snapshots (never sum `woo_price`), GSC page/day URL grain, GA4 item/day grain, and Ads Shopping SKU vs residual campaign totals. Never compute GA4-purchases / GSC-clicks conversion rates or causal attribution (`docs/architecture/data-contracts.md`).
4. **Zero vs. Non-Observed Semantics:** Preserve the 7 `AiMetricStatus` states (`observed`, `observed_zero`, `not_observed`, `ambiguous_identity`, `withheld`, `incompatible`, `insufficient_evidence`). Never coerce `null` to `0`. Keep `coverage_status` (`complete`, `partial`, `outside_coverage`) independent of metric validity (`ADR 0005`, `ADR 0006`).
5. **Explicit Ambiguity & Deterministic Identity:** Duplicate SKUs, colliding URLs, and ambiguous attributions must remain explicit (`ambiguous_identity` / `unmatched`); cross-source links only change through audited reconciliation workflows (`ADR 0002`, `ADR 0003`, `ADR 0008`).
6. **Read-Only Analytical Plane, Principal-Scoped & Bounded Queries:** Every HTTP analytical endpoint resolves server-side `PrincipalContext` (`domain/auth.py`), opens a read-only PostgreSQL session (`open_readonly_session`), and enforces `AnalyticalWindowPolicy` (`366` overview / `180` comparison & cohort days) plus `statement_timeout` (`ADR 0009`). Only two narrowly bounded HTTP write exceptions are authorized: policy-bounded async `sync_jobs` enqueue (`ADR 0012`) and `auth_oidc_flows`/`auth_sessions` persistence (`ADR 0013`).
7. **Strict Validation & Provider-Neutral Bounded AI:** Reject unknown input fields (`ConfigDict(extra="forbid")` on AI tool args and strict schemas). `AiAnalystService` only exposes the 7 read-only tools in `application/ai_tool_registry.py`, treats DB/user text as untrusted (`wrap_untrusted_data`), and speaks to `LlmClient` without silent local-to-remote fallback (`ADR 0006`, `ADR 0010`).
8. **Derived Attribution & Alembic Discipline:** `ga4_item_daily_facts` never stores `canonical_product_id` (`ADR 0004`). Schema changes happen exclusively via Alembic migrations matching `infrastructure/db/models.py` cleanly (`uv run alembic check`).
9. **API & OpenAPI Contract Stability:** Preserve committed `docs/api/openapi.v1.json`, string-serialized `Decimal`s, and `ApiErrorResponse` (`docs/engineering/api-contracts-and-compatibility.md`).
10. **Security & Local-By-Default Bindings:** Never commit `.env` or secrets, never log credentials/PII, require `AUTH_MODE=token` or `AUTH_MODE=oidc_session` in production (`ADR 0009`, `ADR 0013`), bind dev/loopback ports to `127.0.0.1`, and avoid wildcard CORS (`ADR 0001`, `ADR 0009`).
11. **Frontend Explicit States & Accessibility:** Handle `loading`, `error`, and `success` explicitly on every async boundary with semantic HTML and WCAG 2.2 AA compliance (`frontend/AGENTS.md`).
12. **Honesty & Post-Edit Verification:** Never claim checks, migrations, or builds pass unless executed after the final edit and observed passing.

## 4. Safety & Operational Boundaries

- **Read-only analytical HTTP API & narrow write boundaries:** Never add HTTP endpoints that mutate catalog state, accept/reject reconciliation candidates, execute external connectors synchronously, edit sync schedules, or run shell commands. Only the explicitly authorized `POST /api/v1/sync/trigger`, `POST /api/v1/sync/trigger-all` (`ADR 0012`) and `/api/v1/auth/*` session endpoints (`ADR 0013`) may perform bounded database writes.
- **Database safety:** Integration tests must target a dedicated test database (`TEST_POSTGRES_DB` containing `test`, never `product_intelligence`). Never run destructive resets, reconciliation mutations, or cleanup scripts against the dev DB without explicit authorization.
- **External systems & AI cost safety:** Never connect to live WooCommerce/GA4/GSC/Ads APIs, download LLM weights, or call paid remote LLM providers during routine development/testing unless explicitly instructed.
- **Repository & public publication boundary:** Authoritative development lives in the private development repository (private remote `origin`: `dcAreosa/product-intelligence-dev`); public distribution (`dcAreosa/product-intelligence`) is isolated in a separate public distribution clone with independent history descending from `v0.1.0-mvp`. Never push internal development history or branches to the public repository. Merging into `main`, public publication, and releases require explicit human authorization; no force pushes or shared-history rewrites by default.
- **Protected workspace paths:** Never alter `.env`, local `.agents/mcp_config.json` overrides, `docs/presentation/`, or the parallel UI/UX redesign files (`docs/ux-redesign/{00..05,07,evidence}/`, `.agents/skills/{impeccable,vercel-composition-patterns,web-design-guidelines,webapp-testing}/`).

## 5. Standard Agent Workflow

1. Resume context via the lightweight protocol in [agent-collaboration.md](docs/engineering/agent-collaboration.md): read this root `AGENTS.md`, `docs/STATUS.md` (when present), live `git status -sb` / `git log`, and only the relevant scoped `AGENTS.md` and ADRs/specs.
2. Inspect the actual implementation files and existing tests before planning changes.
3. Keep changes minimal, cohesive, and aligned with layer boundaries (avoid speculative abstractions).
4. For schema changes: edit `models.py`, create an Alembic migration, apply to test DB, and run `uv run alembic check`.
5. For backend API changes: run `./scripts/task.sh openapi-check` (and regenerate `docs/api/openapi.v1.json` + `frontend/src/api/generated/schema.ts` intentionally when contracts expand non-breakingly).
6. Write or update unit and integration tests covering happy paths, edge cases, and failure/auth bounds.
7. Run targeted checks first, then run verification proportional to change scope (full CI-equivalent checks for significant iterations or releases).
8. Close the iteration per [agent-collaboration.md](docs/engineering/agent-collaboration.md): update `docs/STATUS.md`, canonical docs, or ADRs when materially affected.
9. Stage explicit paths only (`git add <paths>`, never `git add -A`/`.`) for scoped commits on short-lived branches; push safe checkpoints only to verified private `origin` when authorized, keep merges to `main`/public publication/releases gated on explicit human authorization, and report only directly observed file paths, symbols, and command outputs.

## 6. Documentation Map

| Topic | Authoritative Document |
| :--- | :--- |
| Current project status & active workstreams | `docs/STATUS.md` *(internal development repository)* |
| System & module map | [docs/architecture/module-map.md](docs/architecture/module-map.md) |
| Analytical grains & metric semantics | [docs/architecture/data-contracts.md](docs/architecture/data-contracts.md) |
| Extension how-to guides (metric, source, API, AI tool) | [docs/architecture/extension-guides.md](docs/architecture/extension-guides.md) |
| High-level system overview | [docs/architecture.md](docs/architecture.md) |
| Commands, DB, test matrix, CI parity | [docs/engineering/development-workflow.md](docs/engineering/development-workflow.md) |
| Multi-agent collaboration, lifecycle & handoffs | [docs/engineering/agent-collaboration.md](docs/engineering/agent-collaboration.md) |
| HTTP `/api/v1`, OpenAPI, & TS types | [docs/engineering/api-contracts-and-compatibility.md](docs/engineering/api-contracts-and-compatibility.md) |
| Auth matrix, OIDC & deployment topology | [docs/engineering/auth-and-deployment-topology.md](docs/engineering/auth-and-deployment-topology.md), [docs/engineering/shared-oidc-deployment.md](docs/engineering/shared-oidc-deployment.md) |
| Frontend design system & Phase 8B specification | [docs/adr/0011-frontend-design-system-and-component-stack.md](docs/adr/0011-frontend-design-system-and-component-stack.md), [docs/ux-redesign/08-phase-8b-specification/README.md](docs/ux-redesign/08-phase-8b-specification/README.md) |
| AI analyst architecture & provider-neutral inference | [docs/adr/0006-local-ai-analyst-architecture.md](docs/adr/0006-local-ai-analyst-architecture.md), [docs/adr/0010-provider-neutral-ai-inference.md](docs/adr/0010-provider-neutral-ai-inference.md) |
| AI evaluation spec & local `llama.cpp` deployment | [docs/testing/phase-7-ai-eval-spec.md](docs/testing/phase-7-ai-eval-spec.md), [docs/engineering/local-llama-cpp-deployment.md](docs/engineering/local-llama-cpp-deployment.md) |
| PIP MCP server & Antigravity CLI setup | [docs/engineering/pip-mcp-antigravity.md](docs/engineering/pip-mcp-antigravity.md) |
| Offline demo data & backup/recovery | [docs/engineering/demo-offline-setup.md](docs/engineering/demo-offline-setup.md), [docs/engineering/backup-and-recovery.md](docs/engineering/backup-and-recovery.md) |
| Architecture Decision Records | [docs/adr/](docs/adr/0001-hybrid-dev-and-modular-monolith.md) |
