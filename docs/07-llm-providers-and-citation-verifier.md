# Part 7: Pluggable LLM Adapter & Deterministic Citation Verifier

## Unified Streaming LLM Interface (`backend/llm/`)
- [`BaseLLMProvider`](../backend/llm/base.py): Async streaming interface (`stream_chat`, `generate`).
- [`GeminiLLMProvider`](../backend/llm/providers.py): `google-genai` async streaming adapter.
- [`OpenAILLMProvider`](../backend/llm/providers.py): `openai.AsyncOpenAI` streaming adapter (also supports custom `OPENAI_BASE_URL`).
- [`OllamaLLMProvider`](../backend/llm/providers.py): `httpx` NDJSON streaming adapter for local Ollama (`/api/chat`).
- [`create_llm_provider`](../backend/llm/factory.py): Selects provider from request override or `LLM_PROVIDER` environment setting.

## Citation & Hallucination Verifier
- [`SYSTEM_PROMPT`](../backend/llm/prompts.py): Enforces `<untrusted_repo_content>` data-only treatment, `[file_path:start_line-end_line]` citation format, and explicit `"Insufficient evidence in indexed repository"` fallback.
- [`CitationVerifier`](../backend/llm/citation_verifier.py): Validates every citation and claim against indexed `CodeSymbol` records for the target `commit_sha`, classifying into `SOURCE_SUPPORTED`, `INFERRED`, `CONTRADICTED`, and `INSUFFICIENT_EVIDENCE`.
- `POST /api/chat` ([`backend/api/chat.py`](../backend/api/chat.py)): Streams `context`, `token`, `citations`, and `done` SSE events.
