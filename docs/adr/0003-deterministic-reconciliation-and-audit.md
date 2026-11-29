# ADR 0003: Deterministic Reconciliation, Candidate/Decision Separation, and Ingestion Locking

- **Status:** Accepted
- **Date:** 2026-11-14

## Context

Milestone 2 introduces a second independent WooCommerce catalog. We must propose cross-source equivalences without silent automatic merges, support correcting mistaken links without deleting source records, and prevent concurrent ingestion races.

## Decisions

### 1. Separate `match_candidates` from Confirmed `canonical_product_id` Links
- Rule-based matching writes explainable proposals to `match_candidates` (`pending`, `accepted`, `rejected`, `superseded`) with structured `evidence` JSON.
- `source_products.canonical_product_id` is only merged when an operator explicitly accepts a candidate via the local CLI, and can be split/reassigned via `split-product` with full history in `reconciliation_decisions`.

### 2. Preserve Canonical Titles & Serialize Source Imports
- Reimporting a `source_products` row never overwrites `canonical_products.title` when `canonical_products` is shared, preventing one store's title edit from clobbering another's canonical label.
- `SqlAlchemyProductIngestionRepository.import_batch` acquires `pg_advisory_xact_lock(source_system_id)` inside the batch transaction so concurrent imports for the same source serialize cleanly.

## Consequences
- Every merge, rejection, and split is auditable and reversible without data loss.
- No ML, embeddings, or unauthenticated HTTP mutation endpoints are introduced.

## Milestone 2.1 Remediation Addendum (Group Integrity, State Transitions & Scaling)

- **Atomic Cluster-Level Merging**: `accept_candidate` locks both canonical groups, validates the entire prospective cluster (`validate_canonical_group_merge` — checking conflicting GTINs, MPNs, product types/variant attributes, same-source duplicates, and prior rejected pairs), and reassigns **all** `source_products` from the losing `canonical_product_id` to the surviving `min(canonical_product_id)`.
- **Retained Empty Canonical Records**: Empty `canonical_products` rows left behind after a merge are **intentionally retained** (not deleted) so immutable `reconciliation_decisions.previous_canonical_product_id` foreign keys remain intact for auditability.
- **Same-Source Duplicate Policy**: Distinct `external_id` listings from the same `source_system_id` are conservatively blocked from sharing a canonical identity during merges, as each store listing has a distinct external catalog identity.
- **Candidate State Lifecycle**: `pending` -> `accepted` | `rejected` | `superseded`; `accepted` -> `superseded` (via `split-product`). Repeated identical `accept`/`reject` commands are idempotent no-ops without duplicate audit rows; `superseded` and `rejected` candidates cannot be accepted directly, and `upsert_candidates` preserves `accepted`/`rejected`/`superseded` states while retiring stale `pending` candidates to `superseded`.
- **Advisory Lock Namespaces**: Ingestion uses `pg_advisory_xact_lock(1, source_system_id)`; reconciliation mutations use `pg_advisory_xact_lock(2, 1)` plus deterministic `SELECT ... FOR UPDATE` ordering.
- **Known Scaling Limitation**: `ReconciliationService.generate_candidates` performs $O(N^2)$ pairwise evaluation across cross-source snapshots; blocking/indexing (by GTIN, MPN, SKU, or title tokens) is deferred until catalog size requires it.
- **Evaluation Scoping**: Ground-truth evaluation restricts `snapshots` and `candidate_pairs` to the `source_code`s defined by the ground-truth dataset and reports any missing expected records explicitly, preserving the closed-world assumption within that universe.

## Amendment (Phase 6.2A — Blocked Candidate Generation Alignment)

- The Milestone 2.1 note above regarding $O(N^2)$ pairwise generation is superseded by `domain/reconciliation.py::generate_candidate_proposals`, which implements **lossless blocked candidate generation** across four buckets:
  1. Exact `gtin`
  2. Exact case-insensitive `mpn`
  3. Exact case-insensitive `sku`
  4. Exact prefix-filter over rarest normalized title tokens (guaranteeing zero false negatives at the `>= 0.85` `normalized_title_and_category` threshold)
- `generate_candidate_proposals_bruteforce` is retained solely as the equivalence test oracle (`tests/unit/test_reconciliation_equivalence.py`).
- **Operational Observation:** Literal placeholder values imported cleanly as raw data (for example, `mpn="?"`) can still create large `pending` candidate fan-out buckets (`exact_mpn_and_variant`); filtering low-entropy placeholder strings in matching rules remains a deliberate, separate domain-rule decision rather than silent schema mutation.

## Amendment (Phase 6.2C — Identifier Quality Filters, Intra-Source MPN Multiplicity, and Paginated API)

- `domain/reconciliation.py` now validates identifiers before rule evaluation or canonical merge validation via `is_valid_gtin`, `is_valid_mpn_or_sku`, `normalize_valid_gtin`, `normalize_valid_mpn`, and `normalize_valid_sku` (rejecting punctuation-only values like `?`/`¿`, all-zero codes, invalid GTIN lengths, short `<2`-char tokens, and reserved placeholders like `N/A`, `null`, `sin mpn`, `generico`).
- `generate_candidate_proposals` and `generate_candidate_proposals_bruteforce` compute intra-source MPN multiplicity (`_compute_non_unique_mpn_keys`) over `(source_system_id, mpn.lower(), variant_attributes)`. Whenever an MPN is shared by multiple products within either store (generic model-family or chassis codes), `exact_mpn_and_variant` is suppressed rather than truncating bucket fanout, while corroborated `exact_sku_and_normalized_title` and `normalized_title_and_category` matches are preserved.
- `reconcile-candidates --dry-run` previews creation, update, and `superseded` transitions without mutating rows (`evaluated_pairs=233698, created=0, updated=4300, superseded=75827, preserved_decisions=1` measured against the unchanged development catalog), while preserving all `accepted`, `rejected`, and `superseded` human decisions.
- `GET /api/v1/reconciliation/candidates` pushes status, source-pair, rule, confidence, search query, and pagination filters directly into SQL queries and sets `X-Total-Count`/`X-Limit`/`X-Offset` headers; `GET /api/v1/reconciliation/candidates/page` exposes structured pagination metadata (`items`, `total`, `limit`, `offset`, `has_more`).
