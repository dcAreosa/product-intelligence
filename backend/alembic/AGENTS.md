# Alembic Migration Instructions (`backend/alembic/`)

Database schema evolution rules under `backend/alembic/`:

- **Migrations only:** Every DDL change must use an Alembic revision under `alembic/versions/` and match SQLAlchemy ORM models in `backend/src/product_intelligence/infrastructure/db/models.py` (including constraint and index names).
- **Check cleanly:** Run `uv run alembic check` against a fully migrated PostgreSQL database after editing `models.py` or adding a revision; resolve naming mismatches in model metadata rather than generating destructive DDL.
- **Safety & immutability:** Do not rewrite already-applied historical migrations without a demonstrated correctness defect, and never drop/truncate audit tables (`reconciliation_decisions`, `source_product_identifier_history`).
