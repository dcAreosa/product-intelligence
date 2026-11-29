---
name: architecture-review
description: >-
  Review proposed or existing code against modular-monolith clean architecture,
  SOLID principles, separation of concerns, cohesion, coupling, and dependency
  direction. Use when designing new modules, reviewing PRs, or auditing backend
  and frontend structure.
---

# Architecture Review

Evaluate changes against the Product Intelligence Platform's modular-monolith architecture (`api -> application -> domain <- infrastructure` on the backend; `src/api/ -> src/hooks/ -> src/components/` on the frontend).

## Review Procedure

1. **Inspect changed or target modules**: Map each file to its architectural layer.
2. **Verify dependency direction**:
   - `domain/` must have **zero** imports from `api/`, `application/`, `infrastructure/`, FastAPI, SQLAlchemy, or Pydantic Settings.
   - `application/` depends only on `domain/` models, errors, and `Protocol` interfaces—never concrete `infrastructure/` implementations.
   - `infrastructure/` implements `domain/` protocols and owns DB engines, sessions, config, and logging.
   - `api/` owns FastAPI routers, Pydantic request/response schemas, and dependency wiring (`Depends()`). Route handlers must stay thin and delegate to `application/` services.
   - Frontend: `src/components/` must be presentational; remote HTTP calls live in `src/api/` and async state/effects in `src/hooks/`.
3. **Check cohesion, coupling, and abstraction discipline**:
   - Flag **unnecessary abstractions**: `Protocol` interfaces with only one implementation and no genuine boundary (DB, external API, clock, LLM provider), generic base repositories, or pass-through wrappers.
   - Flag **hidden dependencies**: module-level mutable state, direct `os.environ` reads outside settings, or implicit global singletons.
   - Flag **poor module ownership**: mixed responsibilities (e.g., SQL queries inside API routers or business rules inside React components).
   - Flag **speculative scope**: unused tables, placeholder features, or premature microservices/queues.

## Output Format

Report findings ranked by severity (**Critical**, **High**, **Medium**, **Low**):
- **Location**: clickable file path and symbol/line range.
- **Violation**: which boundary or principle is broken and why it hurts maintainability.
- **Correction**: minimal, concrete refactoring aligned with existing project patterns.
