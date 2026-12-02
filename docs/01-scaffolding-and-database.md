# Part 1: Project Scaffolding & Database Infrastructure

## Monorepo Layout
- `backend/`: FastAPI application, async SQLAlchemy models, Alembic migrations, ingestion, Tree-sitter parsers, graph builder, and impact simulator.
- `frontend/`: Reserved for React + TypeScript UI.
- `benchmarks/`: Reserved for evaluation benchmarks.
- `demo-repositories/`: Sample repositories for deterministic verification.
- `tests/`: Unit and integration `pytest` suite.
- `docs/`: Per-component technical documentation.

## Infrastructure Files
- [`.env.example`](../.env.example): Environment variables for PostgreSQL 16, Redis 7, repository storage path, and ingestion limits.
- [`docker-compose.yml`](../docker-compose.yml): PostgreSQL 16 (`postgres:16-alpine`) and Redis 7 (`redis:7-alpine`) services with health checks and persistent volumes.
- [`backend/pyproject.toml`](../backend/pyproject.toml): Python 3.11+ package manifest and `pytest` configuration.

## Database Models & Migrations
Defined in [`backend/models/repository.py`](../backend/models/repository.py) and migrated via [`backend/alembic/versions/0001_initial_schema.py`](../backend/alembic/versions/0001_initial_schema.py):
- `repositories`: Tracks imported repository URL, requested ref, ingestion status, progress (`0-100`), and symbol/edge counts.
- `commit_snapshots`: Stores Git commit metadata, parent SHAs, changed files, and indexing state per `(repository_id, commit_sha)`.
- `code_symbols`: Stores AST-extracted symbols (`FILE`, `MODULE`, `CLASS`, `FUNCTION`, `METHOD`, `ENDPOINT`, `TEST`), line ranges, parameters, decorators, FastAPI/Flask route metadata, and cyclomatic complexity.
- `code_edges`: Stores directed graph edges (`CONTAINS`, `DEFINES`, `IMPORTS`, `INHERITS`, `CALLS`, `TESTS`, `CO_CHANGED`) with `resolution_status` (`RESOLVED`, `DYNAMIC_UNCERTAIN`, `HISTORICAL`).
- `file_blob_cache`: Caches parsed AST payloads keyed by `(repository_id, blob_sha, file_path)` to avoid re-parsing unchanged blobs.
