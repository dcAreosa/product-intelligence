# Frontend Browser Regression & Accessibility Harness (`frontend/e2e/`)

Project-owned, version-controlled Playwright + `@axe-core/playwright` end-to-end verification suite for the Product Intelligence Platform (PIP) React frontend.

## Prerequisites

1. **Synthetic demo database** (never run against real/dev `product_intelligence` data):
   ```bash
   cd backend
   POSTGRES_DB=product_intelligence_mcp_demo uv run alembic upgrade head
   POSTGRES_DB=product_intelligence_mcp_demo uv run python -m product_intelligence.cli seed-demo --reset
   ```
2. **Local FastAPI backend** bound to loopback (`127.0.0.1:8001`):
   ```bash
   cd backend
   POSTGRES_DB=product_intelligence_mcp_demo uv run uvicorn product_intelligence.main:app --host 127.0.0.1 --port 8001
   ```
3. **Frontend Vite server** proxying `/api` to the local backend (`127.0.0.1:5175`):
   ```bash
   cd frontend
   BACKEND_PORT=8001 FRONTEND_PORT=5175 pnpm dev --host 127.0.0.1 --port 5175 --strictPort
   ```

## Running the Suite

```bash
cd frontend
pnpm test:e2e
```

### Environment Variables

| Variable                 | Default                                                                       | Purpose                                                              |
| :----------------------- | :---------------------------------------------------------------------------- | :------------------------------------------------------------------- |
| `E2E_BASE_URL`           | `http://127.0.0.1:5175`                                                       | Base URL of the running frontend server                              |
| `E2E_OUTPUT_DIR`         | `frontend/e2e-artifacts`                                                      | Gitignored directory for generated screenshots and `e2e-report.json` |
| `PLAYWRIGHT_CHROME_PATH` | Auto-detected (`/usr/bin/google-chrome` if present, else Playwright Chromium) | Explicit browser executable override                                 |

## Test Categories

Each scenario in `e2e-report.json` is explicitly tagged as either:

- `real-synthetic-api`: Runs end-to-end against the real FastAPI + PostgreSQL synthetic demo database with zero route interception.
- `controlled-interception`: Uses Playwright route interception solely for edge cases not seeded in the synthetic database (e.g., 401/503 HTTP errors, catalog-only store fixture, multi-page pagination, HTML entity decoding, and `ErrorBoundary` fault injection).
