---
name: test-engineering
description: >-
  Design, write, and review automated tests across unit, integration, API
  contract, React component, and E2E layers. Use when adding features, fixing
  bugs, auditing test coverage, or eliminating flaky/over-mocked tests.
---

# Test Engineering

Ensure every behavior change or bug fix has deterministic, behavior-focused automated tests covering both happy paths and failure conditions.

## Test Pyramid & Stack Mapping

1. **Unit Tests** (`backend/tests/unit/`, `pytest`):
   - Test `domain/` logic and `application/` services using lightweight fake/stub implementations of `domain/` `Protocol` interfaces.
   - Avoid mocking internal private methods; test observable outputs and domain errors.
2. **Integration & API Contract Tests** (`backend/tests/integration/`, `pytest` + `httpx.AsyncClient`):
   - Exercise FastAPI routes end-to-end through dependency injection (`app.dependency_overrides` only at genuine external boundaries like DB probes).
   - Verify HTTP status codes, response JSON schema/types, headers, and failure responses (e.g., `503` when DB is unavailable, `422` on invalid input).
3. **Frontend Component Tests** (`frontend/src/test/`, `vitest` + `@testing-library/react`):
   - Query by accessible roles, labels, and text (`getByRole`, `getByLabelText`), not CSS classes or internal state.
   - Mock at the API/fetch boundary (`vi.spyOn(globalThis, "fetch")` or MSW), never mock child components unless isolating a heavy third-party widget.
   - Assert **loading**, **success**, and **error** states explicitly.
4. **End-to-End Tests** (only when justified for critical multi-step user journeys across running frontend + backend + DB).

## Quality Guardrails

- **Negative & Regression Testing**: Every bug fix needs a regression test that fails before the fix. Every boundary needs invalid-input and dependency-failure tests.
- **Deterministic Fixtures**: Avoid wall-clock `sleep`, random unseeded data, or shared mutable state across tests. Reset `app.dependency_overrides` and `vi.restoreAllMocks()` after each test.
- **Honest Verification**: Never claim tests pass unless executed after the final edit with all cases passing.
