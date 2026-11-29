# Offline Multi-Store Synthetic Demonstration Setup

PIP includes a deterministic, zero-PII, zero-credential offline demonstration seeder (`product_intelligence.infrastructure.db.demo_seeder.seed_offline_demo_dataset`) so the UI, API contracts, DAM integration checks, and future Phase 7.1 AI evaluations can run without live WooCommerce, Google Ads, GA4, or Search Console access.

## Seeding Commands

> **Warning:** Run `seed-demo` against a fresh local or disposable database (not on top of production client data unless you intentionally want side-by-side synthetic `demo_store_*` sources). Existing non-demo sources (e.g., `zoca_*`, `digalco_*`) are never deleted or overwritten by `seed-demo`, and `APP_ENV=production` refuses seeding unless `--allow-non-dev` is explicitly passed.

```bash
# Via task runner (reads .env):
./scripts/task.sh seed-demo

# Or directly in backend/:
cd backend && uv run python -m product_intelligence.cli seed-demo
```

Re-running `seed-demo` is **idempotent**: it deletes only `demo_*` scoped records (`demo_store_eu`, `demo_store_us`, `demo-gsc-*`, `demo-ga4-*`, `demo-ads-*`) inside one transaction and recreates identical deterministic IDs, slugs, and metrics.

## Seeded Scenarios (`2026-10-19`..`2026-11-22`)

| Domain / Edge Case | Seeded Records | Verified Behavior |
| :--- | :--- | :--- |
| **Multi-store & Currency Isolation** | `demo_store_eu` (`EUR`, hosts `demo-eu.example.com`) vs `demo_store_us` (`USD`, hosts `demo-us.example.com`) | Shared SKU `DEMO-PRO-001` (`9001` EU vs `9501` US) stays strictly isolated per store; cross-store comparisons fail safely |
| **Disambiguated Categories** | `cat-eu-storage-sas` ("Storage") & `cat-eu-storage-nvme` ("Storage") | Category cohort selection distinguishes identical labels by `external_category_id` |
| **WPML URLs + Fallback** | `DEMO-PRO-001` (`es`, `en`, `fr`, `pt-pt` translations + `de` `wpml_display_fallback`) | Product Detail shows verified translations distinct from `wpml_display_fallback` |
| **Valid Complete Channel Performer** | `DEMO-PRO-001` + peer `DEMO-PRO-002` | Clean GSC clicks (`90`), GA4 purchases (`6`, `2,394.00 EUR`), Ads Shopping (`45.00 EUR`), Compare & Same-Category Cohort |
| **Zero-Activity Product** | `DEMO-ZERO-003` (`9003`) | Zero analytics observations remain distinct (`None` / `zero`) rather than conflated with missing SKU |
| **Missing SKU** | `9004` (`sku=None`) | Catalog item stays inspectable while SKU-based GA4/Ads attribution stays cleanly unavailable |
| **Ambiguous Duplicate SKU** | `9005` & `9006` sharing `sku="SSD"` | Marked `ambiguous` with `ambiguous_skus=["SSD"]`; metrics are withheld (`None`) instead of double-counted |
| **Identifier History Conflict** | `9007` (`DEMO-CONFLICT-005`) | Two `source_product_identifier_history` events with `multi_product_collision` audit evidence |
| **Legacy Currency Exclusion** | `9008` (`DEMO-CURR-006`) + `demo-ga4-eu-usd-legacy` (`USD`, `legacy`) | Legacy USD property data never merges into preferred EU EUR (`demo-ga4-eu`) product metrics |
| **Ads Unattributed Residual** | `Demo_EU_Shopping` (`70.00 EUR`) + `Demo_EU_Search_Residual` (`20.00 EUR`) | `/api/v1/ads/summary` reports `campaign=90.000000`, `product=70.000000`, `residual=20.000000`, matched/ambiguous/unmatched ID coverage |
| **Reconciliation Candidate** | `9001` (EU) ↔ `9501` (US) `exact_sku_gtin` (`0.950`) | Visible under `/api/v1/reconciliation/summary` (`pending_candidates=1`) & `/candidates` |

Automated verification lives in [test_demo_fixture_seeding.py](../../backend/tests/integration/test_demo_fixture_seeding.py).
