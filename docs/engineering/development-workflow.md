# Development Workflow, Environments & Verification Matrix

Canonical operational guide for running PIP locally, executing migrations safely, keeping API/TS contracts synced, and matching GitHub Actions CI before committing.

---

## 1. Environments & Standard Commands (`scripts/task.sh` / `Makefile`)

- **Hybrid dev (default):** PostgreSQL 17 runs in Docker Compose (`127.0.0.1:5432`); FastAPI (`127.0.0.1:8000`) and Vite (`127.0.0.1:5173`, proxying `/api`) run natively in WSL2/Linux.
- **Full-container parity (`--profile full`):** Nginx (`:5173` -> container `:8080`) proxies `/api/` to `backend:8000` -> `postgres:5432`.

| Command (`./scripts/task.sh <cmd>`) | Purpose |
| :--- | :--- |
| `up` / `up-full` / `down` | Start Postgres only / build+start full Compose stack / stop containers (preserves DB volume) |
| `dev` | Start Postgres, run Alembic migrations, launch native FastAPI + Vite hot reload |
| `migrate` | Run `uv run alembic upgrade head` against configured local PostgreSQL |
| `seed-demo` | Seed offline synthetic demo dataset (`demo_store_eu`, `demo_store_us`; [demo-offline-setup.md](demo-offline-setup.md)) |
| `import-fixture` | Import baseline JSON product fixtures via `product_intelligence.cli` |
| `openapi-check` | Verify zero drift between FastAPI routes, `docs/api/openapi.v1.json`, and `frontend/src/api/generated/schema.ts` |
| `lint` | Run backend `ruff check` + `ruff format --check` and frontend `eslint` + `prettier --check` |
| `typecheck` | Run backend `uv run pyright` (strict) and frontend `pnpm typecheck` |
| `test` | Run backend `uv run pytest` and frontend `pnpm test` |
| `build` | Run frontend `pnpm build` (`tsc -b && vite build`) |

---

## 2. Database Migrations, Isolated Test DB & Backups

### Alembic Discipline (`backend/alembic/`)
- Run against target DB cleanly:
  ```bash
  cd backend
  uv run alembic upgrade head
  uv run alembic check
  ```
- Always inspect `infrastructure/db/models.py` constraint/index names when creating revisions so `uv run alembic check` produces zero diff without destructive DDL.

### Isolated Integration Testing (`TEST_POSTGRES_DB`)
- Integration tests enforce `validate_test_database_name`: `TEST_POSTGRES_DB` **must contain `test`** and **must never be `product_intelligence`** (default: `product_intelligence_test`).
- Ensure the test database exists and is migrated before running integration tests:
  ```bash
  cd backend && POSTGRES_DB=product_intelligence_test uv run alembic upgrade head
  ```

### Backups (`scripts/pg_backup.sh` & `scripts/pg_restore.sh`)
- See [Backup & Isolated Recovery](backup-and-recovery.md) before any non-trivial local DB maintenance. Never wipe `postgres_data` unless performing an intentional local reset.

---

## 3. OpenAPI & TypeScript Codegen Workflow

Whenever FastAPI route signatures, query parameters, status codes, or Pydantic response models change:
```bash
cd backend && uv run python -m product_intelligence.openapi_export
cd ../frontend && pnpm generate:api-types
cd .. && ./scripts/task.sh openapi-check
```
Remember [api-contracts-and-compatibility.md](api-contracts-and-compatibility.md): FastAPI serializes Python `Decimal` as strings at runtime (`frontend/src/api/{intelligence,ads,analytics}.ts` keep explicit `string` types for decimals).

---

## 4. Verification Matrix & Enforcement Overview

Match verification scope to what changed, then run the full CI-equivalent suite before finishing significant changes:

| Scope Changed | Required Local Checks |
| :--- | :--- |
| **Pure backend domain/app logic** | Targeted `uv run pytest tests/unit/...`, `test_architecture_boundaries.py`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run pyright` |
| **Database repositories / migrations / DB integration** | Above + `uv run alembic check`, PostgreSQL integration suite against `product_intelligence_test` |
| **FastAPI routes / Pydantic schemas** | Above + `openapi-check`, `test_openapi_contract.py`, `test_openapi_responses.py`, `test_api_contracts_and_auth.py`, `pnpm generate:api-types` (if changed) |
| **AI Analyst (`ai_*`, LLM adapters, eval)** | Above + `test_ai_analyst_tools_and_normalizer.py`, `test_ai_analyst_orchestration_and_llm.py`, `test_ai_eval_dataset.py`, `test_ai_analyst_integration.py` |
| **Frontend UI / API client / queries** | `cd frontend && pnpm lint && pnpm format:check && pnpm typecheck && pnpm check:api-types && pnpm test && pnpm build` (plus `pnpm test:e2e` against synthetic demo servers for route/a11y changes) |
| **Documentation / `AGENTS.md` / ADRs** | `cd backend && uv run pytest tests/unit/test_documentation_integrity.py tests/unit/test_architecture_boundaries.py` |

### Full CI-Equivalent Suite (`.github/workflows/ci.yml`)
- **Backend:** `cd backend && uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run python -m product_intelligence.openapi_export --check && uv run alembic check && uv run pytest -v`
- **Frontend:** `cd frontend && pnpm lint && pnpm format:check && pnpm typecheck && pnpm check:api-types && pnpm test && pnpm build`

### Automated vs. Review-Only Guarantees
| Invariant | Automatically Enforced By | Review-Only / Manual Governance |
| :--- | :--- | :--- |
| Layer import isolation (`domain`, `application`) | `tests/unit/test_architecture_boundaries.py` (AST) | Reviewer confirms abstractions stay minimal & cohesive |
| `METRIC_REGISTRY` integrity & AI `extra="forbid"` | `tests/unit/test_architecture_boundaries.py`, `test_comparison_contract.py`, `test_ai_analyst_tools_and_normalizer.py` | Semantic judgment on new metric grain compatibility (`ADR 0005`) |
| OpenAPI & TS schema drift | `./scripts/task.sh openapi-check`, `test_openapi_responses.py` | Non-breaking field deprecation judgement (`api/v1` vs `/api/v2`) |
| Alembic model/schema sync | `uv run alembic check` | Migration safety & zero data loss on live data |
| Auth & read-only SQL scoping | `test_api_contracts_and_auth.py`, `test_principal_auth_integration.py`, `test_analytical_policies_integration.py` | Least-privilege token design in production |
| Markdown links, referenced paths, no leaked secrets in docs | `tests/unit/test_documentation_integrity.py` | Prose accuracy vs newly added planned/implemented status |

---

## 5. Git & Commit Hygiene

- Keep **documentation/`AGENTS.md` updates** cleanly separated from **application code/test commits** when both occur in one milestone.
- Verify `git status` before committing so `.env`, scratch logs, and independent parallel workstreams (`docs/ux-redesign/`, redesign `.agents/skills/`) remain untouched or cleanly excluded.
- Never push remotely unless explicitly instructed.
