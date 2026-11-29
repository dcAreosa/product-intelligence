# Milestone 2 — Requirements Traceability & Evaluation Matrix

## 1. Requirements to Implementation & Verification Mapping

| Requirement | Implementation | Automated Tests / Verification |
| --- | --- | --- |
| Canonical link & title stability across reimports | `SqlAlchemyProductIngestionRepository.import_batch` (`product_repository.py`) | `test_reconciliation_and_observability.py::test_reconciliation_lifecycle_and_observability_endpoints` |
| Concurrent source ingestion safety | PostgreSQL `on_conflict_do_nothing` + `pg_advisory_xact_lock(source_row.id)` | `product_repository.py` + `test_product_ingestion.py` |
| Auditable failed ingestion runs (`records_rejected`) | `IngestionRunModel.records_rejected`, `record_failed_run` | `0003_reconciliation.py`, `test_product_ingestion.py` |
| Family (`variable`) vs Variant (`variation`) & identifier model | `gtin`, `mpn`, `parent_external_id`, `variant_attributes` in `models.py` & `products.py` | `test_product_normalization.py`, `test_reconciliation_rules.py` |
| Deterministic cross-source matching with explainable evidence | `evaluate_product_pair` (`domain/reconciliation.py`) | `test_reconciliation_rules.py` (10 unit tests covering GTIN, MPN+variant, SKU collision guard, variable-vs-variation guard, title+category) |
| CLI candidate generation, accept/reject/split & audit log | `cli.py`, `ReconciliationService`, `reconciliation_decisions` | `test_reconciliation_and_observability.py` |
| Read-only observability REST endpoints | `api/v1/ingestion.py`, `api/v1/reconciliation.py` | `test_reconciliation_and_observability.py` |
| Accessible React UI for Reconciliation & Ingestion *(superseded in Phase 8B Mantine v8)* | `StewardshipPage.tsx`, `CandidateCliHelper.tsx` | `frontend/src/test/StorePulseAndStewardship.test.tsx`, `frontend/e2e/run-regression.mjs` |

## 2. Ground-Truth Evaluation Methodology

- **Fixtures**: `backend/fixtures/woocommerce_products.json` (`14` EU records) and `backend/fixtures/woocommerce_us_products.json` (`16` US records), totaling `30` source listings.
- **Ground Truth**: `backend/fixtures/reconciliation_ground_truth.json` (`9` independent `equivalent_pairs` + `5` `explicit_non_matches` covering SKU collision, variation conflicts, variable-vs-variation mismatch, and missing identifiers).
- **Command**: `cd backend && uv run python -m product_intelligence.cli evaluate-reconciliation`
- **Observed Baseline Output** (before manual CLI `accept-candidate` confirmation):
  - `Ground truth pairs: 9`
  - `Proposed candidates -> TP=9, FP=1, FN=0, Precision=0.9, Recall=1.0, F1=0.9474`
  - `Confirmed links     -> TP=0, FP=0, FN=9, Precision=0.0, Recall=0.0, F1=0.0`

## 3. Milestone 3 Prerequisites — Explicit Fixture Universe & Freshness Guard

- **Explicit Fixture Universe (`reconciliation_eval.py`, `cli.py`)**: `evaluate_against_ground_truth` accepts `fixture_paths` (`woocommerce_products.json` and `woocommerce_us_products.json`) and restricts `scoped_snapshots` to exact `(source_code, external_id)` pairs from those manifests. Extra unrelated products—even under the same `source_code`—are excluded from the closed-world evaluation universe, and any missing expected fixture records are reported in `missing_ground_truth_records` (causing `evaluate-reconciliation` to exit non-zero).
- **Candidate Freshness (`reconciliation_repository.py`)**: `accept_candidate` re-runs `evaluate_product_pair` on the locked `SourceProductModel` rows inside the acceptance transaction and raises `ReconciliationConflictError` if the candidate's matching evidence has become stale.
