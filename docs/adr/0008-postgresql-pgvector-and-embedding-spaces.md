# ADR-0008: PostgreSQL + pgvector with explicit embedding spaces

- Status: Proposed
- Date: 2026-12-01

## Context
PostgreSQL is the system of record and pgvector the semantic index. Embedding models
differ in dimension and vector space; mixing them silently corrupts retrieval. HNSW
indexes require a fixed dimension.

## Decision
- One `embeddings` table keyed by `(space_id, owner_kind, owner_id)` with a
  dimensionless `vector` column; each embedding space gets a partial HNSW expression
  index with its fixed dimension.
- Changing the embedding model creates a new space, re-embeds in the background, then
  switches retrieval atomically and retires the old space.
- Hybrid retrieval combines pgvector and PostgreSQL full-text search with reciprocal
  rank fusion in SQL.
- No separate vector database.

## Consequences
Retrieval stays transactional with the data it indexes and deletion is simple.
Very large corpora could eventually need tuning (partitioning by space).
