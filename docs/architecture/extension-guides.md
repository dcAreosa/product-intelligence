# Architecture Extension Guides

Concrete step-by-step procedures for extending PIP safely while preserving modular-monolith boundaries (`api -> application -> domain <- infrastructure`) and CI contracts.

---

## 1. Adding a New Analytical Metric

1. **Register in `domain/comparison.py` (Single Source of Truth):**
   - Add a `MetricRegistryEntry` to `METRIC_REGISTRY` specifying `metric_id`, `source_system`, `unit`, `aggregation_kind` (`point_in_time`, `additive`, `ratio`, `weighted_average`), and `numerator_metric_id`/`denominator_metric_id`/`weight_metric_id` if derived.
2. **Update Domain Calculations & Types:**
   - Extend slice/detail structures in `domain/intelligence.py` and `domain/intelligence_calculations.py` (`assemble_target_period_slice`, `compute_cohort_analysis`) ensuring null/zero/withheld semantics and `Decimal` exactness.
3. **Update Source Readers & Coordinator:**
   - Expose raw numerator/additive fields from the owning reader under `infrastructure/db/intelligence/` and `domain/intelligence_ports.py`, and wire them in `application/intelligence_coordinator.py`.
4. **Update AI Normalizer & Tool Formatting:**
   - Map the metric in `application/ai_evidence_normalizer.py` via `build_ai_metric_value(...)` so it emits the 7 `AiMetricStatus` states and cites `METRIC_REGISTRY` units automatically.
5. **Expose on HTTP Schemas & Regenerate Contracts:**
   - Add optional field(s) to Pydantic response schemas in `api/v1/intelligence.py` (non-breaking inside `/api/v1/*`).
   - Run `cd backend && uv run python -m product_intelligence.openapi_export` and `cd frontend && pnpm generate:api-types` (keep string-typed `Decimal` interfaces in `frontend/src/api/intelligence.ts`, display helpers in `frontend/src/api/intelligenceFormat.ts`, TanStack Query hooks under `frontend/src/query/`, components under `frontend/src/components/`, and tests under `frontend/src/test/` updated per `frontend/AGENTS.md`).
6. **Verify:** Update `tests/unit/test_comparison_contract.py`, `test_intelligence_calculations.py`, and run `test_architecture_boundaries.py` + full CI suite.

---

## 2. Adding a New Data Source or Ingestion Module (Planned Example: WooCommerce Orders)

> **Status Note:** WooCommerce Orders integration is **planned / not yet implemented**. Use this sequence when implementing it or another source connector:

1. **Define Domain Contracts (`domain/orders.py`):**
   - Define immutable domain records (`NormalizedOrderInput`), validation/transport exceptions, client & repository `Protocol` interfaces (`WooCommerceOrdersClient`, `OrdersIngestionRepository`, `OrdersQueryRepository`), and pure grain-normalization functions. Keep zero SQLAlchemy/HTTPX/FastAPI imports.
2. **Add ORM Tables & Alembic Migration:**
   - Add SQLAlchemy 2.x models in `infrastructure/db/models.py` with explicit constraint and index names (`uq_*`, `ix_*`).
   - Create an Alembic revision in `backend/alembic/versions/`, run `uv run alembic upgrade head` and `uv run alembic check` against PostgreSQL.
3. **Implement Concrete Connector & Repository (`infrastructure/`):**
   - Add read-only HTTP client (`infrastructure/woocommerce/`) implementing pagination checks, bounded backoff retries, and secret-redacted config in `infrastructure/config.py`.
   - Implement `SqlAlchemyOrdersIngestionRepository` (with per-source advisory lock + transactional idempotent upsert/content hash) and `SqlAlchemyOrdersQueryRepository` (using `open_readonly_session`).
4. **Implement Application Orchestration (`application/`):**
   - Create `application/orders_sync.py` (CLI sync & failure-run recording) and `application/orders_queries.py` (enforcing `PrincipalContext` & `AnalyticalWindowPolicy`).
5. **Wire CLI & Read-Only API Routes:**
   - Add CLI subcommands in `cli.py` for ingestion/maintenance (never mutate via HTTP).
   - Add thin read-only routes in `api/v1/`, wire dependencies in `api/dependencies.py`, and update `docs/engineering/auth-and-deployment-topology.md`.
6. **Document Grains & Verify:**
   - Document the new fact grain and limitations in `docs/architecture/data-contracts.md`, write unit + PostgreSQL integration tests, export OpenAPI (`openapi-check`), and verify `test_architecture_boundaries.py`.

---

## 3. Adding or Modifying Identity & Reconciliation Rules

1. **Preserve Domain Isolation & Determinism:**
   - Edit identifier hygiene or matching rules only in `domain/reconciliation.py` (`is_valid_gtin`, `is_valid_mpn_or_sku`, `evaluate_product_pair`, `generate_candidate_proposals`, `validate_canonical_group_merge`).
2. **Prove Equivalence Against the Brute-Force Oracle:**
   - Update both `generate_candidate_proposals` (blocked) and `generate_candidate_proposals_bruteforce` (oracle) if blocking buckets change, and verify exact pair equivalence in `tests/unit/test_reconciliation_equivalence.py`.
3. **Evaluate & Preview Before Mutating:**
   - Run evaluation metrics (`application/reconciliation_eval.py`) against ground-truth fixtures and preview impact read-only via `python -m product_intelligence.cli reconcile-candidates --dry-run`.
4. **Respect Audit Trails (`ADR 0003` & `ADR 0008`):**
   - Never auto-merge `canonical_products` on ingestion or overwrite `accepted`/`rejected`/`superseded` human decisions, and always record identifier transitions in `source_product_identifier_history`.

---

## 4. Adding a New Read-Only API Endpoint

1. **Implement / Reuse Application Service First:**
   - Route handlers in `api/v1/*.py` must delegate to an `application/` service enforcing `PrincipalContext` and `AnalyticalWindowPolicy`; never place SQL or domain math in `api/`.
2. **Enforce Security, Timeout & Error Envelope:**
   - Inject `PrincipalContextDep` and service dependency (`Depends(...)`) backed by `open_readonly_session`.
   - Use Pydantic v2 models (`ConfigDict(extra="forbid")` on strict POST query bodies), serialize `Decimal` as strings, and rely on `main.py` exception handlers so errors return `ApiErrorResponse` + `X-Request-ID`.
3. **Register Router & Update OpenAPI / TypeScript Contracts:**
   - Mount on `api_v1_router` in `api/v1/router.py` (never mutate state over HTTP).
   - Run:
     ```bash
     cd backend && uv run python -m product_intelligence.openapi_export
     cd ../frontend && pnpm generate:api-types
     ./scripts/task.sh openapi-check
     ```
4. **Add Contract & Auth Tests:**
   - Add auth/scope (`401`/`403`) tests in `tests/integration/test_api_contracts_and_auth.py` and schema conformance checks in `tests/integration/test_openapi_responses.py`.

---

## 5. Adding a New AI Analyst Tool (Governance-Gated)

> **Governance Gate (`ADR 0006`):** PIP intentionally restricts the AI Analyst to **7** curated read-only tools (`ALLOWED_AI_TOOLS` in `domain/ai_analyst.py`) to keep tool schemas flat, deterministic, and within strict prompt token budgets. Expanding `ALLOWED_AI_TOOLS` requires an explicit ADR amendment before code changes.

1. **Amend ADR 0006 & Update Domain Contract (`domain/ai_analyst.py`):**
   - Extend `AiToolName` and `ALLOWED_AI_TOOLS`, defining how the tool preserves the 7 `AiMetricStatus` states and independent `AiCoverageStatus`.
2. **Add Strict Flat Schema & Adapter (`application/ai_tool_registry.py`):**
   - Create `<ToolName>Args(_StrictToolArgs)` (inherits `ConfigDict(extra="forbid")`), using flat scalar/simple-array parameters only (no nested objects—verified by `test_ai_analyst_tools_and_normalizer.py` and `test_architecture_boundaries.py`).
   - Enforce `PrincipalContext` scope, `AnalyticalWindowPolicy`, bounded pagination/target limits, and delegate strictly through existing `application/` query services.
3. **Add Deterministic Normalizer (`application/ai_evidence_normalizer.py`):**
   - Convert service results into compact, redacted, byte-bounded `AiEvidencePayload` JSON via `wrap_untrusted_data` (catalog fields normalized here; user questions wrapped in `application/ai_analyst_service.py`), `build_ai_metric_value`, `AiSourceProvenance`, and `AiWindowCoverage`.
4. **Add Eval Cases & Tests (`docs/testing/phase-7-ai-eval-spec.md`):**
   - Add scripted orchestration tests (`test_ai_analyst_orchestration_and_llm.py`), tool boundary/auth tests (`test_ai_analyst_tools_and_normalizer.py`), and evaluation cases in `test_ai_eval_dataset.py`.
