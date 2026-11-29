# ADR 0002: Canonical vs. Source-Specific Product Identity & Ingestion Atomicity

- **Status:** Accepted
- **Date:** 2026-11-14

## Context

In ecommerce and marketing intelligence, a single real-world product may appear across multiple WooCommerce stores, translated catalogs, GA4 item dimensions, and Google Ads feeds. Relying on `sku` as a global primary key breaks when stores reuse SKUs, variations share parent SKUs, or draft/digital items lack SKUs.

## Decisions

### 1. Separate `canonical_products` from `source_products`
- `source_products` stores the normalized state and raw JSON provenance from a specific `source_systems` entry, keyed uniquely by `(source_system_id, external_id)`.
- `canonical_products` holds the platform's internal product identity (`id`, `canonical_slug`, `title`), referenced by `source_products.canonical_product_id`.
- In Milestone 1, each newly seen `SourceProduct` provisions a `CanonicalProduct` automatically. Future reconciliation milestones can merge/link multiple `SourceProduct` rows to a shared `CanonicalProduct` without rewriting ingestion tables.

### 2. Batch Validation + Transactional Upsert with Failure Provenance
- The entire fixture is parsed and validated (including duplicate `(source_system, external_id)` detection) **before** mutating `source_products`.
- All product upserts for a run execute in a single database transaction. If an unexpected database error occurs mid-batch, the product transaction rolls back completely, and a separate short transaction records `status="failed"` on `ingestion_runs`.

## Consequences
- Reimports are idempotent via `(source_system_id, external_id)` lookup and `content_hash` comparison.
- Failed imports never leave partial/inconsistent product catalogs while still preserving an auditable failure record.
