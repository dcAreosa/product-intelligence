# WooCommerce Connector Architecture & Operations Guide (Milestone 4A)

**Date:** 2026-11-14  
**Scope:** Read-only WooCommerce REST v3 connector for **Spanish-language (`es`) `simple` products only** (`zoca_woocommerce` and `digalco_woocommerce`).

## 1. Narrowed Scope & Explicit Exclusions

### Supported
- WooCommerce `type=simple` (`publish`, `private`, `draft` statuses).
- Default Spanish catalog (`lang=es`, validated via REST `lang` field or WPML directory permalink).
- Core fields: `id` (`external_id` as string), `sku`, `name`, `description`, `short_description`, `categories`, `catalog_visibility`, `status`, `permalink`, `date_modified_gmt`.
- Pricing & stock: `price`, `regular_price`, `sale_price`, `stock_status`, `stock_quantity`, `manage_stock`, `virtual`, `downloadable`.
- Optional identifiers & attributes: `gtin` (`global_unique_id` / `gpf_data.gtin` / meta), `mpn` (`meta_data.mpn`), `dcatalogo_id` (`meta_data.dcatalogo_id`), and non-variation `attributes`.

### Explicitly Excluded (with Rationale)
- **Variable products, individual variations, bundles, grouped, external products:** Excluded to keep the ingestion contract focused on simple catalog items. Unsupported types are **intentionally skipped** and counted with `unsupported_type:<type>` reasons rather than coerced into `simple`.
- **Multilingual WPML ingestion (`en`, `fr`, `it`, `pt-pt`):** Excluded because all 5 WPML languages share `sku`, `stock_status`, `stock_quantity`, and base `price` under one `trid`. Non-Spanish items are skipped with `non_target_language:<lang>`.
- **Market-specific & customer-tier pricing:** `wc-market-pricing-wpml` (Zoca) and `customer_prices` / `ProductVisibility` (Digalco) are frontend/B2B-tier rules not exposed on base `/wc/v3/products` prices.
- **Auto-merging Zoca and Digalco:** Products are strictly isolated by `(source_system_id, external_id)` (`zoca_woocommerce` vs. `digalco_woocommerce`) and never auto-merged on ingestion.

## 2. Architecture (`domain -> application -> infrastructure`)

- **Domain ([`domain/woocommerce.py`](../../backend/src/product_intelligence/domain/woocommerce.py)):**
  - `WooCommerceSourceConfig` (redacts `consumer_key` / `consumer_secret` in `__repr__`), `WooCommerceRestClient` `Protocol`, `WooCommerceSyncResult`.
  - Pure `extract_language_from_product()` and `normalize_woocommerce_simple_product()` returning `(NormalizedProductInput | None, skip_reason, reject_reason)`.
- **Application ([`application/woocommerce_sync.py`](../../backend/src/product_intelligence/application/woocommerce_sync.py)):**
  - `WooCommerceSyncService.sync()` orchestrating `sample` and `complete` modes, pagination completeness verification, duplicate/missing SKU reporting, and atomic batch persistence via `ProductIngestionRepository.import_batch()`.
- **Infrastructure ([`infrastructure/woocommerce/client.py`](../../backend/src/product_intelligence/infrastructure/woocommerce/client.py)):**
  - `HttpxWooCommerceClient` executing `GET`-only requests to `/wp-json/wc/v3/products` with HTTP Basic Auth, configurable timeouts, bounded exponential-backoff retries (`429`, `5xx`, transport/timeout errors), safe handling of missing `X-WP-Total`/`X-WP-TotalPages` headers, and credential redaction.

## 3. Import Modes & Absence Handling

- **Sample Mode (`--mode sample --sample-limit 25`):** Fetches bounded pages until `sample_limit` accepted Spanish simple products are collected. Never marks absent products inactive (`is_active=False`).
- **Complete Mode (`--mode complete`):** Pages through the full `type=simple&wpml_language=es` catalog, verifies `pages_fetched >= X-WP-TotalPages` and `fetched_count >= X-WP-Total` before committing, and deactivates (`is_active=False`) **only** previously active products matching `(source_system_id, product_type='simple', language_code='es')` that were absent from the complete scan. Unsupported types, other languages, and other sources are untouched. Incomplete pagination aborts and records a `failed` `IngestionRunModel` without mutating products.

## 4. Configuration & Safe Import Commands

Set read-only credentials in `.env` (never commit `.env` or real keys):
```bash
WOO_ZOCA_BASE_URL=https://zoca.example.test
WOO_ZOCA_CONSUMER_KEY=ck_...
WOO_ZOCA_CONSUMER_SECRET=cs_...
WOO_DIGALCO_BASE_URL=https://digalco.example.test
WOO_DIGALCO_CONSUMER_KEY=ck_...
WOO_DIGALCO_CONSUMER_SECRET=cs_...
WOO_VERIFY_SSL=true
WOO_TIMEOUT_SECONDS=20.0
WOO_PER_PAGE=50
```

Run bounded sample or complete imports via CLI:
```bash
cd backend
uv run python -m product_intelligence.cli import-woocommerce --source zoca --mode sample --sample-limit 25
uv run python -m product_intelligence.cli import-woocommerce --source digalco --mode complete --per-page 50
```

## 5. GA4 `sku_then_external_id` Readiness & Future Extensions

- **GA4 Strategy (`sku_then_external_id`):** Both stores emit `item_id = SKU ?: post_id` and omit `item_variant`. Imported `SourceProductModel` rows preserve `sku` (normalized, `None` when empty) and exact string `external_id` (`wp_posts.ID`), enabling deterministic `sku` matching with `external_id` fallback for the 2 empty-SKU products on Digalco.
- **Duplicate SKU Handling:** Duplicate SKUs within the same language (`6` pairs on Zoca, `12` on Digalco) are surfaced in `WooCommerceSyncResult.duplicate_skus` and should be flagged as ambiguous during future GA4 attribution rather than silently attributed to an arbitrary product.
- **Future Extensions:** Additional product types (e.g., `bundle`) or incremental `modified_after` watermarks can be added as explicit adapters/schedulers without altering the core `simple`-product pipeline.
