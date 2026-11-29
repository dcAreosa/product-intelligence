# Infrastructure Layer Instructions (`backend/src/product_intelligence/infrastructure/`)

Adapters implementing `domain` `Protocol` interfaces under `backend/src/product_intelligence/infrastructure/`:

- **Database access:** Use SQLAlchemy 2.x typed queries (`select()`, bound parameters only). Analytical read queries must use `open_readonly_session` / `SqlAlchemyAnalyticalReadScope` (`SET TRANSACTION READ ONLY` + `statement_timeout`).
- **Shared lookups:** Reuse column-projected catalog lookup queries in `db/catalog_lookups.py` (`load_gsc_catalog_candidates`, `load_gsc_url_aliases`, `load_ga4_catalog_candidates`, `load_ads_catalog_candidates`) rather than duplicating attribution SQL across repositories.
- **Configuration & LLM adapters:** All env settings live in `config.py` (`Settings(BaseSettings)`). Validate loopback URLs for `local_llama_cpp` and fail closed unless remote inference is explicitly configured and permitted (`ADR 0010`). Never leak credentials or tokens in `__repr__`, exceptions, or logs.
