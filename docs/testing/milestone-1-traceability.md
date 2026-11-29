# Milestone 1: Requirements-to-Tests Traceability

| Requirement / Property | Automated Test Coverage | Layer |
| :--- | :--- | :--- |
| Valid fixture normalization & persistence (UC-1) | `backend/tests/integration/test_product_ingestion.py::test_import_fixture_persists_products_and_provenance` | Integration (PostgreSQL) |
| Idempotent reimport (UC-2) | `backend/tests/integration/test_product_ingestion.py::test_reimport_same_fixture_is_idempotent` | Integration (PostgreSQL) |
| Meaningful change detection & update (UC-2) | `backend/tests/integration/test_product_ingestion.py::test_reimport_detects_and_updates_changed_product` | Integration (PostgreSQL) |
| Normalization & validation rules (UC-3) | `backend/tests/unit/test_product_normalization.py` | Unit |
| Duplicate external ID / invalid batch rejection & rollback (UC-3) | `backend/tests/integration/test_product_ingestion.py::test_invalid_or_duplicate_batch_rolls_back_and_records_failed_run` | Integration (PostgreSQL) |
| Deterministic pagination, search & filters (UC-4) | `backend/tests/integration/test_products_api.py` | Integration (FastAPI + PostgreSQL) |
| API query validation & 422 error handling (UC-4) | `backend/tests/integration/test_products_api.py::test_list_products_rejects_invalid_query_params` | Integration (FastAPI) |
| Frontend loading, empty, error, populated, filter, pagination & keyboard UI *(superseded in Phase 8B Mantine v8)* | `frontend/src/test/ProductsWorkspace.test.tsx`, `frontend/src/test/PipAppShell.test.tsx` | Component (Vitest + RTL) |
