# Backend Agent Instructions (`backend/`)

Applies to all Python code, tests, CLI tools, and packaging under `backend/`.

- **Toolchain (`uv`):** Run commands with `cd backend && uv run ...` (`pyproject.toml` + committed `uv.lock`). Target Python 3.13 (`>=3.13,<3.14`).
- **Quality gates:** Keep `uv run ruff check .`, `uv run ruff format --check .`, `uv run pyright` (`typeCheckingMode = "strict"`), `uv run python -m product_intelligence.openapi_export --check`, and `uv run pytest` clean.
- **Layer enforcement:** AST tests in `backend/tests/unit/test_architecture_boundaries.py` automatically verify layer imports, `METRIC_REGISTRY` integrity, and AI tool schema strictness.
- **CLI vs. HTTP plane:** Data sync (`woocommerce`, `localization`, `ga4`, `gsc`, `ads`) and reconciliation mutations (`reconcile-candidates`, `accept-candidate`, `reject-candidate`, `split-product`) run via `python -m product_intelligence.cli`, never via HTTP endpoints.
- **Database test safety:** Integration tests require PostgreSQL (`TEST_POSTGRES_DB` containing `test`, never `product_intelligence`). Do not run integration mutations against the development DB.
