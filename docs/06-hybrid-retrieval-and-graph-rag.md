# Part 6: Hybrid Graph RAG & Retrieval Engine

## Symbol Chunking & Indexing (`backend/retrieval/`)
- [`build_symbol_chunks`](../backend/retrieval/chunker.py): Creates strictly function-level and class-level chunks (`CLASS`, `FUNCTION`, `METHOD`) enriched with qualified name, file span, signature, docstring, callers/callees, route metadata, and redacted source snippet.
- [`SentenceTransformerEmbedder`](../backend/retrieval/embedder.py): Encodes chunks and queries using `BAAI/bge-base-en-v1.5` with L2 normalization.
- [`RepositoryHybridIndex`](../backend/retrieval/hybrid_index.py): Stores normalized embeddings in a per-repository FAISS `IndexFlatIP` index alongside a code-tokenized `BM25Okapi` index, persisted under `INDEXES_STORAGE_DIR/<repo_id>/<commit_sha>/`.
- `POST /api/search` ([`backend/api/search.py`](../backend/api/search.py)): Performs Reciprocal Rank Fusion (RRF, $k=60$) combining FAISS semantic rank and BM25 lexical rank.

## Graph RAG Context Builder
- [`GraphRagContextBuilder`](../backend/retrieval/context_builder.py): Expands 1–2 hops in NetworkX around top-$k$ RRF seed symbols across incoming `CALLS`/`TESTS` edges and outgoing `CALLS`/`IMPORTS`/`DEPENDS_ON`/`INHERITS` edges, plus safe README snippets.
- Ranks candidates by decayed score and packs into a strict `tiktoken` token budget wrapped inside `<untrusted_repo_content>...</untrusted_repo_content>` with tag-escape neutralization and secret redaction.
