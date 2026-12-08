# Part 7: Pluggable LLM Adapter & Deterministic Citation Verifier

## Unified Streaming LLM Interface (`backend/llm/`)
- [`BaseLLMProvider`](../backend/llm/base.py): Async streaming interface (`stream_chat`, `generate`).
- [`GeminiLLMProvider`](../backend/llm/providers.py): `google-genai` async streaming adapter.
- [`GroqLLMProvider`](../backend/llm/providers.py) uses Groq's OpenAI-compatible API for streaming and benchmark token accounting. Set `GROQ_API_KEY` to use the default `openai/gpt-oss-120b` model.
- [`OpenAILLMProvider`](../backend/llm/providers.py): `openai.AsyncOpenAI` streaming adapter (also supports custom `OPENAI_BASE_URL`).
- [`OllamaLLMProvider`](../backend/llm/providers.py): `httpx` NDJSON streaming adapter for local Ollama (`/api/chat`).
- [`create_llm_provider`](../backend/llm/factory.py): Selects provider from request override or `LLM_PROVIDER` environment setting.

## Citation & Hallucination Verifier
- [`SYSTEM_PROMPT`](../backend/llm/prompts.py): Enforces `<untrusted_repo_content>` data-only treatment, `[file_path:start_line-end_line]` citation format, and explicit `"Insufficient evidence in indexed repository"` fallback.
- [`CitationVerifier`](../backend/llm/citation_verifier.py) checks a citation's file, line range, and referenced indexed symbols for the selected commit. Chat also checks that the cited range was included in the model's context. `SOURCE_SUPPORTED` records a matching AST location. `INFERRED` marks valid source locations outside an indexed function or class, such as a README excerpt.
- `POST /api/chat` ([`backend/api/chat.py`](../backend/api/chat.py)) streams `context`, `token`, `citations`, and `done` SSE events on success. A provider failure during streaming emits an `error` event. Set `RAG_TOP_K` and `RAG_MAX_CONTEXT_TOKENS` to change the defaults used when a request omits those fields.
