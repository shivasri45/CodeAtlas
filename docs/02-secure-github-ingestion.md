# Part 2: Secure GitHub Ingestion & SSE Status Streaming

## API Endpoints
Implemented in [`backend/api/repositories.py`](../backend/api/repositories.py):
- `POST /api/repositories/import`: Accepts `repo_url` and optional `branch`, `tag`, or `commit`. Validates the URL and ref synchronously, persists a `Repository` record (`202 Accepted`), and schedules background ingestion.
- `GET /api/repositories/{id}/status`: Streams real-time `RepositoryStatusEvent` updates over Server-Sent Events (`sse-starlette`) until terminal status (`ready` or `failed`).

## Security Controls
Implemented in [`backend/ingestion/security.py`](../backend/ingestion/security.py) and [`backend/ingestion/scanner.py`](../backend/ingestion/scanner.py):
- Strict GitHub HTTPS validation (`https://github.com/<owner>/<repo>`), rejecting credentials, non-HTTPS schemes, non-GitHub hosts, IP literals, and private/loopback/link-local DNS resolutions (SSRF defense).
- Safe Git ref validation preventing option injection (`-`) and traversal (`..`).
- Hardened `git clone` with `core.symlinks=false`, `core.hooksPath` disabled, and `GIT_TERMINAL_PROMPT=0`.
- Path traversal and symlink blocking (`os.walk(..., followlinks=False)` and `Path.is_relative_to`).
- Ignored directories (`.git`, `.venv`, `node_modules`, `__pycache__`, `dist`, `build`, etc.) and binary detection via extensions and null-byte scanning.
- `.env` and key/credential file skipping plus regex-based secret redaction (`redact_secrets`).
- Enforced repository total size (`MAX_REPO_SIZE_MB`), per-file size (`MAX_FILE_SIZE_BYTES`), and file count (`MAX_REPO_FILES`) limits.

## Git Metadata & Co-Change Extraction
Implemented in [`backend/ingestion/git_extractor.py`](../backend/ingestion/git_extractor.py):
- Extracts commit SHAs, authors, timestamps, parent SHAs, and changed file lists into `CommitSnapshot`.
- Computes historical `CO_CHANGED` pairs (count, per-file commit totals, Jaccard score, sample commits) across commit history.
- Uses `FileBlobCache` keyed by `(repository_id, blob_sha, file_path)` so unchanged blobs skip re-parsing.
