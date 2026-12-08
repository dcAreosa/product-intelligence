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

## 5. Automated WooCommerce/WPML REST Localization (`sync-localization-rest`)

When WooCommerce Multilingual (WCML) is active, `/wp-json/wc/v3/products` exposes authoritative WPML `lang` and `translations` maps directly from `icl_translations` (`WCML\Rest\Wrapper\Products\Products::prepare`). PIP automates localized URL acquisition without SSH, SQL, or manual TSV exports via `sync-localization-rest`:

- **Required source capabilities:** Read-only WooCommerce REST API v3 credentials (`WOO_<STORE>_CONSUMER_KEY` / `SECRET`) on a store running WooCommerce Multilingual exposing `lang` and `translations` on product responses.
- **Acquisition mechanism:** Reads active primary-language (`config.language_code`, not hardcoded to `es`) `source_products` and their persisted `raw_payload.translations` maps, deduplicates target translation post IDs per target language, and fetches exact localized permalinks and statuses in bounded per-language batches (`lang=<target>&wpml_language=<target>&include=<up to 100 IDs>&status=any&_fields=id,slug,permalink,status,lang,translations`). Per-language batching is mandatory because WPML remaps `lang=all&include=...` IDs back to the default language.
- **Validation & provenance:** Verifies returned `id`, returned `lang == target_lang`, reciprocal `translations[primary_lang] == primary_external_id`, non-conflicting primary ownership, and store host rules. Persists via the shared `SqlAlchemyLocalizationSyncRepository` with `wpml_trid=None`, `verification_method="wcml_rest_translations"`, and `provenance="wcml_rest:<primary_lang>:<primary_id>:post:<trans_id>"` (never labeled as a DB snapshot).
- **Complete-snapshot safety & missing IDs:** A missing ID in an HTTP 200 batch response is tracked as `missing_or_unresolved_ids` (never blindly assumed deleted). In `--mode complete`, **any** failed batch, **any** unresolved ID, or **any** conflicting relationship unconditionally aborts (`status="aborted_incomplete"`) with zero DB writes and zero stale-alias deactivation, preserving all previously verified aliases.
- **Publication status semantics:** Only `status="publish"` translations are activated as storefront URL aliases. Non-published translations (`draft`, `private`, `trash`, `auto-draft`) are counted in `unpublished_translations` (strictly distinct from `missing_or_unresolved_ids`), excluded from active storefront aliases, and **never** trigger display-as-translated fallback synthesis.
- **Translation map freshness (catalogue dependency):** `sync-localization-rest` discovers target translation IDs from the `raw_payload.translations` maps persisted during the previous `import-woocommerce` catalogue sync. Complete REST acquisition guarantees complete retrieval of *known* translation IDs, not discovery of newly created upstream translations added after the last catalogue import. Future operational scheduling must run catalogue sync before localization sync to discover newly added translations.
- **Display-as-translated fallback:** Never inferred automatically; only generated when explicitly requested via `--fallback-lang <lang>` for `publish` primary products that have no translation record (published or unpublished) in that language (`verification_method="wcml_rest_display_fallback_configured"`).
- **CLI usage:**
  ```bash
  python -m product_intelligence.cli sync-localization-rest --source zoca --mode partial --sample-limit 25 --dry-run
  python -m product_intelligence.cli sync-localization-rest --source zoca --mode complete --dry-run
  python -m product_intelligence.cli sync-localization-rest --source zoca --mode complete
  ```
- **Retained TSV path:** `sync-localization-snapshot` (requiring authoritative `wpml_trid` values) remains fully supported for stores without WCML REST `translations` maps or where DB-snapshot `trid` provenance is required.
