# ADR 0008: Identifier History, SKU Normalization Policies, and Per-Store Host Configuration

- **Status:** Accepted (Phase 6.2C)
- **Date:** 2026-11-25

## Context

Following the Phase 6.2B analytical repository consolidation, the pre-Phase 7.1 independent audit identified three structural identity and configuration risks:

1. **In-place mutation of historical product identifiers:** `source_products.sku`, `gtin`, `mpn`, and `is_active` were overwritten in place during WooCommerce re-imports. An administrative SKU reassignment, swap between two products, or post-deletion SKU reuse could silently re-attribute historical GA4 or Google Ads observations to the wrong product, without an audit trail.
2. **Implicit case-normalization coupling:** Google Ads (`normalize_ads_sku`) uppercases Shopping `product_item_id` values to bridge Merchant Center casing differences, whereas WooCommerce (`normalize_sku`) and GA4 (`item_id`) preserve exact trimmed strings. This difference was undocumented and untested against intra-store case collisions (`Abc-1` vs. `abc-1`).
3. **Hardcoded store host and WPML assumptions:** `catalog_reader.py` hardcoded `{"zoca.es", "www.zoca.es", "zoca-local.ddev.site"}` when normalizing `source_products.permalink` values; WPML URL prefix maps were duplicated in `application/localization_sync.py`, `application/gsc_sync.py`, and `domain/gsc.py`; and generic CLI sync flags defaulted to Zoca URLs/hosts.

## Decisions

### 1. Append-Only Identifier History (`source_product_identifier_history`)

Alembic migration `0013_id_hist_and_hosts` introduces `source_product_identifier_history`:

- Records immutable rows keyed by `(source_system_id, source_product_id)` with `external_id`, `sku`, `gtin`, `mpn`, `is_active`, `change_kind` (`initial`, `sku_changed`, `sku_cleared`, `case_changed`, `reactivated`, `deactivated`, `gtin_mpn_changed`), `conflict_status` (`none`, `reassignment_conflict`, `multi_product_collision`, `sku_swap`), `conflict_details` JSON, `ingestion_run_id`, and `observed_at`.
- Backfills one `'initial'` row idempotently per pre-existing `source_products` row using observed metadata (`COALESCE(first_seen_at, NOW())`), deliberately **not** fabricating retrospective `[valid_from, valid_to)` bounds.
- `SqlAlchemyProductIngestionRepository.import_batch` inspects transitions under the per-source advisory lock (`pg_advisory_xact_lock(1, source_system_id)`), detects intra-batch swaps, active collisions, post-deletion reuses, blanking, case changes, and complete-scope deactivations, and surfaces counts via `IngestionSummary.identifier_conflicts`.
- `infrastructure/db/catalog_lookups.py` (`load_ga4_catalog_candidates` and `load_ads_catalog_candidates`) unions active `source_products` with `source_product_identifier_history` claimants. Whenever two or more distinct `source_product_id`s hold or previously held a SKU within eligible sources (swaps or post-deletion reuse), `resolve_ga4_item_identity` and `resolve_ads_product_sku` deterministically return `ambiguous`, withholding attribution instead of silently reassigning historical metrics. Unreused single-product changes preserve historical attribution for the sole owner.

### 2. Explicit Source-Scoped `SkuNormalizationPolicy`

`domain/products.py` defines `SkuNormalizationPolicy = Literal["exact_trimmed", "upper_trimmed"]` and `normalize_sku_with_policy(...)`:

- **WooCommerce ingestion & GA4 (`exact_trimmed` default):** Preserves original trimmed SKU case and prevents merging case-distinct SKUs.
- **Google Ads (`upper_trimmed` default):** Scoped strictly to `AdsAccountConfig.eligible_source_codes` and flags any intra-source case collision (`Abc-1` vs. `abc-1`) as `ambiguous`.

### 3. Store-Configured Hosts & Centralized WPML Prefixes

- `source_systems` gains `canonical_hosts` and `local_hosts` JSON columns (`0013_id_hist_and_hosts`), populated cleanly from registered GSC properties and store ingestion descriptors (`SourceDescriptor`, `WooCommerceSyncService`).
- `SqlAlchemyCatalogIntelligenceReader.get_product_detail` resolves permitted permalink hostnames exclusively from the selected store's `source_systems.{canonical_hosts,local_hosts}` and eligible `gsc_properties.{canonical_hosts,snapshot_hosts}`, rejecting cross-store or unconfigured hosts rather than falling back to Zoca hosts.
- `domain/localization.py` defines `DEFAULT_WPML_PRODUCT_PREFIXES` and `DEFAULT_LOCALIZED_PRODUCT_PATH_PREFIXES`, reused cleanly by `domain/gsc.py`, `application/localization_sync.py`, and `application/gsc_sync.py` with optional per-call overrides. Store-agnostic CLI import/sync subcommands (`import-gsc-wpml-aliases`, `sync-localization-snapshot`) require explicit `--base-url` and `--allowed-host` arguments.

## Consequences

- Historical analytical facts are protected against silent re-attribution across WooCommerce SKU changes, swaps, and post-deletion reuse without fabricating temporal validity windows.
- Adding a new store requires no Zoca-specific code changes or host exceptions.
- Full multi-store host configuration remains incremental; future live WooCommerce refreshes benefit automatically from identifier history conflict reporting.
