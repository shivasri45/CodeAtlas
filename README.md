# CodeAtlas

CodeAtlas helps you explore Python, JavaScript, and TypeScript at a specific Git revision. Follow dependencies in the code graph, open the source beside it, and ask questions with citations that jump to the supporting lines. You can also compare revisions, preview the impact of changes, and add coverage evidence.

JavaScript and TypeScript indexing uses SCIP on a copy of the selected commit's source files. It resolves local imports, calls, and React JSX component links where the index provides a target. Next.js projects show file-based App and Pages Router entries, including dynamic segments and explicit HTTP handlers. Search the graph by route path or ask Evidence Chat which component a route renders. Citations open the source at the selected commit.

Imported repository scripts and dependency installers are never run. Third-party dependencies, custom path aliases, rewrites, and dynamic component selection can limit resolution. The reviewed benchmark and Python runtime coverage workflow use Python.

## Architecture

~~~mermaid
flowchart LR
    UI["React workspace"] --> API["FastAPI"]
    Git["Git objects"] --> AST["Tree-sitter ASTs and blob cache"]
    AST --> Graph["Symbol and dependency graph"]
    Artifact["Coverage XML or JSON traces"] --> Overlay["Commit-scoped runtime overlay"]
    Graph --> API
    Overlay --> API
    API --> DB[("PostgreSQL")]
    Graph --> Retrieval["BM25, FAISS and graph retrieval"]
    Retrieval --> Chat["Evidence Chat"]
    Chat --> LLM["Configured model"]
    LLM --> Chat
    Chat -->|"Streamed text and citation checks"| UI
    Dataset["Pinned public benchmark cases"] --> Eval["Evaluation runner"]
    Retrieval --> Eval
    Overlay --> Eval
    Eval --> Results["JSON results"]
    Results --> UI
~~~

## Local setup

Use Python 3.11+, Node.js 24, Git, and Docker Compose. Run the following from the CodeAtlas root in PowerShell. Install the frontend dependencies before importing JavaScript or TypeScript repositories, since they include the SCIP indexer.

~~~powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
python -m pip install -e "./backend[dev]"
docker compose up -d --wait
$env:DATABASE_URL = python -c "from backend.core.config import get_settings; print(get_settings().database_url)"
Push-Location backend
python -m alembic upgrade head
Pop-Location
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
~~~

Run the frontend in another terminal.

~~~powershell
cd frontend
npm ci
npm run dev
~~~

Open [the workspace](http://localhost:5173) or [the API documentation](http://127.0.0.1:8000/docs). Vite proxies API requests to port 8000 during development. For an independently hosted build, provide `VITE_API_URL` at build time and configure the corresponding API CORS origin. Set `CODEATLAS_DEV_BACKEND` to point the Vite proxy at another local backend.

For Evidence Chat, set `GROQ_API_KEY` in the root `.env`. The example configuration selects `GROQ_CHAT_MODEL=qwen/qwen3.8-27b` for chat and `GROQ_MODEL=openai/gpt-oss-120b` for other Groq requests. If `GROQ_CHAT_MODEL` is unset, chat uses `GROQ_MODEL`. To use Gemini, OpenAI, or Ollama, set `LLM_PROVIDER` and the matching settings in [`.env.example`](.env.example).

Code search uses `BAAI/bge-base-en-v1.5` by default for CPU performance. Set `EMBEDDING_MODEL=Qwen/Qwen3-Embedding-0.6B` to try Qwen's Python retrieval instructions. The chosen model must be downloadable on first use or already cached. Switching models builds a separate index on first search and reuses it on later requests.

## Workspace

| View | Workflow |
| --- | --- |
| Overview | Use **Import a repository** to index a public GitHub repository. Follow indexing progress, review repository health, then select **Open code graph**. |
| Intelligence | Filter the dependency graph, inspect source, or ask about the selected commit. Select **Expand** for a graph-only view and press **Esc** to restore the split view. Drag the pane separators or resize them with the arrow keys. |
| Time Machine | Compare branches, tags, or SHAs. Browse symbol changes, inspect dependency deltas, and evaluate layer rules. |
| Developer Lab | Simulate changes, import a coverage report, generate an onboarding path, or run the benchmark. |

### Evidence Chat

Ask a question such as “What does the `Diagnostics` class do, in short?” For named classes, functions, and methods, CodeAtlas prioritizes the implementation. It can match a close misspelling when there is one clear match. Asking for a short answer prompts the model to use two or three plain sentences.

The compass shows that CodeAtlas is looking for evidence or writing the answer. Text appears as the provider sends it. Once citation checks finish, click a citation next to the answer to open the supporting source lines. Use **Stop answer** to cancel a reply in progress.

Follow-ups such as “When does it fail?” can refer to recent questions about the selected commit. Each reply retrieves source again. For long functions, the retriever can include a numbered excerpt around matching terms. A clickable citation lets you inspect the lines yourself.

To compare local embedding models, point the chat benchmark at a directory containing Git clones of ItsDangerous and MarkupSafe with the benchmark commits. It checks the pinned source hashes and reports how many questions received all their reviewed lines within the chat context budget.

~~~powershell
python -m benchmarks.chat_retrieval --clones data/phase4-verification --model BAAI/bge-base-en-v1.5
python -m benchmarks.chat_retrieval --clones data/phase4-verification --model Qwen/Qwen3-Embedding-0.6B
~~~

To benchmark Voyage, set `VOYAGE_API_KEY` in the root `.env` and run the same command with `--model voyage-code-4`. The benchmark sends public code snippets and benchmark queries to Voyage. To opt in for the app, set `EMBEDDING_MODEL=voyage-code-4` and restart the backend. That setting sends indexed repository snippets and search queries to Voyage.

Enable `VOYAGE_LIMITED_QUOTA=true` for an account with a three-request, 10,000-token limit per minute. Building an index may take several minutes under that quota. On the same 26-question benchmark, Voyage provided all reviewed lines for 18 questions and BGE did so for 16. Voyage ranked a reviewed symbol first on 8 questions, compared with 6 for BGE. Voyage queries were batched for that run.

With eight search results and a 3,500-token context budget, both embedding models retrieved all reviewed lines for 16 of 26 Python questions. Qwen ranked a reviewed symbol first on 9 questions, and BGE did so on 6. BGE remains the default for local CPU use because the models supplied complete evidence for the same number of questions.

In a small live model comparison with identical public Python snippets, both Qwen 3.8 27B and GPT-OSS 120B cited a reviewed source span on all six answerable questions. Both declined the unanswerable question. The median time to first text was 1.96 seconds for Qwen and 2.86 seconds for GPT-OSS. These timings exclude retrieval.

### Demo repository

The repository selector is populated by the API. The bundled demo is optional. To restore its Git history from a clean checkout and register it in the configured database, run the following from the root.

~~~powershell
python demo-repositories/restore_demo.py
python -c @'
import asyncio
from pathlib import Path
from backend.core.database import AsyncSessionLocal
from backend.ingestion.service import IngestionService

async def main():
    async with AsyncSessionLocal() as db:
        repo = await IngestionService().ingest_local_repository(db, Path("demo-repositories/sample-fastapi-app"))
        print(repo.id)

asyncio.run(main())
'@
~~~

Select `phase3-demo` and import [the bundled coverage report](demo-repositories/sample-fastapi-app/coverage.xml) in Developer Lab to see the overlay. The report is a synthetic fixture for that exact branch.

## Benchmark

The dataset contains 35 reviewed questions against pinned Git commits for [ItsDangerous](https://github.com/pallets/itsdangerous/releases) and [MarkupSafe](https://github.com/pallets/markupsafe/releases). Each question records its release, commit SHA, gold symbol IDs, source spans, line digests, and reference answer. Impact questions have an explicit affected-symbol set.

~~~powershell
python -m benchmarks.run
python -m benchmarks.run --llm --top-k 5
~~~

The CLI and `POST /api/evaluation/run` use the same runner. A run uses existing imports of the two repositories or clones the curated public URLs. To use local clones, add `--repository itsdangerous=PATH --repository markupsafe=PATH`. Adding `--verify-only` checks gold source digests and temporal ancestry without embeddings or generation. The API returns an accepted run ID. Fetch `GET /api/evaluation/runs/{id}` for the full JSON, or use the dashboard for progress and charts.

| Mode | Evidence |
| --- | --- |
| BM25 Keyword | Lexical seed search over pinned function and class chunks. |
| Vector RAG | FAISS semantic search over the same pinned chunks. |
| Graph RAG | Hybrid reciprocal-rank fusion and two-hop expansion. |
| Temporal Graph RAG + Runtime Evidence | Graph retrieval reranked using changes from a verified ancestor and line evidence from the exact target SHA when present. |

Precision and recall use the symbols packed into context. Citation accuracy measures emitted citations that resolve within supplied context and overlap a gold span. Unsupported claim rate measures generated claims that lack that evidence, so it is an evidence-based proxy for semantic support. Impact F1 compares emitted IDs with the hand-labeled set on impact questions. Latency is measured per question, with corpus preparation reported separately. Tokens are actual provider usage when reported. Results include observation counts and generation failures. Retrieval-only runs leave generation metrics unset. Runtime evidence is counted only for questions that receive same-commit coverage data.

The run store writes JSON atomically under `EVALUATION_STORAGE_DIR`. Expensive runs are serialized per API process. Use a single API worker for the local workspace. API limits are per client and process, controlled by `API_REQUESTS_PER_MINUTE` and `API_RATE_LIMIT_CLIENTS`. Errors include a structured code, message, and request ID. An HTTP 429 includes `Retry-After`.

## Tests and builds

~~~powershell
python demo-repositories/restore_demo.py
python -m pytest -q
npm --prefix frontend run build
~~~

The [CI workflow](.github/workflows/ci.yml) restores the portable demo history, runs the backend suite, and builds the frontend from its lockfile. For earlier APIs and data models, see the [implementation docs](docs/README.md).

### Verified Phase 4 benchmark

A retrieval-only run used the locally cached BGE model, five retrieval seeds, and two CPU threads. All four modes completed 35 questions. Times are mean per-question latency on the verification machine and exclude startup and corpus preparation.

| Mode | Precision | Recall | Mean latency |
| --- | ---: | ---: | ---: |
| BM25 | 15.81% | 52.86% | 36.82 ms |
| Vector RAG | 20.00% | 65.71% | 353.10 ms |
| Graph RAG | 17.57% | 62.86% | 223.19 ms |
| Temporal + runtime | 17.71% | 62.86% | 166.21 ms |

The public-repository run had no same-commit coverage artifacts in its database. A separate integration test verified that the combined mode includes available target-commit coverage and omits coverage from later commits. Answer scoring, impact F1, and token accounting were exercised with a controlled provider. Live answer metrics require a configured LLM provider and a generation-enabled run.
