# OWASP Reference Checklist (ASVS 5.0 & API Top 10)

## OWASP ASVS 5.0 Mapping
- **V2 Authentication / V3 Session Management** (when introduced): Strong password hashing (Argon2id/bcrypt), HttpOnly + Secure + SameSite cookies or short-lived JWTs, explicit logout/revocation.
- **V4 Access Control**: Deny by default; enforce authorization on every FastAPI dependency/endpoint.
- **V5 Validation, Sanitization & Encoding**: Strict Pydantic v2 schemas, reject unexpected fields where appropriate (`extra="forbid"` on sensitive inputs), parameterized SQLAlchemy 2.x queries only.
- **V10 Malicious Code / Supply Chain**: Pinned lockfiles (`uv.lock`, `pnpm-lock.yaml`), periodic vulnerability scanning (`pip-audit` / `pnpm audit`), pinned GitHub Actions.
- **V14 Configuration & Infrastructure**: Non-root container users, `127.0.0.1` dev port bindings, no debug mode in production, no secrets in Git or logs.

## OWASP API Security Top 10 (2023)
- **API1 Broken Object Level Authorization**: Verify resource ownership per request.
- **API2 Broken Authentication**: Rate-limit auth endpoints; no weak/default credentials in prod.
- **API3 Broken Object Property Level Authorization**: Separate Pydantic input/output schemas; never expose ORM models directly.
- **API4 Unrestricted Resource Consumption**: Bound pagination limits, upload sizes, and DB query timeouts.
- **API5 Broken Function Level Authorization**: Separate admin/privileged routers with explicit role checks.
- **API8 Security Misconfiguration**: Explicit CORS origins (no `*` with credentials), minimal container surface, security headers at Nginx/proxy.
- **API9 Improper Inventory Management**: Version routes under `/api/v1`; remove unused/debug endpoints.
