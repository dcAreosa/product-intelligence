# PostgreSQL Backup and Isolated Recovery Guide

PIP persists all catalog, localization, GSC, GA4, Google Ads, identifier history, and reconciliation audit state inside PostgreSQL 17 (`postgres` Docker Compose service).

## 1. Custom-Format Backup (`scripts/pg_backup.sh`)

Create a compressed custom-format dump (`-Fc --no-owner --no-privileges`) with an accompanying SHA-256 checksum and automatic archive Table-of-Contents (`pg_restore --list`) verification:

```bash
./scripts/pg_backup.sh
# Optional custom path or non-default DB:
./scripts/pg_backup.sh --db product_intelligence --output backups/pre_maint.dump
```

**Properties:**
- Uses container-internal PostgreSQL credentials inside `docker compose exec -T postgres` — connection passwords are never passed on host CLI flags or logged to stdout.
- Defaults to `backups/pip_<db>_<utc>.dump` (gitignored via `.gitignore`).
- Atomically validates `pg_restore --list` before promoting the archive and writes `<archive>.sha256`.

## 2. Safeguarded Restore (`scripts/pg_restore.sh`)

Restore into a **clean or isolated database first** (strongly recommended) to verify schema revision and analytical row counts before touching any primary environment:

```bash
# 1. Verify archive integrity only (no database writes):
./scripts/pg_restore.sh --input backups/pre_maint.dump --verify-only

# 2. Restore into an isolated verification database:
./scripts/pg_restore.sh \
  --input backups/pre_maint.dump \
  --target-db product_intelligence_restore_smoke \
  --create-target \
  --drop-existing-target
```

### Overwrite Protection Guard
`scripts/pg_restore.sh` refuses to overwrite the configured primary database (`$POSTGRES_DB`, default `product_intelligence`) unless **both** explicit flags are passed:

```bash
./scripts/pg_restore.sh \
  --input backups/pre_maint.dump \
  --target-db product_intelligence \
  --allow-primary-overwrite \
  --confirm-db product_intelligence
```

Before performing an intentional primary overwrite:
1. Stop running API/worker processes so no active sessions hold locks.
2. Drop/recreate or reset the primary schema cleanly (`docker compose exec postgres dropdb ... && createdb ...`), then run `pg_restore.sh` and re-check `alembic current`.

## 3. Verified Smoke Test Evidence (Phase 6.2D)

Verified against live `product_intelligence` (`0013_id_hist_and_hosts`) into isolated disposable database `product_intelligence_restore_smoke`:
- `pg_backup.sh` generated a 29,468,887-byte compressed archive (`234` TOC entries, SHA-256 verified).
- Guard test confirmed `pg_restore.sh --target-db product_intelligence` failed safely with primary overwrite refusal.
- Isolated restore (`--create-target --drop-existing-target`) restored identically:
  - `alembic_version`: `0013_id_hist_and_hosts`
  - `source_systems`: `6`, `source_products`: `7,812`, `canonical_products`: `7,906`, `match_candidates`: `80,128`
  - `gsc_page_daily_facts`: `24,434`, `ga4_item_daily_facts`: `11,300`, `ads_campaign_daily_facts`: `423`, `ads_product_daily_facts`: `53,642`
  - Reference product spot check (`FUJI00302`): `495.203730 EUR`.
- Temporary smoke database and `/tmp/pip_smoke_backup.dump` were cleanly removed with zero effect on `product_intelligence`.
