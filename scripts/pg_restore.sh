#!/usr/bin/env bash
set -euo pipefail

# Native PostgreSQL restore helper with primary-database overwrite protection.
# Recommended workflow restores into a fresh or isolated database and verifies
# Alembic revision and core analytical table counts before cutover.

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

usage() {
  cat <<'EOF'
Usage: scripts/pg_restore.sh --input PATH --target-db DB_NAME [OPTIONS]

Restores a pg_dump custom-format archive into a target PostgreSQL database.
Refuses to overwrite the configured primary database unless both
--allow-primary-overwrite and --confirm-db DB_NAME are explicitly passed.

Options:
  --input PATH                Path to .dump archive (required)
  --target-db DB_NAME         Target database name (required)
  --create-target             Create target database if it does not exist
  --drop-existing-target      Drop & recreate non-primary target DB before restore
  --verify-only               Verify checksum and archive TOC without DB writes
  --allow-primary-overwrite   Allow restoring into primary DB (requires --confirm-db)
  --confirm-db DB_NAME        Explicit confirmation matching --target-db
  -h, --help                  Show this help
EOF
}

INPUT=""
TARGET_DB=""
CREATE_TARGET=0
DROP_EXISTING_TARGET=0
VERIFY_ONLY=0
ALLOW_PRIMARY_OVERWRITE=0
CONFIRM_DB=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --input)
      INPUT="${2:-}"
      shift 2
      ;;
    --target-db)
      TARGET_DB="${2:-}"
      shift 2
      ;;
    --create-target)
      CREATE_TARGET=1
      shift
      ;;
    --drop-existing-target)
      DROP_EXISTING_TARGET=1
      shift
      ;;
    --verify-only)
      VERIFY_ONLY=1
      shift
      ;;
    --allow-primary-overwrite)
      ALLOW_PRIMARY_OVERWRITE=1
      shift
      ;;
    --confirm-db)
      CONFIRM_DB="${2:-}"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

if [[ -z "$INPUT" || ! -f "$INPUT" ]]; then
  echo "Error: Backup archive not found (--input PATH required)." >&2
  exit 1
fi

if [[ -f "${INPUT}.sha256" ]]; then
  echo "Verifying SHA-256 checksum from ${INPUT}.sha256..."
  sha256sum -c "${INPUT}.sha256"
fi

if ! docker compose ps --status running -q postgres | grep -q .; then
  echo "Error: PostgreSQL service 'postgres' is not running. Start it with ./scripts/task.sh up." >&2
  exit 1
fi

TOC_COUNT="$(
  docker compose exec -T postgres pg_restore --list < "$INPUT" | grep -cvE '^(;|$)' || true
)"
if [[ "$TOC_COUNT" -eq 0 ]]; then
  echo "Error: Archive failed pg_restore --list validation." >&2
  exit 1
fi
echo "Verified archive TOC entries: $TOC_COUNT"

if [[ "$VERIFY_ONLY" -eq 1 ]]; then
  echo "Verify-only check succeeded; no database operations performed."
  exit 0
fi

if [[ -z "$TARGET_DB" || ! "$TARGET_DB" =~ ^[a-zA-Z_][a-zA-Z0-9_]*$ ]]; then
  echo "Error: Valid --target-db identifier is required." >&2
  exit 1
fi

PRIMARY_DB="$(
  docker compose exec -T postgres sh -c 'printf "%s" "$POSTGRES_DB"'
)"

if [[ "$TARGET_DB" == "$PRIMARY_DB" ]]; then
  if [[ "$DROP_EXISTING_TARGET" -eq 1 ]]; then
    echo "Error: --drop-existing-target is forbidden against primary DB '$PRIMARY_DB'." >&2
    exit 1
  fi
  if [[ "$ALLOW_PRIMARY_OVERWRITE" -ne 1 || "$CONFIRM_DB" != "$PRIMARY_DB" ]]; then
    echo "Error: Refusing to restore into primary database '$PRIMARY_DB'." >&2
    echo "Restore into an isolated database (recommended) or pass both --allow-primary-overwrite and --confirm-db '$PRIMARY_DB'." >&2
    exit 1
  fi
fi

EXISTS="$(
  docker compose exec -T postgres sh -c \
    'printf "SELECT 1 FROM pg_database WHERE datname = :'\''db'\'';\n" | PGPASSWORD="$POSTGRES_PASSWORD" exec psql -U "$POSTGRES_USER" -d postgres -v db="$1" -tA' \
    _ "$TARGET_DB"
)"

if [[ "$DROP_EXISTING_TARGET" -eq 1 && "$EXISTS" == "1" ]]; then
  echo "Dropping non-primary target database '$TARGET_DB'..."
  docker compose exec -T postgres sh -c \
    'PGPASSWORD="$POSTGRES_PASSWORD" exec dropdb -U "$POSTGRES_USER" --if-exists "$1"' \
    _ "$TARGET_DB"
  EXISTS=""
fi

if [[ "$EXISTS" != "1" ]]; then
  if [[ "$CREATE_TARGET" -eq 1 || "$DROP_EXISTING_TARGET" -eq 1 ]]; then
    echo "Creating target database '$TARGET_DB'..."
    docker compose exec -T postgres sh -c \
      'PGPASSWORD="$POSTGRES_PASSWORD" exec createdb -U "$POSTGRES_USER" "$1"' \
      _ "$TARGET_DB"
  else
    echo "Error: Target database '$TARGET_DB' does not exist (pass --create-target)." >&2
    exit 1
  fi
elif [[ "$ALLOW_PRIMARY_OVERWRITE" -ne 1 ]]; then
  TABLE_COUNT="$(
    docker compose exec -T postgres sh -c \
      'PGPASSWORD="$POSTGRES_PASSWORD" exec psql -U "$POSTGRES_USER" -d "$1" -tAc "SELECT count(*) FROM information_schema.tables WHERE table_schema = '\''public'\''"' \
      _ "$TARGET_DB"
  )"
  if [[ "${TABLE_COUNT:-0}" -gt 0 ]]; then
    echo "Error: Target database '$TARGET_DB' already has $TABLE_COUNT public tables. Use a clean DB or --drop-existing-target." >&2
    exit 1
  fi
fi

echo "Restoring '$INPUT' into database '$TARGET_DB'..."
docker compose exec -T postgres sh -c \
  'PGPASSWORD="$POSTGRES_PASSWORD" exec pg_restore -U "$POSTGRES_USER" -d "$1" --no-owner --no-privileges --exit-on-error' \
  _ "$TARGET_DB" < "$INPUT"

echo "Verifying restored schema revision and core row counts in '$TARGET_DB'..."
docker compose exec -T postgres sh -c \
  'PGPASSWORD="$POSTGRES_PASSWORD" exec psql -U "$POSTGRES_USER" -d "$1" -v ON_ERROR_STOP=1 -c "
SELECT version_num AS alembic_revision FROM alembic_version;
SELECT table_name, row_count FROM (
  SELECT '\''source_systems'\'' AS table_name, count(*) AS row_count FROM source_systems
  UNION ALL SELECT '\''source_products'\'', count(*) FROM source_products
  UNION ALL SELECT '\''canonical_products'\'', count(*) FROM canonical_products
  UNION ALL SELECT '\''match_candidates'\'', count(*) FROM match_candidates
  UNION ALL SELECT '\''gsc_page_daily_facts'\'', count(*) FROM gsc_page_daily_facts
  UNION ALL SELECT '\''ga4_item_daily_facts'\'', count(*) FROM ga4_item_daily_facts
  UNION ALL SELECT '\''ads_campaign_daily_facts'\'', count(*) FROM ads_campaign_daily_facts
  UNION ALL SELECT '\''ads_product_daily_facts'\'', count(*) FROM ads_product_daily_facts
) AS summary
ORDER BY table_name;"' _ "$TARGET_DB"

echo "Restore verification complete for '$TARGET_DB'."
