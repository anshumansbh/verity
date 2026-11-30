#!/usr/bin/env bash
# Create ./secrets/ with a random PostgreSQL password and the matching database URL.
# Idempotent: refuses to overwrite existing secrets.
set -euo pipefail
cd "$(dirname "$0")/.."

if [[ -e secrets/postgres_password || -e secrets/database_url ]]; then
  echo "secrets/ already initialised; delete it deliberately to regenerate." >&2
  exit 1
fi

mkdir -p secrets
chmod 700 secrets  # only you can traverse it on the host
password="$(head -c 32 /dev/urandom | base64 | tr -d '/+=\n' | head -c 40)"
umask 022  # files are bind-mounted into containers running as non-root users
printf '%s' "$password" > secrets/postgres_password
printf 'postgresql+psycopg://verity:%s@postgres:5432/verity' "$password" > secrets/database_url
echo "Created secrets/postgres_password and secrets/database_url"
