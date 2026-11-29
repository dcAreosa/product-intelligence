# API Contracts and Compatibility Guide

This document defines PIP's HTTP `/api/v1` contract conventions, machine-readable OpenAPI artifact management, TypeScript type generation strategy, error envelopes, and backwards-compatibility rules.

## 1. Authoritative OpenAPI Artifact

- **Committed Spec:** `docs/api/openapi.v1.json` (exported deterministically from `product_intelligence.openapi_export`, covering 32 API paths and 93 component schemas).
- **Offline Export Command:**
  ```bash
  cd backend && uv run python -m product_intelligence.openapi_export
  ```
- **CI & Local Drift Check:**
  ```bash
  ./scripts/task.sh openapi-check
  ```
  This verifies that `docs/api/openapi.v1.json` matches FastAPI's current Pydantic models/routes without requiring PostgreSQL or external API credentials, and verifies `frontend/src/api/generated/schema.ts` matches via `pnpm check:api-types`.

## 2. Incremental `openapi-typescript` Evaluation Finding

`openapi-typescript` (`7.13.0`) generates `frontend/src/api/generated/schema.ts` cleanly and passes `--check` comparisons. However, evaluating generated output against live FastAPI JSON responses shows an expected OpenAPI 3.1/Pydantic v2 nuance:

- Pydantic v2 emits `Decimal` fields in JSON Schema as `"anyOf": [{"type": "number"}, {"type": "string"}]` so validation accepts either numeric or string inputs.
- At runtime, FastAPI serializes Python `Decimal` values as **canonical strings** (for example `"495.203730"`, `"45.000000"`) to avoid IEEE-754 floating-point rounding drift.

**Contract Decision:**
- Use `components["schemas"]` directly for structured errors (`ApiErrorResponse`), health contracts (`frontend/src/api/health.ts`), and scalar/enum observability contracts (`frontend/src/api/observability.ts`).
- Preserve explicit string-typed `Decimal` interfaces in `frontend/src/api/intelligence.ts`, `frontend/src/api/ads.ts`, and `frontend/src/api/analytics.ts` so UI formatting helpers never have to narrow `number | string` unnecessarily.

## 3. Unified Structured Error Contract

All non-2xx JSON errors across `/api/v1/*` carry an `X-Request-ID` header and conform to `ApiErrorResponse`:

```json
{
  "detail": "Human-readable primary error message",
  "code": "validation_error | authentication_required | authorization_denied | not_found | conflict | gateway_timeout | internal_error | bad_request",
  "request_id": "sanitized-outbound-request-id",
  "errors": [
    {
      "loc": ["body", "date_to"],
      "message": "Input should be a valid date",
      "type": "date_from_parsing"
    }
  ]
}
```

- `detail` is always preserved as a top-level string for client backwards compatibility.
- `errors` is populated for `422` request validation failures (`ApiValidationErrorItem[]`) and `null` otherwise.
- Unhandled exceptions (`500`) log full structured details internally with `[req=<request_id>]` while returning an opaque external `detail` (`"An unexpected internal error occurred."`) so secrets, SQL strings, or tracebacks never leak to clients.

## 4. Compatibility Policy for Existing UI, DAM Client, & Phase 7.1

Within `/api/v1/*`:
- **Permitted non-breaking changes:** Adding new endpoints, adding optional request fields with backwards-compatible defaults, and adding optional response properties.
- **Forbidden without version bump (`/api/v2`):** Removing or renaming existing fields, changing enum literals incompatibly, changing string-serialized `Decimal` representations into floats, or changing required query/body parameters.
- All response fixtures under `backend/tests/integration/test_openapi_responses.py` validate live HTTP payloads against committed `docs/api/openapi.v1.json` schemas.
