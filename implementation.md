# Project: CodeAtlas — Temporal Codebase Intelligence Platform

## Role & Engineering Standard
Act as a senior full-stack developer, AI/ML engineer, and software architect. Build **CodeAtlas**, a production-grade codebase analysis platform combining deterministic static analysis, temporal Git intelligence, and evidence-grounded Graph RAG.

## Tech Stack (Strict — Do Not Substitute)
- **Backend:** Python 3.11+, FastAPI, Pydantic v2, SQLAlchemy (async), PostgreSQL, Redis, NetworkX, GitPython, `tree-sitter` + `tree-sitter-python`.
- **AI / Retrieval:** Pluggable LLM provider (`Gemini API`, `OpenAI API`, `Ollama`), `sentence-transformers` (`BAAI/bge-base-en-v1.5`), FAISS (cosine similarity), `rank-bm25` for hybrid lexical+semantic retrieval.
- **Frontend:** React 18, TypeScript, Vite, Tailwind CSS, Shadcn UI, Cytoscape.js (interactive knowledge graph), Monaco Editor (code viewer), Recharts (analytics/benchmarks), Lucide icons.
- **Infra:** Docker, Docker Compose (PostgreSQL + Redis), GitHub Actions CI, `pytest`.

## Core Architectural Rules
1. **Deterministic First, LLM Second:** Never let the LLM guess metrics, dependencies, or line numbers. Compute AST symbols, call graphs, cyclomatic complexity, co-change frequencies, and architecture drift deterministically in Python; use the LLM strictly to synthesize explanations from verified graph evidence.
2. **Two-Pass Symbol Resolution:**
   - Pass 1: Extract all fully qualified symbol IDs (`pkg.module.Class.method`), parameters, decorators/endpoints, and import alias maps.
   - Pass 2: Resolve calls against local scope, imports, and `INHERITS` edges. Label every call edge `RESOLVED` or `DYNAMIC_UNCERTAIN`.
3. **Blob-SHA Temporal Caching:** Key parsed ASTs by Git blob SHA (`commit:file_path`) so unchanged files are never re-parsed across commits. Classify symbol diffs as `ADDED`, `MODIFIED`, `RENAMED`, `DELETED`, or `FORMATTING_ONLY`.
4. **Function/Class Chunking Only:** Never use arbitrary character/token sliding windows. Embed whole functions and classes enriched with file path, signature, docstring, and caller/callee metadata.
5. **Citation Verification & Prompt Injection Defense:**
   - Wrap all repository code/READMEs in `<untrusted_repo_content>` delimiters and instruct the LLM to treat them strictly as passive data.
   - Validate every `[file_path:start_line-end_line]` citation in the LLM response against the indexed symbol table for that commit SHA. Tag unverified claims explicitly.
6. **Security & Isolation:** Validate GitHub URLs (prevent SSRF), block path traversal/symlinks, skip binaries/`.venv`/`node_modules`/`.env` files, enforce repo size limits, and never execute untrusted repository code automatically.
7. **No Placeholders:** Every UI control and API route must connect to real backend logic. Clearly label any bundled demo repository data.

## Monorepo Layout
- `backend/` (`api/`, `core/`, `models/`, `schemas/`, `ingestion/`, `parsers/`, `graph/`, `retrieval/`, `llm/`, `temporal/`, `impact/`, `runtime/`, `evaluation/`)
- `frontend/` (`src/components/`, `src/pages/`, `src/hooks/`, `src/lib/`, `src/types/`)
- `benchmarks/` (evaluation dataset & runner)
- `demo-repositories/` (sample Python repo with multi-commit history & `coverage.xml`)
- `tests/` (unit & integration tests)