# Milestone 2: Multi-Source Product Identity, Reconciliation & Observability

## 1. Canonical Identity Semantics

The platform distinguishes four levels of product representation:

1. **Product Family / Model** (`product_type="variable"`): A configurable parent listing (e.g., *Aether ANC Studio Headphones*) that groups multiple purchasable variants. It is **not** equivalent to an individual variant.
2. **Specific Configuration / Variant** (`product_type="variation"` or `"simple"` with `variant_attributes`): A concrete purchasable configuration (e.g., `{"color": "black"}` vs `{"color": "silver"}`). Two variants of the same family with different attributes represent **distinct** canonical products in this milestone.
3. **Source-Specific Catalog Listing** (`source_products`): A store- or channel-specific snapshot uniquely keyed by `(source_system_id, external_id)`. Mutable display fields (`title`, `price_amount`, `sku`) belong to the source listing and may differ across stores.
4. **Canonical Product** (`canonical_products`): A stable, source-independent internal identity (`id`, `canonical_slug`, `title`). Established canonical links (`source_products.canonical_product_id`) are **preserved across subsequent source reimports** and are never silently reset or overwritten when a single source updates its title.

### Handling Uncertain or Incomplete Identity Information
- `sku` is **non-unique** and optional; two different products sharing a SKU must not be merged automatically.
- Missing `gtin`, `mpn`, or `sku` does not block ingestion; products without cross-source matches remain on their own `canonical_products` row until a deterministic rule proposes a candidate and an operator confirms it.

## 2. Deterministic Reconciliation Rules

Candidate generation evaluates cross-source pairs `(left, right)` (`left.source_system_id != right.source_system_id`, `left.id < right.id`).

### Conflict Guards (Disqualifiers)
A pair is **never** proposed if any of the following hold:
- One record is `variable` (family) and the other is `variation` (variant).
- Both define `variant_attributes` and the normalized attribute maps differ.
- Both define `gtin` and `left.gtin != right.gtin`.
- The pair was previously explicitly `rejected`.

### Matching Rules
1. **`exact_gtin`** (`0.980`): Matching non-null `gtin` and no variant conflict.
2. **`exact_mpn_and_variant`** (`0.930`): Matching non-null `mpn`, compatible `product_type`, and matching `variant_attributes`.
3. **`exact_sku_and_normalized_title`** (`0.880`): Matching non-null `sku` **and** normalized title token Jaccard similarity `>= 0.60` (prevents SKU collision false positives).
4. **`normalized_title_and_category`** (`0.780`): Normalized title token Jaccard similarity `>= 0.85`, compatible `product_type` and `variant_attributes`, and matching `category_name` when both are present.

## 3. Failure Handling & Observability Limitations
- Product batch upserts execute in a single atomic transaction serialized per `source_system_id` via `pg_advisory_xact_lock`.
- If validation or DB persistence fails, product writes roll back and a `failed` `ingestion_runs` row is recorded in a separate transaction.
- **Limitation**: If PostgreSQL itself is unreachable, `record_failed_run` cannot persist a failure row; in that case, the failure is logged via structured logging and surfaced to the CLI caller with a non-zero exit code.

## 4. Evaluation Methodology & Limitations
- Evaluation compares both **proposed candidates** (`pending`/`accepted`) and **confirmed links** against an independent ground-truth fixture (`backend/fixtures/reconciliation_ground_truth.json`) using Precision, Recall, and F1.
- **Known limitations of deterministic matching**: Heavily translated titles without shared GTIN/MPN/SKU will yield false negatives; typos in GTINs or missing variant attributes on identically named variants can cause false positives, which is why human confirmation via CLI is required before merging canonical links.
