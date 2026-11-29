#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

ensure_env() {
  if [[ ! -f .env ]]; then
    cp .env.example .env
    echo "Created .env from .env.example"
  fi
}

cmd_up() {
  ensure_env
  docker compose up -d postgres
}

cmd_up_full() {
  ensure_env
  docker compose --profile full up --build -d
}

cmd_down() {
  docker compose --profile full down
}

cmd_migrate() {
  ensure_env
  (cd backend && uv run alembic upgrade head)
}

cmd_import_fixture() {
  ensure_env
  (cd backend && uv run python -m product_intelligence.cli import-fixture "${1:-fixtures/woocommerce_products.json}")
}

cmd_seed_demo() {
  ensure_env
  (cd backend && uv run python -m product_intelligence.cli seed-demo)
}

cmd_dev() {
  cmd_up
  echo "Waiting for PostgreSQL to become healthy..."
  until [[ "$(docker inspect -f '{{.State.Health.Status}}' "$(docker compose ps -q postgres)")" == "healthy" ]]; do
    sleep 1
  done
  cmd_migrate

  echo "Starting FastAPI (http://127.0.0.1:8000) and Vite (http://127.0.0.1:5173)..."
  trap 'kill 0' EXIT INT TERM
  (cd backend && uv run uvicorn product_intelligence.main:app --reload --host "${BACKEND_HOST:-127.0.0.1}" --port "${BACKEND_PORT:-8000}") &
  (cd frontend && pnpm dev) &
  wait
}

cmd_test() {
  (cd backend && uv run pytest)
  (cd frontend && pnpm test)
}

cmd_lint() {
  (cd backend && uv run ruff check . && uv run ruff format --check .)
  (cd frontend && pnpm lint && pnpm format:check)
}

cmd_openapi_check() {
  (cd backend && uv run python -m product_intelligence.openapi_export --check)
  (cd frontend && pnpm check:api-types)
}

cmd_typecheck() {
  (cd backend && uv run pyright)
  (cd frontend && pnpm typecheck)
}

cmd_build() {
  (cd frontend && pnpm build)
}

cmd_audit() {
  echo "Running Python dependency audit (pip-audit)..."
  (cd backend && uv export --frozen --no-hashes --no-emit-project -o /tmp/pi-req.txt && uvx pip-audit -r /tmp/pi-req.txt --no-deps --disable-pip)
  rm -f /tmp/pi-req.txt
  echo "Running Node dependency audit (pnpm audit --audit-level=high)..."
  (cd frontend && pnpm audit --audit-level=high)
}

cmd_clean() {
  rm -rf \
    backend/.pytest_cache \
    backend/.ruff_cache \
    frontend/dist \
    frontend/.vite \
    frontend/node_modules/.tmp
  echo "Cleaned build and tool caches. (Database volumes preserved; use 'docker compose --profile full down -v' for explicit DB reset.)"
}

case "${1:-}" in
  dev) cmd_dev ;;
  up) cmd_up ;;
  up-full) cmd_up_full ;;
  down) cmd_down ;;
  test) cmd_test ;;
  lint) cmd_lint ;;
  typecheck) cmd_typecheck ;;
  openapi-check) cmd_openapi_check ;;
  migrate) cmd_migrate ;;
  import-fixture) cmd_import_fixture "${2:-}" ;;
  seed-demo) cmd_seed_demo ;;
  build) cmd_build ;;
  audit) cmd_audit ;;
  clean) cmd_clean ;;
  *)
    echo "Usage: $0 {dev|up|up-full|down|test|lint|typecheck|openapi-check|migrate|import-fixture|seed-demo|build|audit|clean}" >&2
    exit 1
    ;;
esac
