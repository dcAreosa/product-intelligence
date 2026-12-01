#!/bin/sh
set -eu

# Validate FRONTEND_CSP_IMG_ORIGINS before 20-envsubst-on-templates.sh renders nginx.conf.
# Restrictive empty default permits only 'self' and data: images.
# When configured, every space-separated token must be an explicit https:// origin
# without wildcards, paths, queries, credentials, or CSP syntax injection.
origins="${FRONTEND_CSP_IMG_ORIGINS:-}"

if [ -z "$(printf '%s' "$origins" | tr -d '[:space:]')" ]; then
  exit 0
fi

for origin in $origins; do
  case "$origin" in
    https://*) ;;
    *)
      echo "ERROR: Invalid FRONTEND_CSP_IMG_ORIGINS entry '$origin': must use https:// scheme." >&2
      exit 1
      ;;
  esac
  if ! printf '%s\n' "$origin" | grep -Eq '^https://[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*(:[0-9]{1,5})?$'; then
    echo "ERROR: Invalid FRONTEND_CSP_IMG_ORIGINS entry '$origin': must be an explicit https://host[:port] origin without wildcards or paths." >&2
    exit 1
  fi
done
