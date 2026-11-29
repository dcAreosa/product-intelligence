# Multi-Agent Collaboration & Parallel Workstream Guide

Conventions for running independent AI coding agents safely across PIP (backend, frontend, documentation, and parallel redesign workstreams).

---

## 1. File Ownership & Parallel Isolation Rules

Multiple agents or workstreams may operate concurrently in separate branches/worktrees or disjoint directories:

1. **Declare explicit directory/file ownership before starting.** Never modify files belonging to another active workstream without coordination:
   - UI/UX discovery/redesign workstream owns `docs/ux-redesign/` and redesign-specific `.agents/skills/{impeccable,vercel-composition-patterns,web-design-guidelines,webapp-testing}/`.
   - Backend/architecture workstreams must leave `docs/ux-redesign/` and `.env` untouched.
2. **Preserve shared single sources of truth:**
   - Metric definitions -> `backend/src/product_intelligence/domain/comparison.py` (`METRIC_REGISTRY`).
   - OpenAPI wire contract -> `docs/api/openapi.v1.json` + `frontend/src/api/generated/schema.ts`.
   - Schema history -> `backend/alembic/versions/` (coordinate migration numbering/heads when two branches touch DB schema).
3. **Database & external runtime safety in parallel:**
   - Run automated tests strictly against isolated `TEST_POSTGRES_DB` (`product_intelligence_test`), never against the shared development DB `product_intelligence` while another task relies on it.
   - Never trigger concurrent `import-*` or `reconcile-candidates` mutations on the same PostgreSQL database without coordination.

---

## 2. Backend & Frontend API Contract Reconciliation

- Backend authors own FastAPI routes, Pydantic models, `docs/api/openapi.v1.json`, and `frontend/src/api/generated/schema.ts` regeneration via `./scripts/task.sh openapi-check`.
- Frontend authors build typed resource clients (`frontend/src/api/`), TanStack Query hooks (`frontend/src/query/`), and UI components against `docs/api/openapi.v1.json` and [api-contracts-and-compatibility.md](api-contracts-and-compatibility.md) without assuming unimplemented routes exist.
- If a frontend feature requires a missing endpoint or field:
  1. Treat the missing backend capability as an explicit blocker/handover request.
  2. Never hardcode fake metrics, client-side derived ratios that violate grain rules, or fallback mock data pretending to be live analytics.

---

## 3. Concurrent Git Worktrees, Selective Staging & Conflict Resolution

When running independent Codex or Antigravity tasks concurrently:

1. **Create a dedicated worktree and branch per task** (keeps `.env`, database volumes, and the primary worktree's untracked UI/UX assets undisturbed):
   ```bash
   git worktree add ../pip-<task> -b feat/<scope>-<task>
   ```
   Declare owned directories in the task prompt (for example, `backend/` vs `frontend/` vs `docs/`) and never touch files outside that scope.
2. **Stage files selectively — never use `git add -A` or `git add .`:**
   Untracked parallel workstream files (`docs/ux-redesign/`, `.agents/skills/{impeccable,vercel-composition-patterns,web-design-guidelines,webapp-testing}/`) live in the primary checkout. Always pass explicit paths:
   ```bash
   git status -sb
   git add <explicit-file-or-doc-paths>
   ```
3. **Integrate changes safely and regenerate derived artifacts (OpenAPI / TS / Alembic):**
   ```bash
   git fetch origin
   git rebase main   # or: git merge --no-ff main
   ```
   - **API schema & TypeScript conflicts:** Never hand-merge `docs/api/openapi.v1.json` or `frontend/src/api/generated/schema.ts`. Resolve Python route/schema conflicts, then regenerate and verify:
     ```bash
     cd backend && uv run python -m product_intelligence.openapi_export
     cd ../frontend && pnpm generate:api-types
     cd .. && ./scripts/task.sh openapi-check
     ```
   - **Alembic migration head collisions:** Check for multiple heads (`cd backend && uv run alembic heads`). Rebase/renumber the newer revision cleanly against `main`'s head and verify zero schema drift (`cd backend && POSTGRES_DB=product_intelligence_test uv run alembic upgrade head && uv run alembic check`).
4. **Verify integration tests and clean up safely:**
   - Before merging into `main`, run CI-parity checks against isolated `product_intelligence_test` (`TEST_POSTGRES_DB=product_intelligence_test uv run pytest`).
   - Only remove a worktree once `git status -sb` confirms zero uncommitted edits or unmerged commits:
     ```bash
     git -C ../pip-<task> status -sb
     git worktree remove ../pip-<task>
     ```

---

## 4. Structured Agent Handoff Template

Use this compact format when handing off partial work, reporting a milestone, or posting a review summary:

```markdown
## Handoff Summary
- **Scope Owned:** `<directories / modules / commits>`
- **Implemented:** `<concise bullet list citing exact files & symbols>`
- **Not Implemented / Deferred:** `<explicit gaps or blockers>`
- **Untouched Parallel Paths:** `<e.g., docs/ux-redesign/, .env>`
- **Verified Checks (Post-Final-Edit):**
  - `<command>` -> `<exact pass/fail counts>`
- **Remaining Risks / Next Actions:** `<clear ordered next steps>`
```
