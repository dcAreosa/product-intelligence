# Data Contracts, Attribution Grains & Metric Semantics

Authoritative domain reference for PIP's entities, cross-source attribution boundaries, metric registry, quality dimensions, and known analytical limitations.

## 1. Core Identity & Audit Entities (`infrastructure/db/models.py`)

| Entity / Table | Purpose & Key Guarantees |
| :--- | :--- |
| `source_systems` | Registered stores/sources (`zoca_woocommerce`, `digalco_woocommerce`, plus synthetic demo fixtures). Holds isolated `canonical_hosts` & `local_hosts` (`ADR 0008`). |
| `canonical_products` | Internal platform product identity (`id`, `canonical_slug`, `title`). Retained even when empty after merges so historical audit foreign keys never break (`ADR 0003`). |
| `source_products` | Source-specific catalog snapshot keyed uniquely by `(source_system_id, external_id)`. Links to `canonical_products` via `canonical_product_id`. |
| `source_product_identifier_history` | Append-only audit log of historical `sku`, `gtin`, and `mpn` values when store identifiers change (`ADR 0008`). |
| `source_categories` & `source_product_categories` | Normalized store category hierarchy keyed by `(source_system_id, external_category_id)` avoiding display-name collisions. |
| `match_candidates` & `reconciliation_decisions` | Rule-based cross-source equivalence proposals (`pending` / `accepted` / `rejected` / `superseded`) separated strictly from explicit operator merge/split audit decisions (`ADR 0003`). |
| `source_product_url_aliases` & `localization_sync_runs` | WPML localized URL ownership mapping across languages (`es`, `en`, `fr`, `it`, `pt-pt`) with `url_hash` conflict protection (`ADR 0005`). |
| Fact tables | `gsc_page_daily_facts`, `ga4_item_daily_facts`, `ads_campaign_daily_facts`, `ads_product_daily_facts`. |

---

## 2. Source Attribution Grains & Isolation Rules

Every analytical source operates at a distinct statistical grain. **Never aggregate across incompatible grains, stores, currencies, or properties:**

| Source | Native Grain | Identity Resolution | Timezone & Currency | Strict Prohibitions |
| :--- | :--- | :--- | :--- | :--- |
| **WooCommerce** (`simple`, `lang=es`) | Point-in-time product snapshot | `(source_system_id, external_id)` | Store snapshot timestamps (`UTC`); store base currency (`EUR`) | Never sum `woo_price` or `woo_stock_quantity` across dates or categories (`point_in_time`). Never auto-merge `zoca_woocommerce` and `digalco_woocommerce`. |
| **WPML Localization** | Per-product language map (`trid`) | Normalized path on store `canonical_hosts` | Sync timestamp (`UTC`); language (`es` + translations/fallbacks) | Display-as-translated languages share Spanish canonical content; never invent independent localized commercial copy or reassign colliding URLs silently. |
| **Google Search Console (GSC)** | `(property_id, report_date, normalized_page_url, search_type)` | `build_gsc_lookup_index` across canonical URL + `source_product_url_aliases` (ambiguous URLs unresolved) | Google Pacific (`America/Los_Angeles` / PT dates); counts/position only | Organic clicks never prove GA4 purchase causation. Aggregating `gsc_ctr` across rows must use ratio-of-sums; `gsc_avg_position` must be impression-weighted (`SUM(pos*impr)/SUM(impr)`). |
| **Google Analytics 4 (GA4)** | `(property_id, report_definition, report_date, item_id, normalized_item_variant, currency_code)` | Derived at query time (`resolve_ga4_item_identity`, `sku` then `external_id`; `ADR 0004`) | Property timezone (`Europe/Madrid`); strict single currency (`EUR`); complete snapshot replacement | Never store `canonical_product_id` on `ga4_item_daily_facts`. Never divide `ga4_items_purchased` by `ga4_items_viewed` or `gsc_clicks` for visitor conversion rates. Never mix preferred `zoca-ga4` (`100000010`) with legacy `zoca-es` (`100000020`). |
| **Google Ads** | Account/campaign daily vs Shopping `ads_product_daily_facts` (offer/SKU daily) | `resolve_ads_product_sku` exact normalized SKU within store; unresolved/ambiguous SKUs flagged | Account timezone (`Europe/Madrid`); cost stored in micros -> exact `Decimal`; single currency | Residual campaign spend (Search, non-product assets) must **not** be forced onto individual SKUs. Shopping DDA conversions/conversion value must **not** be summed with GA4 item revenue or treated as settled net revenue. |

---

## 3. Authoritative Metric Registry (`METRIC_REGISTRY`)

Defined strictly in `backend/src/product_intelligence/domain/comparison.py` (19 metrics total):

- **WooCommerce (`point_in_time`):** `woo_price` (`currency`), `woo_stock_status` (`enum`), `woo_stock_quantity` (`units`, null unless `manage_stock=true`).
- **GSC:** `gsc_clicks` (`count`, `additive`), `gsc_impressions` (`count`, `additive`), `gsc_ctr` (`ratio`: `gsc_clicks / gsc_impressions`), `gsc_avg_position` (`weighted_average`, weight `gsc_impressions`).
- **GA4:** `ga4_items_viewed`, `ga4_items_added_to_cart`, `ga4_items_purchased` (`count`, `additive`), `ga4_item_revenue` (`currency`, `additive`).
- **Google Ads (Shopping):** `ads_impressions`, `ads_clicks` (`count`, `additive`), `ads_cost` (`currency`, `additive`), `ads_conversions` (`decimal_count`, `additive`), `ads_conversion_value` (`currency`, `additive`), `ads_ctr` (`ratio`: `ads_clicks / ads_impressions`), `ads_cpc` (`ratio`: `ads_cost / ads_clicks`), `ads_roas` (`ratio`: `ads_conversion_value / ads_cost`).

### Numeric Precision & API Wire Serialization
- Backend currency/ratio computations use exact `Decimal` (micros converted deterministically via `micros_to_currency_decimal` in `domain/ads.py`).
- FastAPI serializes `Decimal` values as **strings** (e.g. `"495.203730"`) to avoid IEEE-754 float drift (`docs/engineering/api-contracts-and-compatibility.md`).

---

## 4. Validity States, Coverage & Quality Metadata

Every normalized metric returned by AI tools (`domain/ai_analyst.py::AiMetricValue`) preserves two **strictly independent** dimensions:

1. **Metric Validity Status (`AiMetricStatus`):**
   - `observed`: non-null value > 0 (or non-zero enum/price).
   - `observed_zero`: verified zero (`0` / `0.00`) on an instrumented, unambiguous source within coverage.
   - `not_observed`: `null` (no rows in window / unmanaged stock; **never** coerced to `0`).
   - `ambiguous_identity`: `null` withheld due to duplicate SKUs (e.g., `SSD480SATA25`) or colliding URLs.
   - `withheld`: `null` withheld due to missing purchase instrumentation (`zoca-es`) or currency mismatch (`currency_compatible=False`).
   - `incompatible`: `null` when metric comparison/derivation violates grain or scope compatibility.
   - `insufficient_evidence`: `null` when denominator is `0`, cohort observed size `< MIN_BENCHMARK_OBSERVED_SIZE` (`3`), or comparison window lacks comparability.

2. **Window Coverage Status (`AiCoverageStatus`):**
   - `complete`: full requested inclusive days covered (`covered_days >= requested_days`).
   - `partial`: subset of requested days covered (`0 < covered_days < requested_days`).
   - `outside_coverage`: `0` covered days in the requested window.

3. **Multi-Dimensional Quality (`AnalyticalQualityMetadata` in `domain/quality.py`):**
   Every unified explorer, detail, comparison, and AI response attaches explicit `freshness`, `completeness`, `identity_coverage`, `ambiguous_identities_present`, `ga4_purchase_tracking_observed`, `currency_compatible`, `grain_limitations`, and `warnings` instead of an opaque scalar score (`ADR 0005`).

---

## 5. Documented Known Limitations

1. **Duplicate SKUs in Live Catalogs:** Store listings sharing a SKU within the same language (e.g., `SSD480SATA25`) are surfaced explicitly as `ambiguous_identity` / `observations_unmatched` rather than guessed.
2. **Legacy GA4 Purchase Gap:** `zoca-es` (`100000020`) lacks purchase/revenue tracking (`ga4_purchase_tracking_observed=false`), withholding `ga4_items_purchased` and `ga4_item_revenue` as `withheld`/`null`.
3. **Catalog Snapshot vs. Behavioral Freshness:** Point-in-time WooCommerce prices/stock reflect the last catalog scan (`catalog_last_import_at`), flagged via `is_historical_commercial_context` when comparing newer GA4/GSC/Ads windows.
4. **Google Ads Cost Discrepancy & Residual Spend:** Shopping product feed spend typically differs from total account/campaign spend (Search/non-product assets); residuals remain visible at channel/campaign level only.
5. **WooCommerce Orders Not Yet Integrated:** Order-level revenue, refunds, shipping, and margin remain outside PIP's implemented dataset (planned future extension only).
