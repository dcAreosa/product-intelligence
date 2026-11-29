# WPML Product Identity & Translation Semantics: Zoca & Digalco

**Date:** 2026-11-14  
**WPML Versions:** Zoca (`sitepress-multilingual-cms` 4.9.4, `woocommerce-multilingual` 5.5.5); Digalco (`5.1.0` / `5.6.2`).

## 1. Configured Languages & URL Structure

Both stores share the exact same WPML language configuration (`icl_sitepress_settings`):
- **Default Language:** `es` (`es_ES`)
- **Active Secondary Languages:** `en` (`en_US`), `fr` (`fr_FR`), `it` (`it_IT`), `pt-pt` (`pt_PT`)
- **Language Negotiation (`language_negotiation_type = 1`):** Directory-based (`/` for `es`, `/en/`, `/fr/`, `/it/`, `/pt-pt/`).

## 2. Translation Coverage in Database (`icl_translations`)

Non-trashed `post_product` counts by `language_code`:

| Language | `zoca-local` | `digalco-local` |
| :--- | ---: | ---: |
| `es` (default) | `4,401` | `3,382` |
| `fr` | `4,399` | `3,455` |
| `pt-pt` | `4,399` | `3,455` |
| `it` | `1,250` | `3,455` |
| `en` | `1,233` | `3,456` |
| **Total (`post_product`)** | **`15,682`** | **`17,203`** |

*(Note: `post_product_variation` count is `0` on both sites.)*

## 3. Translation Group Semantics (`trid`)

Inspecting multi-language `trid` groups (e.g., Zoca `trid = 3078`, Digalco `trid = 47340`, `47349`, `47357`) established:
1. **Separate WordPress Post IDs (`ID`) per language:** Every translation has its own `wp_posts.ID`, localized `post_name` (slug), localized `name`, and localized `permalink`.
2. **Shared Physical & Commercial Identity:** Across all 5 languages in a `trid` group:
   - `sku` is **identical** (e.g., `A7E32AA`, `HD320STA-72`).
   - `price` and `regular_price` in `wp_postmeta` are **identical** (`_wcml_custom_prices_status = 0` on inspected samples; Zoca applies market overrides separately at frontend runtime via `wc-market-pricing-wpml`).
   - `stock_status` and `stock_quantity` are **synchronized** across translations.
   - `_icl_lang_duplicate_of` was empty (`""`), meaning translations are independent translated posts linked by `trid`, not WPML-locked duplicates.
3. **REST API Filtering Caveats:**
   - `/wc/v3/products` accepts `wpml_language`, **but** on Zoca `wpml_language=en` returned `X-WP-Total: 4401` (matching `es` rather than `1,233`), meaning WPML fallback/display-as-translated returns untranslated `es` posts when querying secondary languages.
   - `wpml_language=all` omitted `X-WP-Total` on both sites (`X-WP-Total: none`).
   - Standard `/wc/v3/products` responses do **not** include `trid` or `language_code` fields by default (unlike Polylang or custom REST fields).

## 4. Recommended Identity Model for Product Intelligence

- **Primary Catalog Ingestion Language (`es`):** Because `es` is the default language and `sku`, `mpn`, `dcatalogo_id`, `stock_status`, `stock_quantity`, and base `price` are synchronized across translations, **ingest the default language (`es`) as the primary `SourceProduct` per store** (filtering out fallback items if needed, or checking `permalink`/language).
- **Handling Language-Specific Permalinks & Digalco `en > es` delta:** Digalco has `3,456` `en` products vs `3,382` `es` products (~74 products exist in `en`/`fr`/`it`/`pt-pt` without an `es` post, such as `160163`). If full catalog coverage is required, ingest `es` first and optionally ingest `trid`s missing an `es` member (or add a lightweight WPML REST field exposing `wpml_trid` and `wpml_lang`).
- **Never treat WPML translations as separate canonical products:** All translations under one `trid` represent the **same physical product** and share the same GA4 `item_id` (when SKU is present).
