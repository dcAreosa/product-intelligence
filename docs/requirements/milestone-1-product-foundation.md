# Milestone 1: Product Data Foundation — Requirements & Domain Design

## 1. Purpose & Context
Establish the initial source-aware product data foundation for the Product Intelligence Platform: synthetic WooCommerce-style fixture ingestion, normalization, PostgreSQL persistence with provenance, idempotent reimports with change detection, a typed paginated read API, and a React product-browsing UI.

> **Academic vs. Design Scope Note**: The overarching master's project goal (integrating ecommerce product data with marketing analytics and future AI/reconciliation) is a confirmed project objective. Specific Milestone 1 schema details, fixture formats, and UI layout choices below are **design decisions** for this vertical slice.

## 2. Use Cases & Acceptance Criteria

| ID | Use Case | Acceptance Criteria |
| :--- | :--- | :--- |
| **UC-1** | **Import synthetic product fixture (CLI)** | Running the local CLI importer reads a JSON fixture, validates/normalizes all records, persists `source_systems`, `canonical_products`, `source_products`, and `ingestion_runs` in PostgreSQL, and prints a deterministic summary (`total`, `created`, `updated`, `unchanged`). |
| **UC-2** | **Idempotent reimport & change detection** | Reimporting the exact same fixture produces `created=0, updated=0, unchanged=N` and creates no duplicate rows. Modifying a normalized field (e.g., `price_amount`, `title`, `stock_status`, `sku`) updates the existing `source_products` row (`updated=1`) and preserves `first_seen_at` while updating `last_seen_at` and `last_imported_run_id`. |
| **UC-3** | **Validation & atomic failure handling** | Invalid records (missing `external_id`/`title`, negative price, invalid status/currency) or duplicate `(source_system, external_id)` within the same fixture fail validation before mutating `source_products`. A failed run rolls back product writes cleanly and records a `failed` `ingestion_runs` entry with a safe error summary. |
| **UC-4** | **Browse, search, filter & paginate products (API + UI)** | `GET /api/v1/products` supports validated `page`, `page_size`, `q` (search by title/SKU/external ID), `status`, `source_code`, and `stock_status` with deterministic ordering (`canonical_product_id` / `id` tie-breaker). The React UI displays loading, empty, error, and populated states, source/last-import provenance, and keyboard-accessible controls. |

## 3. Domain Concepts & Product Identity Rules

- **`SourceSystem`**: Represents an external data source (e.g., `code="woocommerce_demo"`, `source_type="woocommerce"`, `name="Demo WooCommerce Store"`).
- **`CanonicalProduct`**: Internal platform identity used for future cross-source reconciliation (`id`, `canonical_slug`, `title`, `created_at`, `updated_at`).
- **`SourceProduct`**: Source-specific product snapshot linked to `SourceSystem` and `CanonicalProduct`.
  - **Primary Identity Rule**: Uniquely identified by `(source_system_id, external_id)`.
  - **Non-Unique SKU Rule**: `sku` is **never** assumed globally unique (different stores, product variations, or translations may share or omit SKUs). `sku` is nullable and indexed for search only.
  - **Change Detection**: A deterministic SHA-256 `content_hash` computed over normalized product attributes detects meaningful changes on reimport without false-positive updates.
- **`IngestionRun`**: Provenance record for every import attempt (`source_system_id`, `fixture_name`, `status` [`running`/`succeeded`/`failed`], counts, `error_summary`, `started_at`, `finished_at`).

## 4. Data-Quality & Validation Expectations
- `external_id`: required, trimmed non-empty string (`<= 128` chars).
- `title`: required, trimmed non-empty string (`<= 255` chars).
- `sku`: optional, trimmed string (`<= 128` chars; empty string normalized to `None`).
- `status`: `publish | draft | private | archived`.
- `product_type`: `simple | variable | variation | grouped | external`.
- `price_amount`: optional `Decimal` `>= 0` quantized to 2 decimal places (or `None`).
- `currency`: 3-letter uppercase ISO-4217 code (e.g., `EUR`, `USD`).
- `stock_status`: `instock | outofstock | onbackorder`.

## 5. Security Boundaries & Exclusions
- **No unauthenticated import endpoint**: Ingestion is exposed only via local CLI (`uv run python -m product_intelligence.cli import-fixture ...` / `./scripts/task.sh import-fixture`).
- **Local-only development**: No authentication is implemented yet; services bind to `127.0.0.1` and must **not** be deployed publicly in this state.
- **Safe persistence & logging**: Parameterized SQLAlchemy 2.x queries only; Pydantic v2 validation at fixture/CLI and HTTP boundaries; no credentials or PII in logs.
- **Explicit Exclusions**: Live WooCommerce API/auth, GA4, Google Ads, Search Console, local LLMs/Ollama, background queues/workers, and cross-source fuzzy matching.

## 6. Nonfunctional Requirements & Measurable Evaluation Properties
- **Ingestion correctness**: 100% of valid fixture records persisted with exact normalized values; 100% of invalid/duplicate batches rejected.
- **Idempotency**: Repeated import of an unchanged fixture yields `0` creates, `0` updates, and identical row counts.
- **Deterministic pagination**: Stable sort order (`title ASC, id ASC`) prevents duplicate or skipped items across pages.
- **Failure atomicity**: Product table state is unchanged on batch validation or DB failure, with failure provenance recorded in `ingestion_runs`.
