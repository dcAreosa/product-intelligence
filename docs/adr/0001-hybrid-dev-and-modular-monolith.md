# ADR 0001: Hybrid Development Environment and Modular Monolith Architecture

- **Status:** Accepted
- **Date:** 2026-11-14

## Context

Product Intelligence Platform is a master's software engineering project that will grow to integrate ecommerce data (WooCommerce), marketing analytics (GA4, Google Ads, Search Console), and local LLM-assisted analysis. We need an initial repository and local development setup that balances fast developer iteration, production-like parity, and clean architectural boundaries without premature operational complexity.

## Decisions

### 1. Hybrid Development Environment (with Full-Container Option)
- **Normal development:** PostgreSQL runs in Docker Compose with a persistent named volume (`postgres_data`) and port `5432` bound to `127.0.0.1`. FastAPI (`uvicorn --reload`) and Vite (`vite`) run natively in WSL2 for instant hot reload and IDE integration.
- **Full-containerized mode:** A `full` Docker Compose profile (`docker compose --profile full up --build`) runs `postgres`, `migrate`, `backend`, and `frontend` (Nginx) together to validate container builds, startup ordering, and inter-container networking.
- **Proxy instead of permissive CORS:** Vite's dev server proxies `/api` requests to FastAPI (`http://127.0.0.1:8000`), and Nginx proxies `/api/` to `http://backend:8000` in full-container mode. Both modes use relative `/api/...` URLs in the frontend.

### 2. Modular Monolith Backend
- The backend is structured into four explicit layers inside `src/product_intelligence/`:
  - `domain/`: Pure types, value objects, and `Protocol` interfaces (zero framework imports).
  - `application/`: Use cases and services depending on `domain` protocols.
  - `infrastructure/`: Configuration (`pydantic-settings`), logging, and SQLAlchemy/psycopg3 adapters.
  - `api/`: Versioned `/api/v1` FastAPI routers and dependency injection wiring.
- **Deferred complexity:** Microservices, message brokers (Redis/Celery), and Kubernetes are explicitly deferred until a concrete workload requires them.

## Consequences

- Contributors get sub-second hot reload in WSL2 while still having a one-command full-container parity check.
- Business modules added in later phases can live as cohesive vertical slices inside the modular monolith while sharing a single PostgreSQL database and Alembic migration history.
