# WooCommerce to Product Intelligence Field Mapping & Gap Analysis

**Date:** 2026-11-14  
**Target Models Inspected:**
- `backend/src/product_intelligence/domain/products.py` (`NormalizedProductInput`, `ProductType`, `ProductStatus`, `StockStatus`, `compute_product_content_hash`)
- `backend/src/product_intelligence/infrastructure/db/models.py` (`SourceProductModel`)

## 1. Field-by-Field Mapping

| WooCommerce `/wc/v3/products` Field | Observed Type / Example | Target `SourceProductModel` Field | Transformation & Edge-Case Rules |
| :--- | :--- | :--- | :--- |
| `id` | `int` (`12021`, `159754`) | `external_id` (`String(128)`) | Convert to `str(id)`. **Note:** WPML creates distinct `id` per language translation. |
| `sku` | `str` (`"A7E32AA"`, `""`) | `sku` (`String(128)`, nullable) | `normalize_sku()` trims and maps `""` -> `None`. 2 products on Digalco have `""`. |
| `global_unique_id` | `str` (`""`) | `gtin` (`String(64)`, nullable) | Empty on all inspected samples; also check `gpf_data.gtin` if populated later. |
| `meta_data[key="mpn"].value` | `str` (6,444 Zoca / 7,389 Digalco) | `mpn` (`String(128)`, nullable) | Extract from `meta_data` array (`key == "mpn"`), fallback to `gpf_data.mpn`. |
| `name` | `str` | `title` (`String(255)`) | Trim whitespace; truncate or widen column if WooCommerce titles exceed 255 chars. |
| `status` | `"publish"`, `"private"`, `"draft"` | `status` (`String(32)`) | Direct match to `ProductStatus` (`publish`, `draft`, `private`, `archived`). |
| `type` | `"simple"`, `"bundle"` | `product_type` (`String(32)`) | **GAP:** `"bundle"` is not in `ProductType` (`simple`, `variable`, `variation`, `grouped`, `external`). |
| `price` / `regular_price` | `str` (`"40.0000"`, `"0"`) | `price_amount` (`Numeric(12, 2)`, nullable) | Parse `Decimal(price)` if non-empty, else `None` (6 Digalco products have empty `_price`). Bundles priced individually have `"0"`. |
| Store option `woocommerce_currency` | `"EUR"` | `currency` (`String(3)`) | Injected from store config (`EUR`), as `/wc/v3/products` product objects do not carry per-item currency. |
| `stock_status` | `"instock"`, `"outofstock"` | `stock_status` (`String(32)`) | Direct match to `StockStatus` (`instock`, `outofstock`, `onbackorder`). |
| `categories[0].name` (or deepest) | `list[{id, name, slug}]` | `category_name` (`String(128)`, nullable) | Pick leaf/primary category (e.g., `rank_math_primary_product_cat` or last/first category); `[]` on some bundles -> `None`. |
| `permalink` | `str` (URL) | `permalink` (`String(512)`, nullable) | Direct string; ensure <= 512 chars. |
| `parent_id` | `int` (`0`) | `parent_external_id` (`String(128)`, nullable) | `None` when `0` (no `product_variation` rows exist in either store). |
| `attributes` | `list[{id, name, slug, variation, options}]` | `variant_attributes` (`JSON`, nullable) | All observed attributes have `variation: false` (technical specs like `pa_ram_size`, `pa_condition`, `pa_grade`). Do **not** treat non-variation spec attributes as `variant_attributes` for reconciliation; store in `raw_payload` or dedicated spec fields. |
| Full JSON object | `dict` | `raw_payload` (`JSON`) | Exclude noisy SEO/GSC blobs (`_dgw_gsc_data`, `gpf_data` if all-null) or use `exclude_meta` if needed to keep payload compact. |

## 2. Confirmed Compatibility Gaps & Required Schema/Domain Extensions

1. **`ProductType` missing `"bundle"` (`HIGH`)**:
   - `domain/products.py` restricts `ProductType` to `Literal["simple", "variable", "variation", "grouped", "external"]`.
   - Both Zoca (6) and Digalco (35) have active `bundle` products.
   - **Action:** Add `"bundle"` to `ProductType` (and any DB check constraints if present) before live WooCommerce ingestion.
2. **WPML Language & Translation Group (`trid`) not modeled (`HIGH`)**:
   - `SourceProductModel` is keyed by `(source_system_id, external_id)` with no `language_code` or `translation_group_id` (`trid`).
   - Ingesting 5 WPML translations per product as separate `SourceProductModel` rows without language awareness would pollute `source_products` with 5x rows per SKU and distort canonical counts/reconciliation.
   - **Action:** Decide ingestion scope (canonical `es` only vs multi-language with `language_code` + `translation_group_id`). See `wpml-product-identity.md`.
3. **Shop/Channel Commercial Context (`B2C` vs `B2B`, Tax Display, Market Pricing) (`MEDIUM`)**:
   - Zoca displays prices tax-inclusive (`woocommerce_tax_display_shop = 'incl'`), Digalco tax-exclusive (`'excl'`), while both store `woocommerce_prices_include_tax = 'no'` (so REST `price` is tax-exclusive on both!).
   - Zoca's `wc-market-pricing-wpml` applies frontend-only market overrides (`pt-pt`, `fr`, `it`, `en`) that `/wc/v3/products` does not reflect.
   - Digalco's `ProductVisibility` hides SKUs per country/customer tier on frontend archives, while REST returns them as `publish`.
4. **Upstream ERP Identifier (`dcatalogo_id`) & Brand (`MEDIUM`)**:
   - `dcatalogo_id` is populated on 15,680/15,697 Zoca products and 17,164/17,208 Digalco products. Adding `erp_id` or extracting `dcatalogo_id` + `brands[0].name` would significantly strengthen cross-store Zoca <-> Digalco reconciliation.
5. **Price Precision (`LOW`)**:
   - WooCommerce returns 4 decimals (`"40.0000"`); `SourceProductModel.price_amount` is `Numeric(12, 2)`. Acceptable for EUR B2C/B2B unit prices observed, but document rounding to 2dp.
6. **Duplicate Brand Terms (`LOW`)**:
   - Observed on Digalco PID `159754` (`brands` contained two `"Matrox"` entries with IDs `3922` and `3923`). Deduplicate by normalized name/slug when extracting brand.
