# API Layer Instructions (`backend/src/product_intelligence/api/`)

Thin HTTP `/api/v1` delivery boundary under `backend/src/product_intelligence/api/`:

- **Thin routers:** Validate request bodies/params with Pydantic v2, depend on server-resolved `PrincipalContextDep` and injected application services from `dependencies.py`, and map domain exceptions to `ApiErrorResponse` (`main.py` / `errors.py`). Zero direct SQL or business calculations.
- **Read-only contract:** All `/api/v1/*` routes are read-only (`GET` or read-only query `POST` for complex filter/comparison/analyst bodies). Never expose mutation, merge, or sync routes over HTTP.
- **Compatibility & codegen:** Do not rename/remove fields or change string-serialized `Decimal` fields without versioning (`/api/v2`). After any route/schema change, update `docs/api/openapi.v1.json` (`openapi_export`) and `frontend/src/api/generated/schema.ts` (`pnpm generate:api-types`), and keep `./scripts/task.sh openapi-check` + `test_openapi_responses.py` passing.
