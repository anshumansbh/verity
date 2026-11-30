#!/usr/bin/env bash
# Create missing files in ./secrets/ (never overwrites existing ones):
#   postgres_password  random PostgreSQL password
#   database_url       matching postgresql+psycopg:// URL
#   vault_key          credential-vault key-encryption key (ADR-0009)
# Back up secrets/vault_key separately from database backups: without it, stored
# credentials cannot be decrypted.
set -euo pipefail
cd "$(dirname "$0")/.."

mkdir -p secrets
chmod 700 secrets  # only you can traverse it on the host
umask 022          # files are bind-mounted into containers running as non-root users

random_b64url() { head -c "$1" /dev/urandom | base64 | tr '+/' '-_' | tr -d '=\n'; }

if [[ ! -e secrets/postgres_password ]]; then
  if [[ -e secrets/database_url ]]; then
    echo "secrets/database_url exists without postgres_password; fix manually." >&2
    exit 1
  fi
  password="$(random_b64url 30)"
  printf '%s' "$password" > secrets/postgres_password
  printf 'postgresql+psycopg://verity:%s@postgres:5432/verity' "$password" > secrets/database_url
  echo "created secrets/postgres_password and secrets/database_url"
fi

if [[ ! -e secrets/vault_key ]]; then
  random_b64url 32 > secrets/vault_key
  echo "created secrets/vault_key  (back this up separately!)"
fi
echo "secrets/ is complete"
