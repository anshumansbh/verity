# Verity

Self-hosted, extensible personal AI agent platform. Design documents are in
[`docs/`](docs/README.md); development conventions are in [`CLAUDE.md`](CLAUDE.md).

Status: **M4 done** — foundation, owner account with persistent device login, encrypted
credential vault, audit log, Claude model gateway (fallback, cost tracking, local
embeddings), conversations with streamed chat over SSE, and the `verity` CLI.
Next: M5 (execution engine, tools, permissions).

## Run locally

```bash
uv sync                                   # Python 3.12 via uv
scripts/init-secrets.sh                   # ./secrets/ (DB password, vault key) — back up vault_key
docker compose up -d --build              # API on 127.0.0.1:8000
docker compose exec api verity-admin create-owner --email you@example.com --name You
docker compose exec api verity-admin set-api-key anthropic   # from console.anthropic.com
docker compose restart api
docker compose exec api verity-admin llm-ping                # one tiny Claude call
uv run verity login --email you@example.com                  # once; stays signed in
uv run verity chat                                           # Ctrl-C cancels an answer
```

Checks: `./scripts/check.sh` (add `--unit` to skip Docker-backed tests).
