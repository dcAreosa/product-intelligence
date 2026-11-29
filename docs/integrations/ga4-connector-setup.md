# GA4 Data API v1beta Read-Only Connector Setup

## Overview

Product Intelligence ingests daily item-level Google Analytics 4 (GA4) reporting data through a replaceable, read-only adapter for the **Google Analytics Data API v1beta** (`checkCompatibility` + `runReport`).

- **OAuth2 Scope**: `https://www.googleapis.com/auth/analytics.readonly`
- **Authentication**: GCP Service Account JSON (`GA4_CREDENTIALS_PATH` or `GA4_CREDENTIALS_JSON`)
- **Dimensions**: `date`, `itemId`, `itemVariant`
- **Metrics**: `itemsViewed`, `itemsAddedToCart`, `itemsPurchased`, `itemRevenue`
- **Attribution Strategy**: `sku_then_external_id` (exact SKU match first; ambiguous on multi-SKU collision; exact WooCommerce `external_id` fallback when no SKU matches; cross-namespace collision guard when SKU and `external_id` point to different source products; includes `is_active=False` historical catalog products).

## Least-Privilege GCP & GA4 Setup

1. Create a GCP service account (no project-wide Editor/Owner roles needed; enable the **Google Analytics Data API** in the GCP project).
2. Download the service account JSON key to a secure local path outside Git (never commit credential files).
3. In Google Analytics Admin -> **Property Access Management**, add the service account email with **Viewer** (read-only) role on the target property (Zoca first, then Digalco).
4. Configure `.env` (gitignored) from `.env.example`:

```bash
GA4_CREDENTIALS_PATH=/absolute/path/to/ga4-readonly-service-account.json
GA4_ZOCA_PROPERTY_ID=123456789
GA4_ZOCA_PROPERTY_CODE=zoca-es
GA4_ZOCA_DISPLAY_NAME="Zoca GA4 (ES)"
GA4_ZOCA_TIME_ZONE=Europe/Madrid
GA4_ZOCA_CURRENCY_CODE=EUR
```

## Running a Live Sync

```bash
cd backend
uv run python -m product_intelligence.cli import-ga4-live \
  --source zoca \
  --date-start 2026-10-01 \
  --date-end 2026-10-31
```

## Data Integrity Guarantees

- **Compatibility preflight**: Calls `:checkCompatibility` before `:runReport` unless `--skip-compatibility-check` is passed.
- **Complete pagination**: Pages through `offset`/`limit` deterministically and verifies `len(rows) == rowCount` before persisting. Incomplete retrievals record a `failed` import run and leave any existing snapshot untouched.
- **Currency & timezone validation**: Rejects responses whose metadata `currencyCode` or `timeZone` disagrees with the configured property.
- **No credential exposure**: Credential paths and JSON payloads are redacted in `Ga4ConnectorConfig` and never returned in API responses, logs, or UI views.
