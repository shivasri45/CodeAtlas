# Part 6: Hybrid Graph RAG & Retrieval Engine

## Symbol Chunking & Indexing (`backend/retrieval/`)
- [`build_symbol_chunks`](../backend/retrieval/chunker.py): Creates strictly function-level and class-level chunks (`CLASS`, `FUNCTION`, `METHOD`) enriched with qualified name, file span, signature, docstring, callers/callees, route metadata, and redacted source snippet.
- [`SentenceTransformerEmbedder`](../backend/retrieval/embedder.py): Encodes chunks and queries using `BAAI/bge-base-en-v1.5` with L2 normalization.
- [`RepositoryHybridIndex`](../backend/retrieval/hybrid_index.py): Stores normalized embeddings in FAISS `IndexFlatIP` and rebuilds code-tokenized `BM25Okapi` from the saved chunks. Each commit and embedding model has a versioned cache archive under `INDEXES_STORAGE_DIR/<repo_id>/<commit_sha>/`. Older or unreadable cache files trigger a rebuild on the next request.
- `POST /api/search` ([`backend/api/search.py`](../backend/api/search.py)): Performs Reciprocal Rank Fusion (RRF, $k=60$) combining FAISS semantic rank and BM25 lexical rank.

## Graph RAG Context Builder
- [`GraphRagContextBuilder`](../backend/retrieval/context_builder.py): Expands 1–2 hops in NetworkX around top-$k$ RRF seed symbols across incoming `CALLS`/`TESTS` edges and outgoing `CALLS`/`IMPORTS`/`DEPENDS_ON`/`INHERITS` edges, plus safe README snippets.
- A symbol can reach imports declared by its module. When the import points to a module, context includes indexed function and class definitions from that module.
- Ranks candidates by decayed score and packs evidence into a `tiktoken` budget, using UTF-8 byte length as a conservative upper bound when the tokenizer data is unavailable. The context is wrapped in `<untrusted_repo_content>...</untrusted_repo_content>` with delimiter escaping and line-preserving secret redaction.
- Search excerpts and chat README snippets come from Git blobs in the indexed commit, so changing the checkout does not change the evidence.

The production embedding model comes from `EMBEDDING_MODEL`. The default BGE model must be downloadable or already cached. An embedding model load or inference failure returns HTTP 503 from search and chat. The automated tests use deterministic test embeddings with real FAISS and BM25.
