# Application Layer Instructions (`backend/src/product_intelligence/application/`)

Use-case orchestration rules enforced automatically by `backend/tests/unit/test_architecture_boundaries.py`:

- **Layer dependencies:** Depend only on `domain` contracts/protocols/math and standard library (plus `pydantic` solely for strict input boundary schemas such as `ai_tool_registry.py` or ingestion payload schemas). Never import `infrastructure`, `api`, `sqlalchemy`, `fastapi`, `httpx`, `psycopg`, or concrete LLM clients.
- **Security & bounds:** Enforce `PrincipalContext` scope checks (`allows_source`, `require_*`), `AnalyticalWindowPolicy`, and bounded pagination/target counts at application entry points (`UnifiedIntelligenceService`, `AiToolRegistry`, `AiAnalystService`).
- **AI Analyst boundary:** Keep `AiToolRegistry` restricted to the 7 flat read-only analytical tools with `ConfigDict(extra="forbid")`, normalize outputs deterministically through `AiEvidenceNormalizer`, and wrap untrusted catalog/question strings cleanly.
