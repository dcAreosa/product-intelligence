# Changelog

All notable public application changes to **Product Intelligence Platform (PIP)** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
Historical MVP baseline `v0.1.0-mvp` is preserved as the initial public release.

## [0.2.0] - Unreleased (Release Candidate)

Complete set of accepted public application improvements since `v0.1.0-mvp` (incorporating PR `#1` CI/workflow stabilization and the Product Imagery Phase 1 & Phase 2 workstreams).

### Added

- **Product imagery pipeline & data model (Migration `0014_product_images`):**
  - Added nullable primary image metadata columns on `source_products` (`primary_image_url`, `primary_thumbnail_url`, `primary_image_alt`, `primary_image_external_id`) and optional `media_delivery_host` on `source_systems`.
  - Added WooCommerce primary image extraction and normalization during catalog ingestion, preserving original URLs in `raw_payload` and decoupling delivery-host rewrites from content-change detection via `media_identity_fingerprint`.
  - Added idempotent offline CLI command `backfill-product-images` (`--dry-run`, `--source-code`, `--batch-size`) to populate primary image columns from existing `raw_payload` snapshots without contacting external storefronts.
- **Product imagery across analytical workspaces:**
  - Added reusable `<ProductThumbnail />` component (`loading="lazy"`, `decoding="async"`, `referrerPolicy="no-referrer"`, neutral `Package` placeholder fallback on missing or broken assets).
  - Added `40×40 px` thumbnails in Products Explorer (`SelectedStoreProductsTable` and `AllStoresCatalogTable`) and `CompareProductPicker` rows.
  - Added `64×64 px` column header thumbnails in `ProductComparisonPanel` (strictly requesting `primary_thumbnail_url`).
  - Added `128×128 px` (desktop) / `72×72 px` (mobile) primary imagery in `ProductDetailPage` with an optional keyboard-accessible enlargement `<Modal>` that requests full-size `primary_image_url` strictly on demand when opened (zero eager full-size fetch on page load, neutral broken-image fallback, and no modal affordance when `primary_image_url` is absent).
  - Added independent `52×52 px` Left/Right thumbnails in `StewardshipPage` reconciliation candidate cards alongside a contextual non-equivalence note clarifying that identical photographs do not establish SKU equivalence.
- **Offline synthetic media assets:**
  - Added local SVG product image and thumbnail fixtures under `frontend/public/demo-media/` and wired them into `seed-demo` so offline demonstrations work without external network access.
- **Additive OpenAPI v1 read-model fields:**
  - Extended product list, product detail, comparison (`ComparedProductEntryResponse`), and reconciliation candidate (`MatchCandidateResponse`) schemas with additive nullable primary image/thumbnail fields (zero breaking changes; API namespace remains `/api/v1`).

### Improved

- **Deployment & Content Security Policy (CSP):**
  - Replaced hardcoded Nginx `img-src` rules with `frontend/nginx.conf.template` and fail-closed startup validation (`frontend/docker-entrypoint-validate-csp.sh`) driven by `FRONTEND_CSP_IMG_ORIGINS` (defaulting to `'self' data:`).
  - Updated `docker-compose.yml`, `frontend/Dockerfile`, `.env.example`, and `docs/engineering/deployment-security.md` with explicit media-origin configuration guidance.
- **CI stability & contributor governance (PR `#1`):**
  - Isolated production password validation tests from local `.env` state, aligned `pyproject.toml` test/pyright configuration, added documentation integrity checks, and standardized contributor workflow docs and PR template.

### Fixed

- **Multi-store category filter crash:** Fixed `PipAppShell` to always fetch store-scoped `/api/v1/intelligence/context?source_code=...` when multiple catalog sources exist, preventing Mantine `<Select>` duplicate option errors when two stores share a fallback category name ID.

### Upgrade & Migration Notes (from `v0.1.0-mvp`)

1. **Back up your PostgreSQL database before migrating (recommended for any non-disposable database):**
   ```bash
   ./scripts/pg_backup.sh
   ```
2. **Apply database migration `0014_product_images`:**
   ```bash
   # Docker Compose (--profile full)
   docker compose --profile full run --rm migrate

   # Local hybrid development
   cd backend && uv run alembic upgrade head
   ```
3. **Optional — Configure explicit `media_delivery_host` per store (if rewriting local/mirror media URLs to an approved storefront host):**
   ```bash
   cd backend
   uv run python -m product_intelligence.cli configure-source-hosts \
     --source-code <source_code> \
     --media-delivery-host <store.example.com>
   ```
4. **Optional — Populate imagery for existing imported WooCommerce catalogs (offline, no external API calls):**
   ```bash
   cd backend
   # Preview changes without writing (--source-code defaults to 'all'; --batch-size defaults to 500)
   uv run python -m product_intelligence.cli backfill-product-images --source-code all --dry-run

   # Apply idempotent backfill from persisted raw_payload snapshots
   uv run python -m product_intelligence.cli backfill-product-images --source-code all
   ```
5. **Optional — Allow remote storefront image origins in Docker/Nginx:**
   Set `FRONTEND_CSP_IMG_ORIGINS` (space-separated explicit `https://` origins, e.g. `https://store.example.com`) in `.env` before rebuilding/restarting the `frontend` container. Leaving it unset preserves the restrictive `'self' data:` default (fully compatible with offline synthetic demos).
6. **Offline synthetic demonstrations (fresh or disposable demo databases only):**
   Running `uv run python -m product_intelligence.cli seed-demo` on a fresh or disposable demo database populates the local `/demo-media/*.svg` synthetic thumbnails and images without external credentials or network calls. Do **not** run destructive resets or demo reseeding against an existing non-disposable database.

### Known Limitations

- Store Pulse (`/overview`) Top Products rows do not display thumbnails in `v0.2.0` (deferred for potential future `28–32 px` enhancement on rows with reliable source-product association).
- Period/Cohort comparison views and Channel diagnostic tables remain text/metric-focused.
- Multi-image product galleries, server-side image proxying, and local binary media storage are not implemented; remote storefront images rely on configured approved origins and degrade gracefully to neutral placeholders when unavailable.
- Live WooCommerce orders ingestion, embedded AI Analyst React UI, OAuth multi-user login UI, and background worker orchestration remain planned/unimplemented.

---

## [0.1.0-mvp] - 2026-11-30

Initial public Master's Software Engineering MVP release (`tag: v0.1.0-mvp`, commit `2ee6d84`).

- Read-only multi-source analytical platform integrating WooCommerce, WPML, Google Search Console (GSC), Google Analytics 4 (GA4), and Google Ads into PostgreSQL 17 with deterministic cross-source reconciliation and audited CLI ingestion.
- React 19 + TypeScript + Mantine v8 analytical workspace (`/products`, `/products/:canonicalId`, `/compare`, `/channels/{gsc,ga4,ads}`, `/overview`, `/stewardship`, and Provenance Drawer).
- Read-only FastAPI `/api/v1` API with `PrincipalContext`, `READ ONLY` transactions, `statement_timeout`, bounded analytical windows, OpenAPI v1 contract, AI Analyst backend foundations (`ADR 0006`, `ADR 0010`), local `stdio` MCP server (`serve-mcp`), and offline synthetic demo seeder (`seed-demo`).
