# ADR-0017: Deployment on a single VPS behind Caddy

- Status: Accepted (owner decision 2026-12-01)
- Date: 2026-12-01

## Context
Verity runs on the owner's VPS, reachable from the internet so the Android app works
anywhere. It will hold OAuth tokens to the owner's personal Microsoft account.

## Decision
- Host: **Hostinger KVM VPS** (not shared web hosting, which cannot run Docker),
  4 GB RAM minimum, Ubuntu LTS.
- Docker Compose on the VPS: `caddy`, `api`, `worker`, `postgres`
  (pgvector), `redis`. Only Caddy publishes ports (80/443, automatic Let's Encrypt
  TLS); everything else is on an internal network.
- Host hardening checklist in `deploy/`: SSH keys only, firewall (ufw) allowing 22/80/443,
  unattended security upgrades, non-root containers, resource limits.
- Secrets: KEK and bootstrap secrets as Docker secret files with 0400 permissions,
  never in the repo or `.env` committed to git.
- Backups: nightly `pg_dump`, encrypted, uploaded offsite; KEK backed up separately.
- Optional: put the API behind Tailscale instead of the public internet (would need the
  phone on the tailnet).
- No GPU assumed; Ollama is not part of the deployment.

## Consequences
Public exposure makes authentication, rate limiting and secure defaults mandatory from
M2 onward. 4 GB RAM is the working minimum (Postgres, Redis, API, worker, local
embedding model, Caddy); 2 GB would need swap and would struggle during indexing.
