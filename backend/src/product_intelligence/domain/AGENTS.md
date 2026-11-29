# Domain Layer Instructions (`backend/src/product_intelligence/domain/`)

Strict inner-core rules enforced automatically by `backend/tests/unit/test_architecture_boundaries.py`:

- **Zero framework or outer-layer imports:** Never import `fastapi`, `sqlalchemy`, `pydantic`, `pydantic_settings`, `httpx`, `psycopg`, `alembic`, LLM SDKs, or `product_intelligence.{application,infrastructure,api}`.
- **Contracts & purity:** Define frozen dataclasses (`@dataclass(frozen=True, slots=True)`), `Literal`/enum contracts, pure calculations, and `Protocol` ports (e.g., `IntelligenceQueryRepository`, `LlmClient`, source readers).
- **Authoritative semantics:** Update `METRIC_REGISTRY` in `comparison.py` (single source of truth for metrics) and preserve the 7 `AiMetricStatus` validity states and independent `AiCoverageStatus` in `ai_analyst.py` (never convert missing/withheld metrics to `0`).
