---
trigger: glob
globs: "**/backend/**/*.py, **/backend/pyproject.toml, **/backend/alembic/**"
description: "Python 3.13 / FastAPI / SQLAlchemy / uv backend standards."
---

# Backend Rule Pointer

Follow canonical Python, `uv`, `ruff`, `pyright`, SQLAlchemy 2.x, and Alembic standards in:

- `backend/AGENTS.md`
- Layer rules: `backend/src/product_intelligence/{domain,application,infrastructure,api}/AGENTS.md`
- Migrations: `backend/alembic/AGENTS.md`
- Verification workflow: `docs/engineering/development-workflow.md`
