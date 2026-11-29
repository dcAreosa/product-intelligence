# Reconciliation Backlog Maintenance Runbook

## Purpose

The local development database (`product_intelligence`) currently retains an accumulated backlog of `80,127` `pending` `match_candidates` rows (`1` `rejected`, `0` `superseded`) from earlier candidate generation runs prior to narrowing blocking rules (`ADR 0003`, Phase 5.1/6.2C). Based on earlier Phase 6.2C evaluation checks, roughly `75,827` legacy token-only/weak pairs are ready to transition to `superseded`, leaving approximately `4,300` genuine `pending` candidates for review.

> **Important:** Per Phase 6.2D scope discipline, **do not execute live backlog cleanup without an explicit maintenance backup and operator review.** Follow the dry-run-first procedure below when scheduling the cleanup window.

## Preconditions

1. Confirm Alembic head (`0013_id_hist_and_hosts`):
   ```bash
   cd backend && uv run alembic current
   ```
2. Record current baseline counts (read-only):
   ```bash
   docker compose exec -T postgres sh -c \
     'PGPASSWORD="$POSTGRES_PASSWORD" exec psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT status, count(*) FROM match_candidates GROUP BY 1 ORDER BY 1;"'
   ```
   Expected pre-maintenance counts: `pending: 80127`, `rejected: 1`.
3. Create and verify a native PostgreSQL backup first:
   ```bash
   ./scripts/pg_backup.sh --output backups/pre_reconcile_maintenance.dump
   ./scripts/pg_restore.sh --input backups/pre_reconcile_maintenance.dump --verify-only
   ```

## Step 1: Mandatory Dry Run (Read-Only Evaluation)

Run candidate regeneration in `--dry-run` mode (`ReconciliationService.generate_candidates(dry_run=True)`):

```bash
cd backend && uv run python -m product_intelligence.cli reconcile-candidates --dry-run
```

Verify the reported summary before proceeding:
- `evaluated_pairs` is deterministic for current `source_products` (`7,812`).
- `superseded` matches the expected legacy candidate count (`~75,827`).
- `preserved_decisions` preserves existing human decisions (`1` rejected row unchanged).
- Verify no candidate rows actually changed during `--dry-run`: `pending` remains `80,127`.

## Step 2: Execute Transition

After reviewing the dry-run summary:

```bash
cd backend && uv run python -m product_intelligence.cli reconcile-candidates
```

## Step 3: Post-Maintenance Verification

1. Verify `match_candidates` status distribution:
   ```bash
   docker compose exec -T postgres sh -c \
     'PGPASSWORD="$POSTGRES_PASSWORD" exec psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT status, count(*) FROM match_candidates GROUP BY 1 ORDER BY 1;"'
   ```
   Expected:
   - `pending`: `~4,300`
   - `superseded`: `~75,827`
   - `rejected`: `1` (preserved)
2. Verify analytical metrics and canonical counts are unchanged (`ReconciliationService.generate_candidates` only updates candidate statuses; it never mutates `canonical_products`, `source_products`, or GSC/GA4/Ads daily facts).
3. Smoke-check `/api/v1/reconciliation/summary` and `/api/v1/intelligence/products?source_code=zoca_woocommerce` for expected totals.

## Rollback

If an unexpected count appears, restore `backups/pre_reconcile_maintenance.dump` into an isolated DB first to inspect, or follow [backup-and-recovery.md](backup-and-recovery.md) to restore cleanly.
