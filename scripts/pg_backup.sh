#!/usr/bin/env bash
set -euo pipefail

# Native PostgreSQL custom-format backup via Docker Compose postgres service.
# Uses container-internal credentials without printing or logging passwords.

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

usage() {
  cat <<'EOF'
Usage: scripts/pg_backup.sh [--db DB_NAME] [--output PATH]

Creates a compressed PostgreSQL custom-format (.dump) backup plus a SHA-256
sidecar checksum and verifies archive readability with pg_restore --list.

Options:
  --db DB_NAME     Database to back up (defaults to container POSTGRES_DB)
  --output PATH    Target archive path (defaults to backups/pip_<db>_<utc>.dump)
  -h, --help       Show this help
EOF
}

DB_NAME=""
OUTPUT=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --db)
      DB_NAME="${2:-}"
      shift 2
      ;;
    --output)
      OUTPUT="${2:-}"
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

if ! docker compose ps --status running -q postgres | grep -q .; then
  echo "Error: PostgreSQL service 'postgres' is not running. Start it with ./scripts/task.sh up." >&2
  exit 1
fi

CONTAINER_PRIMARY_DB="$(
  docker compose exec -T postgres sh -c 'printf "%s" "$POSTGRES_DB"'
)"
TARGET_DB="${DB_NAME:-$CONTAINER_PRIMARY_DB}"

if [[ ! "$TARGET_DB" =~ ^[a-zA-Z_][a-zA-Z0-9_]*$ ]]; then
  echo "Error: Invalid database identifier '$TARGET_DB'." >&2
  exit 1
fi

TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
if [[ -z "$OUTPUT" ]]; then
  OUTPUT="backups/pip_${TARGET_DB}_${TIMESTAMP}.dump"
fi

mkdir -p "$(dirname "$OUTPUT")"
TMP_OUTPUT="${OUTPUT}.tmp"
trap 'rm -f "$TMP_OUTPUT"' EXIT

echo "Backing up PostgreSQL database '$TARGET_DB' -> '$OUTPUT'..."

docker compose exec -T postgres sh -c \
  'PGPASSWORD="$POSTGRES_PASSWORD" exec pg_dump -U "$POSTGRES_USER" -d "$1" -Fc --no-owner --no-privileges --lock-wait-timeout=15000' \
  _ "$TARGET_DB" > "$TMP_OUTPUT"

# Verify archive integrity before promoting temp output.
TOC_COUNT="$(
  docker compose exec -T postgres pg_restore --list < "$TMP_OUTPUT" | grep -cvE '^(;|$)' || true
)"
if [[ "$TOC_COUNT" -eq 0 ]]; then
  echo "Error: Generated dump archive failed pg_restore --list validation (0 TOC entries)." >&2
  exit 1
fi

mv "$TMP_OUTPUT" "$OUTPUT"
sha256sum "$OUTPUT" > "${OUTPUT}.sha256"

SIZE_BYTES="$(wc -c < "$OUTPUT" | tr -d '[:space:]')"
SHA256="$(awk '{print $1}' "${OUTPUT}.sha256")"

echo "Backup complete:"
echo "  Database:    $TARGET_DB"
echo "  Archive:     $OUTPUT ($SIZE_BYTES bytes)"
echo "  Checksum:    ${OUTPUT}.sha256 ($SHA256)"
echo "  TOC entries: $TOC_COUNT"
