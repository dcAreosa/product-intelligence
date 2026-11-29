# Deployment Security & Container Reproducibility

## 1. HTTPS & HSTS (Production Only)
Local container mode (`frontend/nginx.conf`) serves plain HTTP on `127.0.0.1:5173` and intentionally omits `Strict-Transport-Security` (HSTS) so browsers do not cache HSTS for `localhost` / `127.0.0.1`.

In production, terminate TLS at the edge reverse proxy / ingress and add:
```nginx
add_header Strict-Transport-Security "max-age=63072000; includeSubDomains" always;
```
Also ensure `APP_ENV=production` and a non-placeholder `POSTGRES_PASSWORD` are set; `Settings` rejects `pi_dev_password_change_me` or empty passwords when `APP_ENV=production`.

## 2. Docker Image Reproducibility & Patch Strategy
Currently, base images use minor-pinned tags (`python:3.13-slim`, `node:22-alpine`, `nginxinc/nginx-unprivileged:1.27-alpine`, `postgres:17-alpine`) and `uv` is pinned to `0.10.9`.

- **Development**: Minor-pinned tags + locked `uv.lock` (`uv sync --frozen`) and `pnpm-lock.yaml` (`pnpm install --frozen-lockfile`) keep builds fast and deterministic for application dependencies.
- **Production releases**: Pin base images by immutable SHA-256 digest (`FROM python:3.13-slim@sha256:...`) and rebuild on a scheduled cadence (e.g., weekly or on CVE advisories) to pick up OS-level security patches without unreviewed drift.
