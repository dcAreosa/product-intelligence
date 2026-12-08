#!/usr/bin/env bash
set -euo pipefail

# Portable operational deployment, validation, packaging, CLI, and backup/restore helper
# for isolated PIP instances (local loopback pilot or independent Linux/GCE VM).
# Deploy-only commands require zero Git checkout, Python, or Node.js on the host.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMPOSE_FILE="$SCRIPT_DIR/docker-compose.ops.yml"
SHARED_OIDC_COMPOSE_FILE="$SCRIPT_DIR/docker-compose.shared-oidc.yml"
DEFAULT_POSTGRES_IMAGE="postgres:17-alpine"

OPS_ENV_FILE="${PIP_OPS_ENV_FILE:-}"
if [[ -z "$OPS_ENV_FILE" && -n "${PIP_OPS_DIR:-}" ]]; then
  OPS_ENV_FILE="${PIP_OPS_DIR}/.env"
fi

usage() {
  cat <<'EOF'
Usage: pip-ops.sh [--env-file PATH] <command> [args...]

Global options:
  --env-file PATH           Explicit operational .env file (or set PIP_OPS_ENV_FILE / PIP_OPS_DIR)

Commands (deploy-only — no Git/Python/Node required on host):
  validate [--manifest PATH]
                            Run non-disruptive preflight checks on config, paths, perms, profile & images
  verify-manifest --manifest PATH
                            Verify SHA-256 integrity of release bundle files against SHA256SUMS / manifest
  up                        Validate safety invariants, run migrations, and start operational services
  down                      Stop operational containers (preserves persistent Postgres volume)
  worker-up                 Verify revision/schema parity and start single synchronization worker
  worker-down               Gracefully stop the synchronization worker (for maintenance/backup/upgrade)
  migrate                   Run Alembic migrations deliberately while worker is quiesced
  status                    Inspect profile, image IDs/revisions, schema compatibility, health & sources
  cli <subcommand> [args..] Run an allowlisted operational PIP CLI subcommand
  backup [--output PATH]    Create chmod-600 custom-format pg_dump + SHA-256 + TOC verification
  restore --input PATH --confirm-empty-db
                            Restore a verified backup into an empty primary DB (never starts worker)
  restore-verify --input PATH --target-db DB [--drop-after]
                            Restore backup into an isolated scratch DB and verify Alembic + tables
  retention [--keep-daily N] [--apply]
                            Inspect (default dry-run) or prune excess routine daily backups (default N=14)

Commands (build/release — require Git repository checkout):
  build --rev <git-ref> [--force-rebuild]
                            Build immutable pip-backend/pip-frontend images from a clean git archive
  package-release --rev <git-ref> --output-dir PATH [--no-images]
                            Create portable release bundle with manifest, checksums & image archives
EOF
}

if [[ "${1:-}" == "--env-file" ]]; then
  OPS_ENV_FILE="${2:?Missing path after --env-file}"
  shift 2
fi

CMD="${1:-}"
if [[ -z "$CMD" || "$CMD" == "-h" || "$CMD" == "--help" ]]; then
  usage
  exit 0
fi
shift

require_repo_root() {
  local candidate
  candidate="$(cd "$SCRIPT_DIR/../.." 2>/dev/null && pwd || true)"
  if [[ -z "$candidate" || ! -d "$candidate/.git" ]]; then
    echo "Error: Command '${CMD}' requires a Git repository checkout (not found relative to $SCRIPT_DIR)." >&2
    exit 1
  fi
  if ! command -v git >/dev/null 2>&1; then
    echo "Error: 'git' is required for command '${CMD}'." >&2
    exit 1
  fi
  REPO_ROOT="$candidate"
}

require_env() {
  if [[ -z "$OPS_ENV_FILE" ]]; then
    echo "Error: Operational .env path is required. Pass --env-file PATH or set PIP_OPS_ENV_FILE / PIP_OPS_DIR." >&2
    exit 1
  fi
  if [[ ! -f "$OPS_ENV_FILE" ]]; then
    echo "Error: Operational env file not found: $OPS_ENV_FILE" >&2
    exit 1
  fi
  set -a
  # shellcheck disable=SC1090
  source "$OPS_ENV_FILE"
  set +a
  resolve_runtime_defaults
}

resolve_runtime_defaults() {
  PIP_DEPLOYMENT_PROFILE="${PIP_DEPLOYMENT_PROFILE:-trusted_loopback}"
  FRONTEND_BIND_HOST="${FRONTEND_BIND_HOST:-127.0.0.1}"
  BACKEND_BIND_HOST="${BACKEND_BIND_HOST:-127.0.0.1}"
  FRONTEND_SERVER_NAMES="${FRONTEND_SERVER_NAMES:-127.0.0.1 localhost}"
  FRONTEND_PORT="${FRONTEND_PORT:-5183}"
  BACKEND_PORT="${BACKEND_PORT:-8010}"
  OPS_UID="${OPS_UID:-1000}"
  OPS_GID="${OPS_GID:-1000}"
  POSTGRES_IMAGE="${POSTGRES_IMAGE:-$DEFAULT_POSTGRES_IMAGE}"
  if [[ "$PIP_DEPLOYMENT_PROFILE" == "shared_oidc" ]]; then
    FRONTEND_NGINX_TEMPLATE="${FRONTEND_NGINX_TEMPLATE:-./nginx.shared-oidc.conf.template}"
  else
    FRONTEND_NGINX_TEMPLATE="${FRONTEND_NGINX_TEMPLATE:-./nginx.ops.conf.template}"
  fi

  if [[ -n "${PIP_BACKEND_IMAGE:-}" ]]; then
    RESOLVED_BACKEND_IMAGE="$PIP_BACKEND_IMAGE"
  elif [[ -n "${PIP_IMAGE_TAG:-}" ]]; then
    RESOLVED_BACKEND_IMAGE="pip-backend:${PIP_IMAGE_TAG}"
  else
    RESOLVED_BACKEND_IMAGE=""
  fi

  if [[ -n "${PIP_FRONTEND_IMAGE:-}" ]]; then
    RESOLVED_FRONTEND_IMAGE="$PIP_FRONTEND_IMAGE"
  elif [[ -n "${PIP_IMAGE_TAG:-}" ]]; then
    RESOLVED_FRONTEND_IMAGE="pip-frontend:${PIP_IMAGE_TAG}"
  else
    RESOLVED_FRONTEND_IMAGE=""
  fi
}

dc() {
  local compose_args=(
    --project-name "${COMPOSE_PROJECT_NAME:?COMPOSE_PROJECT_NAME required}"
    --env-file "$OPS_ENV_FILE"
    -f "$COMPOSE_FILE"
  )
  if [[ "${PIP_DEPLOYMENT_PROFILE:-trusted_loopback}" == "shared_oidc" ]]; then
    compose_args+=(-f "$SHARED_OIDC_COMPOSE_FILE")
  fi
  docker compose "${compose_args[@]}" "$@"
}

is_loopback_host() {
  local h="${1:-}"
  [[ "$h" == "127.0.0.1" || "$h" == "::1" ]]
}

is_loopback_server_name() {
  local h="${1:-}"
  [[ "$h" == "127.0.0.1" || "$h" == "localhost" || "$h" == "::1" ]]
}

check_profile_and_network_safety() {
  local errors=0
  case "$PIP_DEPLOYMENT_PROFILE" in
    trusted_loopback|synthetic_local)
      if ! is_loopback_host "$FRONTEND_BIND_HOST"; then
        echo "Error: Profile '${PIP_DEPLOYMENT_PROFILE}' forbids non-loopback FRONTEND_BIND_HOST='${FRONTEND_BIND_HOST}' (must be 127.0.0.1 or ::1)." >&2
        errors=$((errors + 1))
      fi
      if ! is_loopback_host "$BACKEND_BIND_HOST"; then
        echo "Error: Profile '${PIP_DEPLOYMENT_PROFILE}' forbids non-loopback BACKEND_BIND_HOST='${BACKEND_BIND_HOST}' (must be 127.0.0.1 or ::1)." >&2
        errors=$((errors + 1))
      fi
      local name
      for name in $FRONTEND_SERVER_NAMES; do
        if ! is_loopback_server_name "$name"; then
          echo "Error: Profile '${PIP_DEPLOYMENT_PROFILE}' forbids non-loopback FRONTEND_SERVER_NAMES token '${name}'." >&2
          errors=$((errors + 1))
        fi
      done
      if [[ -z "${OPS_PROXY_BEARER_TOKEN:-}" || "${OPS_PROXY_BEARER_TOKEN}" == *"REPLACE_WITH_"* ]]; then
        echo "Error: OPS_PROXY_BEARER_TOKEN must be set to a non-placeholder value for profile '${PIP_DEPLOYMENT_PROFILE}'." >&2
        errors=$((errors + 1))
      fi
      ;;
    shared_oidc)
      if [[ ! -f "$SHARED_OIDC_COMPOSE_FILE" ]]; then
        echo "Error: Shared OIDC Compose override not found: ${SHARED_OIDC_COMPOSE_FILE}" >&2
        errors=$((errors + 1))
      fi
      if [[ "${AUTH_MODE:-oidc_session}" != "oidc_session" ]]; then
        echo "Error: Profile 'shared_oidc' requires AUTH_MODE=oidc_session (got '${AUTH_MODE:-}')." >&2
        errors=$((errors + 1))
      fi
      if ! is_loopback_host "$FRONTEND_BIND_HOST"; then
        echo "Error: Profile 'shared_oidc' requires FRONTEND_BIND_HOST to be loopback (127.0.0.1 or ::1) behind an external HTTPS TLS terminator (got '${FRONTEND_BIND_HOST}')." >&2
        errors=$((errors + 1))
      fi
      if [[ -n "${OPS_PROXY_BEARER_TOKEN:-}" ]]; then
        echo "Error: Profile 'shared_oidc' forbids OPS_PROXY_BEARER_TOKEN (static shared proxy Bearer injection is disabled)." >&2
        errors=$((errors + 1))
      fi
      if [[ -n "${API_AUTH_TOKENS_JSON:-}" ]]; then
        echo "Error: Profile 'shared_oidc' forbids API_AUTH_TOKENS_JSON (machine Bearer authentication is disabled in shared_oidc mode)." >&2
        errors=$((errors + 1))
      fi
      if [[ "${OIDC_COOKIE_SECURE:-true}" != "true" ]]; then
        echo "Error: Profile 'shared_oidc' requires OIDC_COOKIE_SECURE=true." >&2
        errors=$((errors + 1))
      fi
      if [[ "${OIDC_ALLOW_INSECURE_HTTP_FOR_TESTS:-false}" == "true" ]]; then
        echo "Error: Profile 'shared_oidc' forbids OIDC_ALLOW_INSECURE_HTTP_FOR_TESTS=true." >&2
        errors=$((errors + 1))
      fi
      if [[ "${ALLOW_LOCAL_DEV_SYNC_TRIGGER:-false}" == "true" ]]; then
        echo "Error: Profile 'shared_oidc' forbids ALLOW_LOCAL_DEV_SYNC_TRIGGER=true." >&2
        errors=$((errors + 1))
      fi
      local oidc_var oidc_val
      for oidc_var in OIDC_ISSUER_URL OIDC_CLIENT_ID OIDC_CLIENT_SECRET OIDC_REDIRECT_URI OIDC_ACCESS_ASSIGNMENTS_JSON SYNC_TRIGGER_ALLOWED_ORIGINS SYNC_TRIGGER_ALLOWED_HOSTS FRONTEND_SERVER_NAMES; do
        oidc_val="${!oidc_var:-}"
        if [[ -z "$oidc_val" ]]; then
          echo "Error: Profile 'shared_oidc' requires non-empty '${oidc_var}'." >&2
          errors=$((errors + 1))
        elif [[ "$oidc_val" == *"REPLACE_WITH_"* ]]; then
          echo "Error: Profile 'shared_oidc' variable '${oidc_var}' still contains an unresolved placeholder." >&2
          errors=$((errors + 1))
        fi
      done
      if [[ "${OIDC_PROVIDER_KIND:-entra}" == "entra" ]]; then
        if [[ -z "${OIDC_TENANT_ID:-}" || "${OIDC_TENANT_ID}" == *"REPLACE_WITH_"* ]]; then
          echo "Error: Profile 'shared_oidc' with OIDC_PROVIDER_KIND=entra requires non-placeholder OIDC_TENANT_ID." >&2
          errors=$((errors + 1))
        fi
      fi
      if [[ -n "${OIDC_ISSUER_URL:-}" && "${OIDC_ISSUER_URL,,}" != https://* ]]; then
        echo "Error: Profile 'shared_oidc' requires https:// OIDC_ISSUER_URL (got '${OIDC_ISSUER_URL}')." >&2
        errors=$((errors + 1))
      fi
      if [[ -n "${OIDC_REDIRECT_URI:-}" && "${OIDC_REDIRECT_URI,,}" != https://* ]]; then
        echo "Error: Profile 'shared_oidc' requires https:// OIDC_REDIRECT_URI (got '${OIDC_REDIRECT_URI}')." >&2
        errors=$((errors + 1))
      fi
      if [[ -n "${OIDC_DISCOVERY_URL:-}" && "${OIDC_DISCOVERY_URL,,}" != https://* ]]; then
        echo "Error: Profile 'shared_oidc' requires https:// OIDC_DISCOVERY_URL when set." >&2
        errors=$((errors + 1))
      fi
      if [[ -n "${SYNC_TRIGGER_ALLOWED_ORIGINS:-}" ]]; then
        local orig
        local IFS=','
        for orig in $SYNC_TRIGGER_ALLOWED_ORIGINS; do
          orig="${orig#"${orig%%[![:space:]]*}"}"
          orig="${orig%"${orig##*[![:space:]]}"}"
          if [[ -n "$orig" && "${orig,,}" != https://* ]]; then
            echo "Error: Profile 'shared_oidc' requires https:// origins in SYNC_TRIGGER_ALLOWED_ORIGINS (got '${orig}')." >&2
            errors=$((errors + 1))
          fi
        done
      fi
      ;;
    *)
      echo "Error: Unsupported PIP_DEPLOYMENT_PROFILE='${PIP_DEPLOYMENT_PROFILE}'. Supported: trusted_loopback, synthetic_local, shared_oidc." >&2
      errors=$((errors + 1))
      ;;
  esac
  return "$errors"
}

check_required_and_placeholders() {
  local errors=0
  local var_name val
  local required_vars=(COMPOSE_PROJECT_NAME POSTGRES_DB POSTGRES_USER POSTGRES_PASSWORD OPS_SECRETS_DIR OPS_STATE_DIR OPS_BACKUPS_DIR)
  if [[ "$PIP_DEPLOYMENT_PROFILE" != "shared_oidc" ]]; then
    required_vars+=(API_AUTH_TOKENS_JSON)
  fi
  for var_name in "${required_vars[@]}"; do
    val="${!var_name:-}"
    if [[ -z "$val" ]]; then
      echo "Error: Required environment variable '${var_name}' is missing or empty." >&2
      errors=$((errors + 1))
    elif [[ "$val" == *"REPLACE_WITH_"* ]]; then
      echo "Error: Environment variable '${var_name}' still contains an unresolved placeholder value." >&2
      errors=$((errors + 1))
    fi
  done
  if [[ -z "$RESOLVED_BACKEND_IMAGE" || "$RESOLVED_BACKEND_IMAGE" == *"REPLACE_WITH_"* ]]; then
    echo "Error: Backend image is unset or contains a placeholder (set PIP_IMAGE_TAG or PIP_BACKEND_IMAGE)." >&2
    errors=$((errors + 1))
  fi
  if [[ -z "$RESOLVED_FRONTEND_IMAGE" || "$RESOLVED_FRONTEND_IMAGE" == *"REPLACE_WITH_"* ]]; then
    echo "Error: Frontend image is unset or contains a placeholder (set PIP_IMAGE_TAG or PIP_FRONTEND_IMAGE)." >&2
    errors=$((errors + 1))
  fi
  return "$errors"
}

check_file_mode_strict() {
  local path="$1"
  local label="$2"
  local mode
  mode="$(stat -c '%a' "$path" 2>/dev/null || echo 'unknown')"
  if [[ "$mode" != "600" && "$mode" != "400" ]]; then
    echo "Error: ${label} '${path}' has unsafe permissions (${mode}); expected 600 or 400." >&2
    return 1
  fi
  return 0
}

check_dir_mode_strict() {
  local path="$1"
  local label="$2"
  if [[ ! -d "$path" ]]; then
    echo "Error: Required directory ${label} does not exist: ${path}" >&2
    return 1
  fi
  local mode
  mode="$(stat -c '%a' "$path" 2>/dev/null || echo 'unknown')"
  if [[ "$mode" != "700" ]]; then
    echo "Error: Protected directory ${label} '${path}' has unsafe permissions (${mode}); expected 700." >&2
    return 1
  fi
  return 0
}

map_container_path_to_host() {
  local cpath="$1"
  if [[ "$cpath" == /run/pip-secrets/* ]]; then
    echo "${OPS_SECRETS_DIR}/${cpath#/run/pip-secrets/}"
  elif [[ "$cpath" == /var/lib/pip-state/* ]]; then
    echo "${OPS_STATE_DIR}/${cpath#/var/lib/pip-state/}"
  else
    echo "$cpath"
  fi
}

get_image_alembic_head() {
  local img="$1"
  docker run --rm --entrypoint alembic "$img" heads 2>/dev/null | awk '{print $1}' | head -n 1 || true
}

get_image_alembic_revisions() {
  local img="$1"
  # Parse all known revision IDs from 'alembic history' (format: '<parent> -> <rev> ...')
  docker run --rm --entrypoint alembic "$img" history 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="->") print $(i+1)}' | sed 's/,$//' || true
}

check_worker_dirs_and_credentials() {
  local errors=0
  if ! [[ "$OPS_UID" =~ ^[0-9]+$ && "$OPS_GID" =~ ^[0-9]+$ ]]; then
    echo "Error: OPS_UID ('${OPS_UID}') and OPS_GID ('${OPS_GID}') must be numeric." >&2
    errors=$((errors + 1))
  fi
  if [[ -n "${OPS_SECRETS_DIR:-}" ]]; then
    check_dir_mode_strict "$OPS_SECRETS_DIR" "OPS_SECRETS_DIR" || errors=$((errors + 1))
  fi
  if [[ -n "${OPS_STATE_DIR:-}" ]]; then
    if check_dir_mode_strict "$OPS_STATE_DIR" "OPS_STATE_DIR"; then
      local state_uid state_gid
      state_uid="$(stat -c '%u' "$OPS_STATE_DIR")"
      state_gid="$(stat -c '%g' "$OPS_STATE_DIR")"
      if [[ "$state_uid" != "$OPS_UID" || "$state_gid" != "$OPS_GID" ]]; then
        echo "Error: OPS_STATE_DIR '${OPS_STATE_DIR}' is owned by ${state_uid}:${state_gid}, expected OPS_UID:OPS_GID (${OPS_UID}:${OPS_GID}) for mutable OAuth token writes." >&2
        errors=$((errors + 1))
      fi
    else
      errors=$((errors + 1))
    fi
  fi
  local cred_var cpath hpath
  for cred_var in GA4_CREDENTIALS_PATH GSC_OAUTH_CLIENT_PATH GOOGLE_ADS_CREDENTIALS_PATH GSC_OAUTH_TOKEN_PATH; do
    cpath="${!cred_var:-}"
    if [[ -n "$cpath" ]]; then
      hpath="$(map_container_path_to_host "$cpath")"
      if [[ ! -f "$hpath" ]]; then
        echo "Error: Configured ${cred_var}='${cpath}' not found on host at '${hpath}'." >&2
        errors=$((errors + 1))
      else
        check_file_mode_strict "$hpath" "$cred_var" || errors=$((errors + 1))
        local fuid fgid
        fuid="$(stat -c '%u' "$hpath")"
        fgid="$(stat -c '%g' "$hpath")"
        if [[ "$fuid" != "$OPS_UID" ]]; then
          echo "Error: Credential file '${hpath}' (${cred_var}) owned by UID ${fuid}, expected OPS_UID=${OPS_UID}." >&2
          errors=$((errors + 1))
        fi
        if [[ "$cred_var" == "GSC_OAUTH_TOKEN_PATH" && "$fgid" != "$OPS_GID" ]]; then
          echo "Error: Mutable token file '${hpath}' owned by GID ${fgid}, expected OPS_GID=${OPS_GID}." >&2
          errors=$((errors + 1))
        fi
      fi
    fi
  done
  return "$errors"
}

check_schema_compatibility() {
  local mode="$1" # up | migrate | worker-up
  local allow_compat_rollback="${2:-0}"
  local pg_cid
  pg_cid="$(dc ps -q postgres 2>/dev/null || true)"
  if [[ -z "$pg_cid" ]]; then
    # Postgres not yet started (fresh stack): allow up/migrate; block worker-up
    if [[ "$mode" == "worker-up" ]]; then
      echo "Error: PostgreSQL is not running; initialize and migrate via 'up' before starting worker." >&2
      return 1
    fi
    return 0
  fi
  local actual_rev expected_head known_revs
  actual_rev="$(dc exec -T postgres sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "SELECT version_num FROM alembic_version LIMIT 1;"' 2>/dev/null | tr -d '[:space:]' || true)"
  expected_head="$(get_image_alembic_head "$RESOLVED_BACKEND_IMAGE")"
  if [[ -z "$expected_head" ]]; then
    echo "Error: Could not inspect Alembic head from configured backend image '${RESOLVED_BACKEND_IMAGE}'." >&2
    return 1
  fi
  if [[ -z "$actual_rev" ]]; then
    # Empty/uninitialized DB
    if [[ "$mode" == "worker-up" ]]; then
      echo "Error: Database has no applied Alembic revision; run 'up' or 'migrate' before starting worker." >&2
      return 1
    fi
    return 0
  fi
  if [[ "$actual_rev" == "$expected_head" ]]; then
    return 0
  fi
  known_revs="$(get_image_alembic_revisions "$RESOLVED_BACKEND_IMAGE")"
  if printf '%s\n' "$known_revs" | grep -Fxq "$actual_rev"; then
    # Actual DB revision is a known ancestor in this image -> supported upgrade path
    if [[ "$mode" == "worker-up" ]]; then
      echo "Error: Database schema '${actual_rev}' is behind worker image head '${expected_head}'. Run 'migrate' or 'up' first." >&2
      return 1
    fi
    echo "Schema compatibility: supported upgrade path detected (${actual_rev} -> ${expected_head})."
    return 0
  fi
  # Actual DB revision is NOT known to the configured image (DB newer than app or unknown schema)
  if [[ "$allow_compat_rollback" -eq 1 ]]; then
    echo "WARNING: Proceeding under --allow-verified-compatible-rollback (actual DB=${actual_rev}, image head=${expected_head})." >&2
    return 0
  fi
  echo "Error: Database schema '${actual_rev}' is newer than or unknown to configured image '${RESOLVED_BACKEND_IMAGE}' (head '${expected_head}')." >&2
  echo "Refusing unsafe startup/migration. Restore a matching pre-upgrade backup for unsupported rollback, or pass --allow-verified-compatible-rollback only for an explicitly verified backward-compatible revision." >&2
  return 1
}

cmd_validate() {
  local manifest_path=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --manifest) manifest_path="${2:?Missing path after --manifest}"; shift 2 ;;
      *) echo "Unknown validate option: $1" >&2; exit 1 ;;
    esac
  done

  require_env
  local errors=0

  echo "=== PIP Operational Configuration Validation ==="
  echo "Env file:   ${OPS_ENV_FILE}"
  echo "Project:    ${COMPOSE_PROJECT_NAME:-<unset>}"
  echo "Profile:    ${PIP_DEPLOYMENT_PROFILE}"

  # 1. Env file permissions
  if ! check_file_mode_strict "$OPS_ENV_FILE" "Operational env file"; then
    errors=$((errors + 1))
  fi

  # 2. Profile & network safety
  if ! check_profile_and_network_safety; then
    errors=$((errors + 1))
  fi

  # 3. Required variables & unresolved placeholders
  if ! check_required_and_placeholders; then
    errors=$((errors + 1))
  fi

  # 4. Protected host directories & UID/GID ownership / writability
  if ! [[ "$OPS_UID" =~ ^[0-9]+$ && "$OPS_GID" =~ ^[0-9]+$ ]]; then
    echo "Error: OPS_UID ('${OPS_UID}') and OPS_GID ('${OPS_GID}') must be numeric." >&2
    errors=$((errors + 1))
  fi
  if [[ -n "${OPS_SECRETS_DIR:-}" ]]; then
    check_dir_mode_strict "$OPS_SECRETS_DIR" "OPS_SECRETS_DIR" || errors=$((errors + 1))
  fi
  if [[ -n "${OPS_STATE_DIR:-}" ]]; then
    if check_dir_mode_strict "$OPS_STATE_DIR" "OPS_STATE_DIR"; then
      local state_uid state_gid
      state_uid="$(stat -c '%u' "$OPS_STATE_DIR")"
      state_gid="$(stat -c '%g' "$OPS_STATE_DIR")"
      if [[ "$state_uid" != "$OPS_UID" || "$state_gid" != "$OPS_GID" ]]; then
        echo "Error: OPS_STATE_DIR '${OPS_STATE_DIR}' is owned by ${state_uid}:${state_gid}, expected OPS_UID:OPS_GID (${OPS_UID}:${OPS_GID}) for mutable OAuth token writes." >&2
        errors=$((errors + 1))
      fi
    else
      errors=$((errors + 1))
    fi
  fi
  if [[ -n "${OPS_BACKUPS_DIR:-}" ]]; then
    check_dir_mode_strict "$OPS_BACKUPS_DIR" "OPS_BACKUPS_DIR" || errors=$((errors + 1))
  fi

  # 5. Capability-aware credential file checks (only for configured paths)
  local cred_var cpath hpath
  for cred_var in GA4_CREDENTIALS_PATH GSC_OAUTH_CLIENT_PATH GOOGLE_ADS_CREDENTIALS_PATH GSC_OAUTH_TOKEN_PATH; do
    cpath="${!cred_var:-}"
    if [[ -n "$cpath" ]]; then
      hpath="$(map_container_path_to_host "$cpath")"
      if [[ ! -f "$hpath" ]]; then
        echo "Error: Configured ${cred_var}='${cpath}' not found on host at '${hpath}'." >&2
        errors=$((errors + 1))
      else
        check_file_mode_strict "$hpath" "$cred_var" || errors=$((errors + 1))
        local fuid fgid
        fuid="$(stat -c '%u' "$hpath")"
        fgid="$(stat -c '%g' "$hpath")"
        if [[ "$fuid" != "$OPS_UID" ]]; then
          echo "Error: Credential file '${hpath}' (${cred_var}) owned by UID ${fuid}, expected OPS_UID=${OPS_UID}." >&2
          errors=$((errors + 1))
        fi
        if [[ "$cred_var" == "GSC_OAUTH_TOKEN_PATH" && "$fgid" != "$OPS_GID" ]]; then
          echo "Error: Mutable token file '${hpath}' owned by GID ${fgid}, expected OPS_GID=${OPS_GID}." >&2
          errors=$((errors + 1))
        fi
      fi
    fi
  done

  # 6. Nginx template file check
  local resolved_nginx_tpl="$FRONTEND_NGINX_TEMPLATE"
  if [[ "$resolved_nginx_tpl" == ./* ]]; then
    resolved_nginx_tpl="${SCRIPT_DIR}/${resolved_nginx_tpl#./}"
  fi
  if [[ ! -f "$resolved_nginx_tpl" ]]; then
    echo "Error: FRONTEND_NGINX_TEMPLATE not found: ${resolved_nginx_tpl}" >&2
    errors=$((errors + 1))
  fi

  # 7. Application image availability, OCI revision parity & token JSON check
  local be_id="" fe_id="" be_rev="" fe_rev=""
  if [[ -n "$RESOLVED_BACKEND_IMAGE" ]]; then
    if ! be_id="$(docker image inspect "$RESOLVED_BACKEND_IMAGE" --format '{{.Id}}' 2>/dev/null)"; then
      echo "Error: Backend image not available locally: ${RESOLVED_BACKEND_IMAGE}" >&2
      errors=$((errors + 1))
    else
      be_rev="$(docker image inspect "$RESOLVED_BACKEND_IMAGE" --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' 2>/dev/null || true)"
    fi
  fi
  if [[ -n "$RESOLVED_FRONTEND_IMAGE" ]]; then
    if ! fe_id="$(docker image inspect "$RESOLVED_FRONTEND_IMAGE" --format '{{.Id}}' 2>/dev/null)"; then
      echo "Error: Frontend image not available locally: ${RESOLVED_FRONTEND_IMAGE}" >&2
      errors=$((errors + 1))
    else
      fe_rev="$(docker image inspect "$RESOLVED_FRONTEND_IMAGE" --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' 2>/dev/null || true)"
    fi
  fi
  if [[ -n "$be_rev" && -n "$fe_rev" && "$be_rev" != "$fe_rev" ]]; then
    echo "Error: OCI revision mismatch between backend (${be_rev}) and frontend (${fe_rev})." >&2
    errors=$((errors + 1))
  fi

  # Validate API_AUTH_TOKENS_JSON structure using backend image Python (no host Python needed, never prints tokens)
  if [[ -n "$be_id" && -n "${API_AUTH_TOKENS_JSON:-}" ]]; then
    if ! docker run --rm -e API_AUTH_TOKENS_JSON --entrypoint python "$RESOLVED_BACKEND_IMAGE" -c \
      "import json, os, sys; data = json.loads(os.environ['API_AUTH_TOKENS_JSON']); assert isinstance(data, list) and len(data) >= 1 and all(isinstance(x, dict) and x.get('token') and x.get('principal_id') for x in data)" \
      >/dev/null 2>&1; then
      echo "Error: API_AUTH_TOKENS_JSON is not a valid non-empty JSON array of token definitions." >&2
      errors=$((errors + 1))
    fi
  fi

  # 8. PostgreSQL image reference sanity (major version 17)
  if [[ "$POSTGRES_IMAGE" != postgres:17* && "$POSTGRES_IMAGE" != */postgres:17* ]]; then
    echo "Error: POSTGRES_IMAGE ('${POSTGRES_IMAGE}') must target PostgreSQL major version 17." >&2
    errors=$((errors + 1))
  fi

  # 9. Optional release manifest verification
  if [[ -z "$manifest_path" && -f "${SCRIPT_DIR}/../RELEASE_MANIFEST.json" ]]; then
    manifest_path="${SCRIPT_DIR}/../RELEASE_MANIFEST.json"
  fi
  if [[ -n "$manifest_path" ]]; then
    if [[ ! -f "$manifest_path" ]]; then
      echo "Error: Manifest file not found: ${manifest_path}" >&2
      errors=$((errors + 1))
    elif [[ -n "$be_id" ]]; then
      if ! docker run --rm -v "$(cd "$(dirname "$manifest_path")" && pwd):/manifest:ro" \
        -e BE_REV="$be_rev" -e FE_REV="$fe_rev" -e BE_ID="$be_id" -e FE_ID="$fe_id" \
        --entrypoint python "$RESOLVED_BACKEND_IMAGE" -c \
        "import json, os, sys; m = json.load(open('/manifest/' + os.path.basename('${manifest_path}'))); assert m['git_sha'] == os.environ['BE_REV'] == os.environ['FE_REV'], 'manifest git_sha mismatch'; print('Manifest OK:', m['release_tag'], m['git_sha'][:12])" 2>/dev/null; then
        echo "Error: Configured images do not match release manifest '${manifest_path}'." >&2
        errors=$((errors + 1))
      fi
    fi
  fi

  # 10. Compose config syntax check (quiet — never prints secrets)
  if [[ "$errors" -eq 0 ]]; then
    if ! dc config --quiet >/dev/null 2>&1; then
      echo "Error: 'docker compose config --quiet' failed." >&2
      errors=$((errors + 1))
    fi
  fi

  # 11. Non-disruptive running-container revision parity check (warning only)
  local run_wk_cid run_wk_id
  run_wk_cid="$(dc --profile worker ps -q worker 2>/dev/null || true)"
  if [[ -n "$run_wk_cid" && -n "$be_id" ]]; then
    run_wk_id="$(docker inspect "$run_wk_cid" --format '{{.Image}}' 2>/dev/null || true)"
    if [[ "$run_wk_id" != "$be_id" ]]; then
      echo "WARNING: Running worker container uses image ${run_wk_id}, which differs from configured ${be_id}. Run 'worker-down' before upgrading." >&2
    fi
  fi

  if [[ "$errors" -gt 0 ]]; then
    echo "Validation FAILED with ${errors} error(s)." >&2
    exit 1
  fi

  echo "Backend:    ${RESOLVED_BACKEND_IMAGE} (rev ${be_rev:-unlabeled})"
  echo "Frontend:   ${RESOLVED_FRONTEND_IMAGE} (rev ${fe_rev:-unlabeled})"
  echo "Postgres:   ${POSTGRES_IMAGE}"
  echo "Validation PASSED (0 errors)."
}

cmd_verify_manifest() {
  local manifest_path=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --manifest) manifest_path="${2:?Missing path after --manifest}"; shift 2 ;;
      *) echo "Unknown verify-manifest option: $1" >&2; exit 1 ;;
    esac
  done
  if [[ -z "$manifest_path" ]]; then
    echo "Error: verify-manifest requires --manifest PATH." >&2
    exit 1
  fi
  if [[ ! -f "$manifest_path" ]]; then
    echo "Error: Manifest not found: ${manifest_path}" >&2
    exit 1
  fi
  local bundle_dir sums_file
  bundle_dir="$(cd "$(dirname "$manifest_path")" && pwd)"
  sums_file="${bundle_dir}/SHA256SUMS"
  if [[ ! -f "$sums_file" ]]; then
    echo "Error: Companion SHA256SUMS file not found next to manifest: ${sums_file}" >&2
    exit 1
  fi
  (cd "$bundle_dir" && sha256sum -c "SHA256SUMS")
  # Also cross-check RELEASE_MANIFEST.json files_sha256 entries against actual files on disk
  local rel expected actual
  while IFS=$'\t' read -r rel expected; do
    [[ -z "$rel" ]] && continue
    if [[ ! -f "${bundle_dir}/${rel}" ]]; then
      echo "Error: Manifest lists missing file: ${rel}" >&2
      exit 1
    fi
    actual="$(sha256sum "${bundle_dir}/${rel}" | awk '{print $1}')"
    if [[ "$actual" != "$expected" ]]; then
      echo "Error: Manifest checksum mismatch for '${rel}' (expected ${expected}, actual ${actual})." >&2
      exit 1
    fi
  done < <(
    awk '
      /"files_sha256"/ { in_files=1; next }
      in_files && /}/ { in_files=0; next }
      in_files && /:/ {
        gsub(/^[ \t]+"|",?[ \t]*$/, "", $0)
        split($0, a, /"[ \t]*:[ \t]*"/)
        if (a[1] != "" && a[2] != "") printf "%s\t%s\n", a[1], a[2]
      }
    ' "$manifest_path"
  )
  echo "Bundle integrity verified: ${manifest_path}"
}

case "$CMD" in
  validate)
    cmd_validate "$@"
    ;;

  verify-manifest)
    cmd_verify_manifest "$@"
    ;;

  build)
    require_repo_root
    REV=""
    FORCE_REBUILD=0
    while [[ $# -gt 0 ]]; do
      case "$1" in
        --rev) REV="${2:?Missing git ref}"; shift 2 ;;
        --force-rebuild) FORCE_REBUILD=1; shift ;;
        *) echo "Unknown build option: $1" >&2; exit 1 ;;
      esac
    done
    if [[ -z "$REV" ]]; then
      echo "Error: build requires --rev <git-ref> (e.g., 7bdfe2e)." >&2
      exit 1
    fi
    FULL_SHA="$(git -C "$REPO_ROOT" rev-parse --verify "${REV}^{commit}")"
    SHORT_SHA="$(git -C "$REPO_ROOT" rev-parse --short "$FULL_SHA")"
    TAG="rev-${SHORT_SHA}"
    if [[ "$FORCE_REBUILD" -eq 0 ]]; then
      if docker image inspect "pip-backend:${TAG}" >/dev/null 2>&1 || docker image inspect "pip-frontend:${TAG}" >/dev/null 2>&1; then
        echo "Error: Revision-pinned image tag '${TAG}' already exists. Refusing to overwrite without --force-rebuild." >&2
        exit 1
      fi
    fi
    TMP_BUILD="$(mktemp -d)"
    trap 'rm -rf "$TMP_BUILD"' EXIT
    echo "Exporting clean git archive of $FULL_SHA into $TMP_BUILD..."
    git -C "$REPO_ROOT" archive --format=tar "$FULL_SHA" | tar -x -C "$TMP_BUILD"
    echo "Building pip-backend:${TAG}..."
    docker build \
      --label "org.opencontainers.image.revision=${FULL_SHA}" \
      --label "pip.source_ref=${REV}" \
      -t "pip-backend:${TAG}" \
      "$TMP_BUILD/backend"
    echo "Building pip-frontend:${TAG}..."
    docker build \
      --label "org.opencontainers.image.revision=${FULL_SHA}" \
      --label "pip.source_ref=${REV}" \
      -t "pip-frontend:${TAG}" \
      "$TMP_BUILD/frontend"
    BACKEND_IMG_ID="$(docker image inspect "pip-backend:${TAG}" --format '{{.Id}}')"
    FRONTEND_IMG_ID="$(docker image inspect "pip-frontend:${TAG}" --format '{{.Id}}')"
    echo "Built immutable images:"
    echo "  pip-backend:${TAG}  (revision ${FULL_SHA}, id ${BACKEND_IMG_ID})"
    echo "  pip-frontend:${TAG} (revision ${FULL_SHA}, id ${FRONTEND_IMG_ID})"
    ;;

  package-release)
    require_repo_root
    REV=""
    OUT_DIR=""
    INCLUDE_IMAGES=1
    while [[ $# -gt 0 ]]; do
      case "$1" in
        --rev) REV="${2:?Missing git ref}"; shift 2 ;;
        --output-dir) OUT_DIR="${2:?Missing output dir}"; shift 2 ;;
        --no-images) INCLUDE_IMAGES=0; shift ;;
        *) echo "Unknown package-release option: $1" >&2; exit 1 ;;
      esac
    done
    if [[ -z "$REV" || -z "$OUT_DIR" ]]; then
      echo "Error: package-release requires --rev <git-ref> and --output-dir PATH." >&2
      exit 1
    fi
    FULL_SHA="$(git -C "$REPO_ROOT" rev-parse --verify "${REV}^{commit}")"
    SHORT_SHA="$(git -C "$REPO_ROOT" rev-parse --short "$FULL_SHA")"
    TAG="rev-${SHORT_SHA}"
    BE_IMG="pip-backend:${TAG}"
    FE_IMG="pip-frontend:${TAG}"

    BE_ID="$(docker image inspect "$BE_IMG" --format '{{.Id}}' 2>/dev/null || true)"
    FE_ID="$(docker image inspect "$FE_IMG" --format '{{.Id}}' 2>/dev/null || true)"
    if [[ -z "$BE_ID" || -z "$FE_ID" ]]; then
      echo "Error: Built images ${BE_IMG} and ${FE_IMG} must exist locally before packaging. Run 'build --rev ${REV}' first." >&2
      exit 1
    fi
    BE_OCI_REV="$(docker image inspect "$BE_IMG" --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}')"
    FE_OCI_REV="$(docker image inspect "$FE_IMG" --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}')"
    if [[ "$BE_OCI_REV" != "$FULL_SHA" || "$FE_OCI_REV" != "$FULL_SHA" ]]; then
      echo "Error: Built image OCI revision labels (backend=${BE_OCI_REV}, frontend=${FE_OCI_REV}) do not match commit ${FULL_SHA}." >&2
      exit 1
    fi
    BE_ARCH="$(docker image inspect "$BE_IMG" --format '{{.Architecture}}')"
    BE_DIGEST="$(docker image inspect "$BE_IMG" --format '{{if .RepoDigests}}{{index .RepoDigests 0}}{{end}}')"
    FE_DIGEST="$(docker image inspect "$FE_IMG" --format '{{if .RepoDigests}}{{index .RepoDigests 0}}{{end}}')"
    ALEMBIC_HEAD="$(get_image_alembic_head "$BE_IMG")"
    if [[ -z "$ALEMBIC_HEAD" ]]; then
      echo "Error: Could not determine Alembic head from ${BE_IMG}." >&2
      exit 1
    fi

    mkdir -p "$OUT_DIR"
    TMP_STAGE="$(mktemp -d)"
    trap 'rm -rf "$TMP_STAGE"' EXIT
    BUNDLE_DIR="${TMP_STAGE}/pip-release-${TAG}"
    mkdir -p "${BUNDLE_DIR}/deploy"

    # Extract strictly committed deploy/ops assets via git archive (zero uncommitted/sensitive files)
    git -C "$REPO_ROOT" archive --format=tar "$FULL_SHA" \
      deploy/ops/docker-compose.ops.yml \
      deploy/ops/docker-compose.shared-oidc.yml \
      deploy/ops/nginx.ops.conf.template \
      deploy/ops/nginx.shared-oidc.conf.template \
      deploy/ops/pip-ops.sh \
      deploy/ops/.env.ops.example \
      deploy/ops/INSTALL.md \
      | tar -x --strip-components=2 -C "${BUNDLE_DIR}/deploy"
    chmod 0755 "${BUNDLE_DIR}/deploy/pip-ops.sh"
    mv "${BUNDLE_DIR}/deploy/INSTALL.md" "${BUNDLE_DIR}/INSTALL.md"

    if [[ "$INCLUDE_IMAGES" -eq 1 ]]; then
      mkdir -p "${BUNDLE_DIR}/images"
      echo "Saving ${BE_IMG}..."
      docker save "$BE_IMG" | gzip -n > "${BUNDLE_DIR}/images/pip-backend-${TAG}.tar.gz"
      echo "Saving ${FE_IMG}..."
      docker save "$FE_IMG" | gzip -n > "${BUNDLE_DIR}/images/pip-frontend-${TAG}.tar.gz"
      if docker image inspect "$DEFAULT_POSTGRES_IMAGE" >/dev/null 2>&1; then
        echo "Saving ${DEFAULT_POSTGRES_IMAGE}..."
        docker save "$DEFAULT_POSTGRES_IMAGE" | gzip -n > "${BUNDLE_DIR}/images/postgres-17-alpine.tar.gz"
      else
        echo "Error: Pinned PostgreSQL image '${DEFAULT_POSTGRES_IMAGE}' not available locally for self-contained archive." >&2
        exit 1
      fi
    fi

    # Build SHA256SUMS for all bundle payload files (excluding RELEASE_MANIFEST.json & SHA256SUMS)
    (
      cd "$BUNDLE_DIR"
      find . -type f ! -name 'RELEASE_MANIFEST.json' ! -name 'SHA256SUMS' | LC_ALL=C sort | sed 's|^\./||' | xargs sha256sum > SHA256SUMS
    )

    PG_ID="$(docker image inspect "$DEFAULT_POSTGRES_IMAGE" --format '{{.Id}}' 2>/dev/null || true)"
    PG_DIGEST="$(docker image inspect "$DEFAULT_POSTGRES_IMAGE" --format '{{if .RepoDigests}}{{index .RepoDigests 0}}{{end}}' 2>/dev/null || true)"
    # Generate machine-readable RELEASE_MANIFEST.json via container Python stdin/stdout (UID-independent)
    docker run --rm -i \
      -e FULL_SHA="$FULL_SHA" \
      -e TAG="$TAG" \
      -e BE_IMG="$BE_IMG" \
      -e FE_IMG="$FE_IMG" \
      -e BE_ID="$BE_ID" \
      -e FE_ID="$FE_ID" \
      -e BE_OCI_REV="$BE_OCI_REV" \
      -e FE_OCI_REV="$FE_OCI_REV" \
      -e BE_DIGEST="$BE_DIGEST" \
      -e FE_DIGEST="$FE_DIGEST" \
      -e BE_ARCH="$BE_ARCH" \
      -e ALEMBIC_HEAD="$ALEMBIC_HEAD" \
      -e PG_IMAGE="$DEFAULT_POSTGRES_IMAGE" \
      -e PG_ID="$PG_ID" \
      -e PG_DIGEST="$PG_DIGEST" \
      -e INCLUDE_IMAGES="$INCLUDE_IMAGES" \
      --entrypoint python "$BE_IMG" -c '
import datetime, json, os, sys
checksums = {}
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    digest, rel = line.split(None, 1)
    checksums[rel] = digest
manifest = {
    "schema_version": "1",
    "generated_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "release_tag": os.environ["TAG"],
    "git_sha": os.environ["FULL_SHA"],
    "platform_architecture": os.environ["BE_ARCH"],
    "expected_alembic_head": os.environ["ALEMBIC_HEAD"],
    "distribution_mode": "portable_image_archives" if os.environ["INCLUDE_IMAGES"] == "1" else "registry_reference",
    "prerequisites": {
        "os": "linux",
        "min_docker_compose_version": "2.20.0",
        "host_dev_toolchain_required": False,
        "supported_profiles": ["trusted_loopback", "synthetic_local", "shared_oidc"],
        "shared_oidc_requires_external_tls_terminator": True,
    },
    "images": {
        "backend": {
            "reference": os.environ["BE_IMG"],
            "oci_revision": os.environ["BE_OCI_REV"],
            "local_image_id": os.environ["BE_ID"],
            "registry_digest": os.environ["BE_DIGEST"] or None,
        },
        "frontend": {
            "reference": os.environ["FE_IMG"],
            "oci_revision": os.environ["FE_OCI_REV"],
            "local_image_id": os.environ["FE_ID"],
            "registry_digest": os.environ["FE_DIGEST"] or None,
        },
        "postgres": {
            "reference": os.environ["PG_IMAGE"],
            "local_image_id": os.environ["PG_ID"] or None,
            "registry_digest": os.environ["PG_DIGEST"] or None,
            "major_version": 17,
        },
    },
    "files_sha256": checksums,
}
json.dump(manifest, sys.stdout, indent=2)
sys.stdout.write("\n")
' < "${BUNDLE_DIR}/SHA256SUMS" > "${BUNDLE_DIR}/RELEASE_MANIFEST.json"
    # Include RELEASE_MANIFEST.json itself in SHA256SUMS
    (cd "$BUNDLE_DIR" && sha256sum RELEASE_MANIFEST.json >> SHA256SUMS)

    ARCHIVE_PATH="$(cd "$OUT_DIR" && pwd)/pip-release-${TAG}.tar.gz"
    tar -czf "$ARCHIVE_PATH" -C "$TMP_STAGE" "pip-release-${TAG}"
    (cd "$(dirname "$ARCHIVE_PATH")" && sha256sum "$(basename "$ARCHIVE_PATH")" > "$(basename "$ARCHIVE_PATH").sha256")
    echo "Release bundle created:"
    echo "  Archive:  ${ARCHIVE_PATH} ($(wc -c < "$ARCHIVE_PATH" | tr -d '[:space:]') bytes)"
    echo "  Checksum: ${ARCHIVE_PATH}.sha256 ($(awk '{print $1}' "${ARCHIVE_PATH}.sha256"))"
    echo "  Alembic:  ${ALEMBIC_HEAD}"
    ;;

  up)
    ALLOW_COMPAT_ROLLBACK=0
    while [[ $# -gt 0 ]]; do
      case "$1" in
        --allow-verified-compatible-rollback) ALLOW_COMPAT_ROLLBACK=1; shift ;;
        *) echo "Unknown up option: $1" >&2; exit 1 ;;
      esac
    done
    require_env
    check_file_mode_strict "$OPS_ENV_FILE" "Operational env file"
    check_profile_and_network_safety
    check_required_and_placeholders
    TAG_BE_ID="$(docker image inspect "$RESOLVED_BACKEND_IMAGE" --format '{{.Id}}' 2>/dev/null || true)"
    if [[ -z "$TAG_BE_ID" ]]; then
      echo "Error: Configured backend image not available locally: ${RESOLVED_BACKEND_IMAGE}" >&2
      exit 1
    fi
    RUN_WK_CID="$(dc --profile worker ps -q worker 2>/dev/null || true)"
    if [[ -n "$RUN_WK_CID" ]]; then
      RUN_WK_ID="$(docker inspect "$RUN_WK_CID" --format '{{.Image}}' 2>/dev/null || true)"
      if [[ "$RUN_WK_ID" != "$TAG_BE_ID" ]]; then
        echo "Error: Active synchronization worker (${RUN_WK_CID}) is running an incompatible image (${RUN_WK_ID} != ${TAG_BE_ID})." >&2
        echo "Quiesce the worker first via 'pip-ops.sh --env-file ${OPS_ENV_FILE} worker-down' before upgrading." >&2
        exit 1
      fi
    fi
    check_schema_compatibility "up" "$ALLOW_COMPAT_ROLLBACK"
    if [[ "$ALLOW_COMPAT_ROLLBACK" -eq 1 ]]; then
      # Verified compatible rollback skips migrate (DB is ahead of rolled-back image)
      dc up -d --no-deps backend frontend
    else
      dc up -d
    fi
    ;;

  down)
    require_env
    dc --profile worker down
    ;;

  worker-up)
    ALLOW_COMPAT_ROLLBACK=0
    while [[ $# -gt 0 ]]; do
      case "$1" in
        --allow-verified-compatible-rollback) ALLOW_COMPAT_ROLLBACK=1; shift ;;
        *) echo "Unknown worker-up option: $1" >&2; exit 1 ;;
      esac
    done
    require_env
    check_file_mode_strict "$OPS_ENV_FILE" "Operational env file"
    check_profile_and_network_safety
    check_required_and_placeholders
    check_worker_dirs_and_credentials
    TAG_BE_ID="$(docker image inspect "$RESOLVED_BACKEND_IMAGE" --format '{{.Id}}' 2>/dev/null || true)"
    if [[ -z "$TAG_BE_ID" ]]; then
      echo "Error: Configured backend image not available locally: ${RESOLVED_BACKEND_IMAGE}" >&2
      exit 1
    fi
    RUN_BE_CID="$(dc ps -q backend 2>/dev/null || true)"
    if [[ -n "$RUN_BE_CID" ]]; then
      RUN_BE_ID="$(docker inspect "$RUN_BE_CID" --format '{{.Image}}' 2>/dev/null || true)"
      if [[ "$RUN_BE_ID" != "$TAG_BE_ID" ]]; then
        echo "Error: Running backend (${RUN_BE_ID}) does not match configured worker image (${TAG_BE_ID}). Upgrade backend via 'up' first." >&2
        exit 1
      fi
    fi
    check_schema_compatibility "worker-up" "$ALLOW_COMPAT_ROLLBACK"
    if [[ "$ALLOW_COMPAT_ROLLBACK" -eq 1 ]]; then
      dc --profile worker up -d --no-deps worker
    else
      dc --profile worker up -d worker
    fi
    ;;

  worker-down)
    require_env
    dc --profile worker stop worker
    dc --profile worker rm -f worker
    ;;

  migrate)
    require_env
    check_file_mode_strict "$OPS_ENV_FILE" "Operational env file"
    check_profile_and_network_safety
    RUN_WK_CID="$(dc --profile worker ps -q worker 2>/dev/null || true)"
    if [[ -n "$RUN_WK_CID" ]]; then
      echo "Error: Synchronization worker container is running (${RUN_WK_CID})." >&2
      echo "Stop the worker first via 'pip-ops.sh --env-file ${OPS_ENV_FILE} worker-down' before running schema migrations." >&2
      exit 1
    fi
    check_schema_compatibility "migrate" 0
    dc run --rm migrate
    ;;

  cli)
    require_env
    SUBCMD="${1:-}"
    case "$SUBCMD" in
      import-woocommerce|configure-source-hosts|backfill-product-images|\
      sanitize-woocommerce-payloads|sync-woocommerce-metadata|\
      sync-bootstrap|sync-status|sync-plan|sync-enqueue|\
      sync-worker|sync-enable|sync-disable|sync-configure|\
      sync-localization-snapshot|sync-localization-rest|import-gsc-wpml-aliases|\
      reconcile-candidates|accept-candidate|reject-candidate|split-product|\
      gsc-auth|gsc-sites|import-gsc-live|\
      configure-ga4-property|import-ga4-live|\
      configure-ads-account|import-ads-live|\
      revoke-user-sessions|purge-auth-sessions)
        ;;
      -h|--help)
        if [[ $# -ne 1 ]]; then
          echo "Error: Refusing extra arguments with $SUBCMD on operational CLI." >&2
          exit 1
        fi
        ;;
      *)
        echo "Error: Subcommand '${SUBCMD}' is not permitted on the operational PIP CLI." >&2
        echo "Synthetic/demo/fixture/eval/MCP commands (e.g., seed-demo, import-fixture, import-ga4-report, seed-analytics-properties, evaluate-*, serve-mcp) are blocked." >&2
        exit 1
        ;;
    esac
    dc --profile cli run --rm cli "$@"
    ;;

  status)
    require_env
    echo "=== PIP Operational Instance Status ==="
    echo "Compose project: ${COMPOSE_PROJECT_NAME}"
    echo "Profile:         ${PIP_DEPLOYMENT_PROFILE}"
    echo "Backend image:   ${RESOLVED_BACKEND_IMAGE}"
    echo "Frontend image:  ${RESOLVED_FRONTEND_IMAGE}"
    echo "Postgres image:  ${POSTGRES_IMAGE}"
    TAG_BE_ID="$(docker image inspect "$RESOLVED_BACKEND_IMAGE" --format '{{.Id}}' 2>/dev/null || echo 'unknown')"
    TAG_FE_ID="$(docker image inspect "$RESOLVED_FRONTEND_IMAGE" --format '{{.Id}}' 2>/dev/null || echo 'unknown')"
    RUN_BE_CID="$(dc ps -q backend 2>/dev/null || true)"
    RUN_FE_CID="$(dc ps -q frontend 2>/dev/null || true)"
    RUN_WK_CID="$(dc --profile worker ps -q worker 2>/dev/null || true)"
    RUN_BE_ID="$(if [[ -n "$RUN_BE_CID" ]]; then docker inspect "$RUN_BE_CID" --format '{{.Image}}' 2>/dev/null; else echo 'not-running'; fi)"
    RUN_FE_ID="$(if [[ -n "$RUN_FE_CID" ]]; then docker inspect "$RUN_FE_CID" --format '{{.Image}}' 2>/dev/null; else echo 'not-running'; fi)"
    RUN_WK_ID="$(if [[ -n "$RUN_WK_CID" ]]; then docker inspect "$RUN_WK_CID" --format '{{.Image}}' 2>/dev/null; else echo 'not-running'; fi)"
    RUN_BE_REV="$(if [[ -n "$RUN_BE_CID" ]]; then docker inspect "$RUN_BE_CID" --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' 2>/dev/null; else echo 'not-running'; fi)"
    RUN_FE_REV="$(if [[ -n "$RUN_FE_CID" ]]; then docker inspect "$RUN_FE_CID" --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' 2>/dev/null; else echo 'not-running'; fi)"
    RUN_WK_REV="$(if [[ -n "$RUN_WK_CID" ]]; then docker inspect "$RUN_WK_CID" --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' 2>/dev/null; else echo 'not-running'; fi)"
    echo "Backend rev:     ${RUN_BE_REV}"
    echo "Backend img ID:  ${RUN_BE_ID} (configured: ${TAG_BE_ID})"
    echo "Frontend rev:    ${RUN_FE_REV}"
    echo "Frontend img ID: ${RUN_FE_ID} (configured: ${TAG_FE_ID})"
    echo "Worker rev:      ${RUN_WK_REV}"
    echo "Worker img ID:   ${RUN_WK_ID} (configured: ${TAG_BE_ID})"
    if [[ "$RUN_BE_ID" != "$TAG_BE_ID" || "$RUN_FE_ID" != "$TAG_FE_ID" ]]; then
      echo "WARNING: Running container image ID differs from configured image reference!"
    fi
    if [[ -n "$RUN_WK_CID" && "$RUN_WK_ID" != "$TAG_BE_ID" ]]; then
      echo "WARNING: Running worker image ID differs from configured backend image reference!"
    fi
    echo "Frontend URL:    http://${FRONTEND_BIND_HOST}:${FRONTEND_PORT}"
    echo "Backend URL:     http://${BACKEND_BIND_HOST}:${BACKEND_PORT} (AUTH_MODE=token)"
    echo "Database:        ${POSTGRES_DB} (internal network only)"
    echo ""
    dc ps
    echo ""
    echo "Liveness:  $(curl -fsS "http://${BACKEND_BIND_HOST}:${BACKEND_PORT}/api/v1/health/live" || echo 'UNREACHABLE')"
    echo "Readiness: $(curl -fsS "http://${BACKEND_BIND_HOST}:${BACKEND_PORT}/api/v1/health/ready" || echo 'UNREACHABLE')"
    ACTUAL_ALEMBIC="$(dc exec -T backend alembic current 2>/dev/null | awk '{print $1}' | tail -n 1 || echo 'unknown')"
    EXPECTED_ALEMBIC="$(dc exec -T backend alembic heads 2>/dev/null | awk '{print $1}' | head -n 1 || echo 'unknown')"
    SCHEMA_STATE="UNKNOWN"
    if [[ "$ACTUAL_ALEMBIC" != "unknown" && "$EXPECTED_ALEMBIC" != "unknown" ]]; then
      if [[ "$ACTUAL_ALEMBIC" == "$EXPECTED_ALEMBIC" ]]; then
        SCHEMA_STATE="MATCH"
      else
        SCHEMA_STATE="MISMATCH (actual=${ACTUAL_ALEMBIC}, image_head=${EXPECTED_ALEMBIC} — verify upgrade or restore backup for rollback)"
      fi
    fi
    echo "Alembic:   actual=${ACTUAL_ALEMBIC} expected=${EXPECTED_ALEMBIC} status=${SCHEMA_STATE}"
    echo "Sources:   $(dc exec -T postgres sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "SELECT COALESCE(string_agg(code, '\'', '\'' ORDER BY code), '\''(none)'\'') FROM source_systems;"' 2>/dev/null || echo 'unknown')"
    ;;

  backup)
    require_env
    OUTPUT=""
    while [[ $# -gt 0 ]]; do
      case "$1" in
        --output) OUTPUT="${2:?Missing output path}"; shift 2 ;;
        *) echo "Unknown backup option: $1" >&2; exit 1 ;;
      esac
    done
    TARGET_DB="${POSTGRES_DB}"
    TS="$(date -u +%Y%m%dT%H%M%SZ)"
    if [[ -z "$OUTPUT" ]]; then
      OUTPUT="${OPS_BACKUPS_DIR:?OPS_BACKUPS_DIR required}/pip_${TARGET_DB}_${TS}.dump"
    fi
    mkdir -p "$(dirname "$OUTPUT")"
    chmod 700 "$(dirname "$OUTPUT")"
    TMP_OUT="${OUTPUT}.tmp"
    trap 'rm -f "$TMP_OUT"' EXIT
    umask 077
    dc exec -T postgres sh -c \
      'PGPASSWORD="$POSTGRES_PASSWORD" exec pg_dump -U "$POSTGRES_USER" -d "$1" -Fc --no-owner --no-privileges --exclude-table-data=public.auth_sessions --exclude-table-data=public.auth_oidc_flows --lock-wait-timeout=15000' \
      _ "$TARGET_DB" > "$TMP_OUT"
    TOC_COUNT="$(dc exec -T postgres pg_restore --list < "$TMP_OUT" | grep -cvE '^(;|$)' || true)"
    if [[ "$TOC_COUNT" -eq 0 ]]; then
      echo "Error: Backup archive failed pg_restore --list validation." >&2
      exit 1
    fi
    mv "$TMP_OUT" "$OUTPUT"
    chmod 600 "$OUTPUT"
    (cd "$(dirname "$OUTPUT")" && sha256sum "$(basename "$OUTPUT")" > "$(basename "$OUTPUT").sha256")
    chmod 600 "${OUTPUT}.sha256"
    echo "Backup complete:"
    echo "  Database:    ${TARGET_DB}"
    echo "  Archive:     ${OUTPUT} ($(wc -c < "$OUTPUT" | tr -d '[:space:]') bytes, mode 600)"
    echo "  Checksum:    ${OUTPUT}.sha256 ($(awk '{print $1}' "${OUTPUT}.sha256"))"
    echo "  TOC entries: ${TOC_COUNT}"
    ;;

  restore)
    require_env
    INPUT=""
    CONFIRM_EMPTY=0
    while [[ $# -gt 0 ]]; do
      case "$1" in
        --input) INPUT="${2:?Missing input path}"; shift 2 ;;
        --confirm-empty-db) CONFIRM_EMPTY=1; shift ;;
        *) echo "Unknown restore option: $1" >&2; exit 1 ;;
      esac
    done
    if [[ -z "$INPUT" || ! -f "$INPUT" ]]; then
      echo "Error: Backup archive not found: ${INPUT:-<missing>}" >&2
      exit 1
    fi
    if [[ "$CONFIRM_EMPTY" -ne 1 ]]; then
      echo "Error: Primary database restore requires explicit --confirm-empty-db flag." >&2
      exit 1
    fi
    # Refuse if backend, frontend, or worker containers are running for this project
    for svc in backend frontend worker; do
      cid="$(dc --profile worker ps -q "$svc" 2>/dev/null || true)"
      if [[ -n "$cid" ]]; then
        echo "Error: Service '${svc}' is running (${cid}). Stop application/worker containers via 'down' before restoring primary DB." >&2
        exit 1
      fi
    done
    # Verify archive checksum if companion .sha256 exists
    if [[ -f "${INPUT}.sha256" ]]; then
      (cd "$(dirname "$INPUT")" && sha256sum -c "$(basename "${INPUT}.sha256")")
    fi
    # Ensure postgres service is up and healthy (without starting backend/worker)
    dc up -d --wait postgres
    # Verify archive TOC structure
    TOC_COUNT="$(dc exec -T postgres pg_restore --list < "$INPUT" | grep -cvE '^(;|$)' || true)"
    if [[ "$TOC_COUNT" -eq 0 ]]; then
      echo "Error: Backup archive failed pg_restore --list validation." >&2
      exit 1
    fi
    # Refuse populated target database across ALL non-system objects (never drop/recreate primary DB)
    EXISTING_OBJECTS="$(dc exec -T postgres sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "
      SELECT (
        (SELECT count(*) FROM information_schema.tables WHERE table_schema NOT IN ('\''pg_catalog'\'', '\''information_schema'\''))
        + (SELECT count(*) FROM information_schema.sequences WHERE sequence_schema NOT IN ('\''pg_catalog'\'', '\''information_schema'\''))
        + (SELECT count(*) FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace WHERE n.nspname NOT IN ('\''pg_catalog'\'', '\''information_schema'\'') AND t.typtype = '\''e'\'')
        + (SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname NOT IN ('\''pg_catalog'\'', '\''information_schema'\''))
      );"' | tr -d '[:space:]')"
    if [[ "${EXISTING_OBJECTS:-0}" -gt 0 ]]; then
      echo "Error: Target primary database '${POSTGRES_DB}' is not empty (${EXISTING_OBJECTS} non-system database objects found). Refusing destructive overwrite." >&2
      exit 1
    fi
    # Atomic restore into genuinely empty primary database (--single-transaction prevents partial state on failure)
    dc exec -T postgres sh -c \
      'PGPASSWORD="$POSTGRES_PASSWORD" exec pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --single-transaction --no-owner --no-privileges --exit-on-error' \
      < "$INPUT"
    # Purge restored browser sessions and OIDC flows so historical sessions can never be resurrected.
    # Fail closed: if the purge or post-purge zero-row check fails, quarantine the restored schema
    # so a subsequent 'up' cannot start an installation with resurrected sessions.
    if ! dc exec -T postgres sh -c \
      'PGPASSWORD="$POSTGRES_PASSWORD" psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -c "DO \$\$ BEGIN IF to_regclass('\''public.auth_sessions'\'') IS NOT NULL THEN TRUNCATE TABLE public.auth_sessions; END IF; IF to_regclass('\''public.auth_oidc_flows'\'') IS NOT NULL THEN TRUNCATE TABLE public.auth_oidc_flows; END IF; END \$\$;"' >/dev/null; then
      echo "Error: Post-restore authentication session/flow purge failed; quarantining restored database schema." >&2
      dc exec -T postgres sh -c \
        'PGPASSWORD="$POSTGRES_PASSWORD" psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -c "DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public;"' >/dev/null 2>&1 || true
      exit 1
    fi
    RESTORED_AUTH_ROWS="$(dc exec -T postgres sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "
      SELECT
        COALESCE((CASE WHEN to_regclass('\''public.auth_sessions'\'') IS NOT NULL THEN (SELECT count(*) FROM public.auth_sessions) ELSE 0 END), 0)
        + COALESCE((CASE WHEN to_regclass('\''public.auth_oidc_flows'\'') IS NOT NULL THEN (SELECT count(*) FROM public.auth_oidc_flows) ELSE 0 END), 0);"' | tr -d '[:space:]')"
    if [[ "${RESTORED_AUTH_ROWS:-1}" -ne 0 ]]; then
      echo "Error: Post-restore authentication state is non-empty (${RESTORED_AUTH_ROWS} rows); quarantining restored database schema." >&2
      dc exec -T postgres sh -c \
        'PGPASSWORD="$POSTGRES_PASSWORD" psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -c "DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public;"' >/dev/null 2>&1 || true
      exit 1
    fi
    REV_OUT="$(dc exec -T postgres sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "SELECT version_num FROM alembic_version;"' | tr -d '[:space:]')"
    TBL_COUNT="$(dc exec -T postgres sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "SELECT count(*) FROM information_schema.tables WHERE table_schema = '\''public'\'';"' | tr -d '[:space:]')"
    ENABLED_POLICIES="$(dc exec -T postgres sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "SELECT count(*) FROM sync_dataset_states WHERE enabled = true;"' 2>/dev/null | tr -d '[:space:]' || echo 'n/a')"
    WK_RUNTIME="$(dc exec -T postgres sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "SELECT COALESCE(string_agg(status, '\'', '\''), '\''none'\'') FROM sync_worker_runtime;"' 2>/dev/null | tr -d '[:space:]' || echo 'n/a')"
    echo "Primary database restore succeeded (atomic single-transaction):"
    echo "  Target DB:         ${POSTGRES_DB}"
    echo "  Alembic version:   ${REV_OUT}"
    echo "  Public tables:     ${TBL_COUNT}"
    echo "  Enabled policies:  ${ENABLED_POLICIES}"
    echo "  Restored worker:   ${WK_RUNTIME} (historical DB state only; never establishes live availability)"
    echo "  Worker container:  NOT started (never run worker-up on a restored copy while another live instance is active)."
    ;;

  restore-verify)
    require_env
    INPUT=""
    TARGET_DB=""
    DROP_AFTER=0
    while [[ $# -gt 0 ]]; do
      case "$1" in
        --input) INPUT="${2:?Missing input path}"; shift 2 ;;
        --target-db) TARGET_DB="${2:?Missing target db}"; shift 2 ;;
        --drop-after) DROP_AFTER=1; shift ;;
        *) echo "Unknown restore-verify option: $1" >&2; exit 1 ;;
      esac
    done
    if [[ -z "$INPUT" || ! -f "$INPUT" ]]; then
      echo "Error: Backup archive not found: $INPUT" >&2
      exit 1
    fi
    if [[ -z "$TARGET_DB" || ! "$TARGET_DB" =~ ^[a-zA-Z_][a-zA-Z0-9_]*$ ]]; then
      echo "Error: Valid --target-db identifier required." >&2
      exit 1
    fi
    if [[ "$TARGET_DB" == "$POSTGRES_DB" ]]; then
      echo "Error: Refusing to restore-verify over operational primary DB '$POSTGRES_DB'." >&2
      exit 1
    fi
    if [[ -f "${INPUT}.sha256" ]]; then
      (cd "$(dirname "$INPUT")" && sha256sum -c "$(basename "${INPUT}.sha256")")
    fi
    dc exec -T postgres sh -c \
      'PGPASSWORD="$POSTGRES_PASSWORD" psql -U "$POSTGRES_USER" -d postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS \"'"$TARGET_DB"'\";" -c "CREATE DATABASE \"'"$TARGET_DB"'\";"'
    dc exec -T postgres sh -c \
      'PGPASSWORD="$POSTGRES_PASSWORD" exec pg_restore -U "$POSTGRES_USER" -d "$1" --no-owner --no-privileges --exit-on-error' \
      _ "$TARGET_DB" < "$INPUT"
    REV_OUT="$(dc exec -T postgres sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" psql -U "$POSTGRES_USER" -d "$1" -tAc "SELECT version_num FROM alembic_version;"' _ "$TARGET_DB")"
    TBL_COUNT="$(dc exec -T postgres sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" psql -U "$POSTGRES_USER" -d "$1" -tAc "SELECT count(*) FROM information_schema.tables WHERE table_schema = '\''public'\'';"' _ "$TARGET_DB")"
    echo "Isolated restore verification succeeded:"
    echo "  Scratch DB:     ${TARGET_DB}"
    echo "  Alembic head:   ${REV_OUT}"
    echo "  Public tables:  ${TBL_COUNT}"
    if [[ "$DROP_AFTER" -eq 1 ]]; then
      dc exec -T postgres sh -c \
        'PGPASSWORD="$POSTGRES_PASSWORD" psql -U "$POSTGRES_USER" -d postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS \"'"$TARGET_DB"'\";"'
      echo "  Cleanup:        Dropped scratch DB '${TARGET_DB}'."
    fi
    ;;

  retention)
    require_env
    KEEP_DAILY=14
    APPLY=0
    while [[ $# -gt 0 ]]; do
      case "$1" in
        --keep-daily) KEEP_DAILY="${2:?Missing count after --keep-daily}"; shift 2 ;;
        --apply) APPLY=1; shift ;;
        *) echo "Unknown retention option: $1" >&2; exit 1 ;;
      esac
    done
    if ! [[ "$KEEP_DAILY" =~ ^[1-9][0-9]*$ ]]; then
      echo "Error: --keep-daily must be a positive integer." >&2
      exit 1
    fi
    BDIR="${OPS_BACKUPS_DIR:?OPS_BACKUPS_DIR required}"
    if [[ ! -d "$BDIR" ]]; then
      echo "Error: OPS_BACKUPS_DIR does not exist: ${BDIR}" >&2
      exit 1
    fi

    protected_count=0
    invalid_count=0
    valid_routine=()

    # Sort newest first by filename timestamp (ISO-8601 UTC YYYYMMDDTHHMMSSZ)
    while IFS= read -r f; do
      [[ -z "$f" ]] && continue
      base="$(basename "$f")"
      # Protected milestone / pre / post / sanitized / env backups are NEVER pruned
      if [[ "$base" == *_pre_* || "$base" == *_post_* || "$base" == *_sanitized_* || "$base" == *_milestone_* || "$base" == env_* ]]; then
        protected_count=$((protected_count + 1))
        continue
      fi
      # Routine daily backup pattern: pip_<db>_YYYYMMDDTHHMMSSZ.dump
      if [[ "$base" =~ ^pip_.+_[0-9]{8}T[0-9]{6}Z\.dump$ ]]; then
        if [[ ! -s "$f" ]]; then
          echo "INVALID (empty, not counted as recovery point): ${base}"
          invalid_count=$((invalid_count + 1))
          continue
        fi
        if [[ -f "${f}.sha256" ]]; then
          if ! (cd "$BDIR" && sha256sum -c "$(basename "${f}.sha256")" >/dev/null 2>&1); then
            echo "INVALID (checksum mismatch, not counted as recovery point): ${base}"
            invalid_count=$((invalid_count + 1))
            continue
          fi
        fi
        valid_routine+=("$f")
      else
        protected_count=$((protected_count + 1))
      fi
    done < <(find "$BDIR" -maxdepth 1 -type f -name '*.dump' | LC_ALL=C sort -r)

    echo "=== PIP Backup Retention ($(if [[ "$APPLY" -eq 1 ]]; then echo 'APPLY'; else echo 'DRY-RUN'; fi)) ==="
    echo "Backup dir:         ${BDIR}"
    echo "Keep latest daily:  ${KEEP_DAILY}"
    echo "Protected dumps:    ${protected_count} (always preserved)"
    echo "Valid routine:      ${#valid_routine[@]}"
    echo "Invalid/incomplete: ${invalid_count} (never counted as valid recovery points)"

    prune_count=0
    idx=0
    for f in "${valid_routine[@]}"; do
      idx=$((idx + 1))
      if [[ "$idx" -gt "$KEEP_DAILY" ]]; then
        prune_count=$((prune_count + 1))
        if [[ "$APPLY" -eq 1 ]]; then
          rm -f "$f" "${f}.sha256"
          echo "PRUNED: $(basename "$f")"
        else
          echo "WOULD PRUNE: $(basename "$f")"
        fi
      fi
    done
    echo "Eligible to prune:  ${prune_count} (mode: $(if [[ "$APPLY" -eq 1 ]]; then echo 'APPLIED'; else echo 'DRY-RUN'; fi))"
    ;;

  *)
    echo "Unknown command: $CMD" >&2
    usage >&2
    exit 1
    ;;
esac
