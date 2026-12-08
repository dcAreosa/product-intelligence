# PIP Portable Release — Installation, Upgrade & Recovery Guide

This directory contains a self-contained, host-independent deployment bundle for the Product Intelligence Platform (PIP). No Git checkout, Python toolchain, Node.js toolchain, or repository access is required on the target Linux host when using prebuilt image archives or a private container registry.

## Prerequisites

- Linux x86_64 host with Docker Engine and Docker Compose v2 (`docker compose`)
- Standard POSIX utilities: `bash`, `curl`, `sha256sum`, `tar`

## 1. Verify Bundle Integrity & Load Prebuilt Images

```bash
sha256sum -c pip-release-<tag>.tar.gz.sha256
tar -xzf pip-release-<tag>.tar.gz -C /opt/pip-release
cd /opt/pip-release

# Verify individual deployment files and image archives listed in RELEASE_MANIFEST.json
./deploy/pip-ops.sh verify-manifest --manifest ./RELEASE_MANIFEST.json
```

> **Release-directory permissions:** The extracted `pip-release-<tag>` directory contains **no secrets** and must remain container-readable (`0755` directories / `0644` files) so non-root `backend` (`appuser`) and `frontend` (`nginx` UID `101`) containers can read `/manifest/RELEASE_MANIFEST.json` during `validate` and bind-mounted Nginx templates at runtime. Keep strict `chmod 700` on host runtime data directories (`/srv/pip-ops/{secrets,state,backups}` and, if desired, a parent `releases/` directory) and `chmod 600` on `.env` and credential files.

```bash
# If distributing via portable image archives (Phase 4A default — fully self-contained):
gunzip -c ./images/pip-backend-<tag>.tar.gz | docker load
gunzip -c ./images/pip-frontend-<tag>.tar.gz | docker load
gunzip -c ./images/postgres-17-alpine.tar.gz | docker load
```

> **Trust boundary:** Always use `./deploy/pip-ops.sh` for lifecycle operations (`up`, `worker-up`, `migrate`, `restore`). Direct administrator invocation of `docker compose` bypasses `pip-ops.sh` preflight guards (profile/network checks, active-worker revision checks, and schema compatibility checks) and is unsupported for routine operations.

*(When using a private container registry in Phase 4D, `docker pull` the pinned `PIP_BACKEND_IMAGE` and `PIP_FRONTEND_IMAGE` references instead of loading tarballs.)*

## 2. Prepare Runtime Directories & Configuration

```bash
sudo mkdir -p /srv/pip-ops/{secrets,state,backups}
sudo chown -R "$(id -u):$(id -g)" /srv/pip-ops
chmod 700 /srv/pip-ops /srv/pip-ops/{secrets,state,backups}

cp ./deploy/.env.ops.example /srv/pip-ops/.env
chmod 600 /srv/pip-ops/.env
# Edit /srv/pip-ops/.env: set POSTGRES_PASSWORD, OPS_PROXY_BEARER_TOKEN,
# API_AUTH_TOKENS_JSON, OPS_UID/OPS_GID, paths, and image tag/references.
```

Validate before starting anything:

```bash
./deploy/pip-ops.sh --env-file /srv/pip-ops/.env validate
```

## 3. Fresh Installation vs. Primary Database Restoration

### Option A: Fresh empty installation
```bash
./deploy/pip-ops.sh --env-file /srv/pip-ops/.env up
./deploy/pip-ops.sh --env-file /srv/pip-ops/.env status
```

### Option B: Restore an authorized operational backup into an empty target database
```bash
# Ensure no backend/frontend/worker containers are running for this project.
./deploy/pip-ops.sh --env-file /srv/pip-ops/.env restore \
  --input /srv/pip-ops/backups/<archive>.dump \
  --confirm-empty-db

# Start web/API services (worker stays STOPPED by default)
./deploy/pip-ops.sh --env-file /srv/pip-ops/.env up
./deploy/pip-ops.sh --env-file /srv/pip-ops/.env status
```

> **CRITICAL SAFETY RULE:** Operational backups preserve `enabled=true` on synchronization schedules. **Never** start `worker-up` on a restored test/staging copy while another operational instance is actively synchronizing against the same live WooCommerce/GSC/GA4/Ads accounts.

## 4. Worker-Quiesced Upgrade & Rollback

```bash
# 1. Quiesce worker and take a protected pre-upgrade backup
./deploy/pip-ops.sh --env-file /srv/pip-ops/.env worker-down
./deploy/pip-ops.sh --env-file /srv/pip-ops/.env backup \
  --output /srv/pip-ops/backups/pip_pre_upgrade_<old-tag>.dump

# 2. Load new images, update PIP_IMAGE_TAG / image refs in .env, and validate
./deploy/pip-ops.sh --env-file /srv/pip-ops/.env validate

# 3. Apply migrations and start updated revision
./deploy/pip-ops.sh --env-file /srv/pip-ops/.env up
./deploy/pip-ops.sh --env-file /srv/pip-ops/.env worker-up   # only on the sole authorized active instance
./deploy/pip-ops.sh --env-file /srv/pip-ops/.env status
```

**Rollback policy:** Never assume an older application image is compatible with a newer database schema solely from an Alembic revision string. If the target rollback revision precedes an applied schema migration, restore the matching pre-upgrade backup into a clean database before starting the previous image.

## 5. Backup Verification & Routine Retention

```bash
# Non-destructive isolated restore verification
./deploy/pip-ops.sh --env-file /srv/pip-ops/.env restore-verify \
  --input /srv/pip-ops/backups/<archive>.dump \
  --target-db pip_restore_verify_tmp \
  --drop-after

# Inspect routine daily backup retention (dry-run default; preserves *_pre_*, *_post_*, *_sanitized_*, *_milestone_*)
./deploy/pip-ops.sh --env-file /srv/pip-ops/.env retention --keep-daily 14

# Explicitly apply pruning only when authorized
./deploy/pip-ops.sh --env-file /srv/pip-ops/.env retention --keep-daily 14 --apply
```
