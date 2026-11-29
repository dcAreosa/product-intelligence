---
name: security-review
description: >-
  Perform an application and infrastructure security review grounded in OWASP
  ASVS 5.0, OWASP API Security Top 10, and OWASP Cheat Sheet Series. Use when
  reviewing FastAPI endpoints, SQLAlchemy queries, React components, Dockerfiles,
  CI workflows, or secrets/configuration handling.
---

# Security Review

Audit code and configuration against **OWASP ASVS 5.0**, **OWASP API Security Top 10**, and **OWASP Cheat Sheet Series** guidance, tailored to FastAPI, PostgreSQL, React/Vite, and Docker.

Do **not** recommend speculative authentication systems or security infrastructure until auth is actually in scope; focus on concrete risks in the current codebase.

## Review Procedure

1. **Threat Model & Trust Boundaries**: Identify untrusted inputs (HTTP params/body/headers, query strings, env/config, container ports, proxy boundaries) and verify validation at each boundary.
2. **Input Validation & Injection (ASVS V5, API8)**:
   - FastAPI: Pydantic v2 `BaseModel` / `BaseSettings` with strict types, bounds, and enums.
   - PostgreSQL / SQLAlchemy 2.x: `select()` and bound parameters only; flag any `text()` with string interpolation or f-strings.
   - React: no `dangerouslySetInnerHTML`, `eval`, or unvalidated `href` (`javascript:` URLs).
3. **Authorization & API Abuse (API1, API3, API4, API5)**:
   - When auth exists, verify server-side object-level (BOLA) and function-level (BFLA) checks on every route.
   - Check explicit response schemas (avoid leaking internal DB models/fields) and bounded pagination/payload sizes.
4. **Secrets, Session & Sensitive-Data Hygiene (ASVS V2, V3, V14)**:
   - Verify `.env` is gitignored, `.env.example` contains only non-production placeholders, and no credentials appear in code, Dockerfiles, or logs.
   - Verify structured logging never emits passwords, DSNs with credentials, tokens, or PII.
   - Verify error handlers do not leak stack traces or internal connection strings in HTTP responses.
5. **Infrastructure, Docker & Dependencies (ASVS V14)**:
   - Containers run as non-root (`USER appuser`, `nginxinc/nginx-unprivileged`), pin base image tags, and bind dev ports to `127.0.0.1`.
   - CORS: rely on Vite `/api` proxy in dev; never use `Access-Control-Allow-Origin: *` with credentials.
   - Check lockfiles (`uv.lock`, `pnpm-lock.yaml`) and dependency vulnerability scan results.

See [OWASP Checklist](./references/owasp-checklist.md) for detailed ASVS 5.0 / API Top 10 mapping.

## Output Format

Report findings ranked by severity (**Critical**, **High**, **Medium**, **Low**) with:
- **Location** (`file:line`), **OWASP Reference** (e.g., ASVS V5 / API1), **Risk**, and **Concrete Remediation**.
