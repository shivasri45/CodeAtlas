from collections.abc import AsyncIterator
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from git import Actor, Repo
import httpx
import pytest
from sqlalchemy import select

from backend.api.chat import get_claim_reviewer, get_llm_provider_override
from backend.llm.claim_review import approved_claims
from backend.api.search import get_hybrid_search_service
from backend.core.config import Settings
from backend.ingestion.service import IngestionService
from backend.llm import (
    BaseLLMProvider,
    CitationVerifier,
    GeminiLLMProvider,
    LLMConfigurationError,
    LLMProviderError,
    OllamaLLMProvider,
    OpenAILLMProvider,
    create_llm_provider,
)
from backend.llm.answer_boundaries import correct_quoted_length_boundaries
from backend.models.repository import CodeSymbol
from backend.retrieval import HybridSearchService


def test_quoted_strict_length_boundary_matches_final_answer() -> None:
    condition = "len(compressed) < (len(payload) - 1)"
    citation = "[serializer.py:12-15]"
    mistaken = f"Keep it if it is at least 1 byte shorter: `{condition}` {citation}.\n"
    expected = mistaken.replace("at least 1 byte", "at least 2 bytes")
    assert correct_quoted_length_boundaries(mistaken, f"12: if {condition}:") == expected
    assert correct_quoted_length_boundaries(expected, condition) == expected
    assert correct_quoted_length_boundaries(mistaken, "") == mistaken
    inclusive = mistaken.replace(" < ", " <= ")
    assert correct_quoted_length_boundaries(inclusive, inclusive) == inclusive


class FakeStreamingLLM(BaseLLMProvider):
    provider_name = "fake"
    default_model = "fake-model"

    def __init__(self, tokens: list[str], fail_mid_stream: bool = False) -> None:
        self._tokens = tokens
        self._fail_mid_stream = fail_mid_stream

    async def stream_chat(
        self,
        system_prompt: str,
        user_prompt: str,
        model: str | None = None,
        temperature: float = 0.0,
    ) -> AsyncIterator[str]:
        self.user_prompt = user_prompt
        self.model = model
        for idx, tok in enumerate(self._tokens):
            if self._fail_mid_stream and idx == 1:
                raise LLMProviderError("simulated upstream disconnect")
            yield tok


def test_llm_factory_and_configuration_errors() -> None:
    with pytest.raises(LLMConfigurationError, match="GROQ_API_KEY"):
        create_llm_provider(settings=Settings(llm_provider="groq", groq_api_key=None))
    with pytest.raises(LLMConfigurationError):
        create_llm_provider("gemini", Settings(gemini_api_key=None))
    with pytest.raises(LLMConfigurationError):
        create_llm_provider("openai", Settings(openai_api_key=None, openai_base_url=None))
    with pytest.raises(LLMConfigurationError):
        create_llm_provider("ollama", Settings(ollama_base_url=""))
    with pytest.raises(LLMConfigurationError):
        create_llm_provider("unknown_provider", Settings())

    g = create_llm_provider("gemini", Settings(gemini_api_key="test-key"))
    assert isinstance(g, GeminiLLMProvider)
    o = create_llm_provider("openai", Settings(openai_api_key="test-key"))
    assert isinstance(o, OpenAILLMProvider)
    ol = create_llm_provider("ollama", Settings(ollama_base_url="http://localhost:11434"))
    assert isinstance(ol, OllamaLLMProvider)


@pytest.mark.asyncio
async def test_groq_stream_and_usage_use_groq_endpoint(monkeypatch) -> None:
    import openai

    sdk = openai.AsyncOpenAI
    requests = []

    def respond(request):
        body = json.loads(request.content)
        requests.append(body)
        assert str(request.url) == "https://api.groq.com/openai/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer test-groq-key"
        assert body["model"] == "openai/gpt-oss-120b"
        if body.get("stream"):
            assert body["reasoning_effort"] == "low"
            assert body["include_reasoning"] is False
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  text='data: {"choices":[{"delta":{"content":"Groq answer"}}]}\n\ndata: [DONE]\n\n')
        return httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": "Measured answer"}}],
            "usage": {"total_tokens": 42},
        })

    def client(**kwargs):
        return sdk(**kwargs, http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)))

    monkeypatch.setattr(openai, "AsyncOpenAI", client)
    provider = create_llm_provider(settings=Settings(llm_provider="groq", groq_api_key="test-groq-key"))
    assert provider.provider_name == "groq"
    assert await provider.generate("system", "question") == "Groq answer"
    measured = await provider.generate_measured("system", "question")
    assert (measured.text, measured.total_tokens) == ("Measured answer", 42)
    assert len(requests) == 2


@pytest.mark.asyncio
async def test_gemini_openai_ollama_adapters_streaming_and_errors(monkeypatch) -> None:
    # 1. Gemini adapter (mocked google-genai client)
    class FakeGenaiModels:
        async def generate_content_stream(self, **kwargs):
            async def _gen():
                yield SimpleNamespace(text="Hello ")
                yield SimpleNamespace(text="Gemini")
            return _gen()

    class FakeGenaiClient:
        def __init__(self, api_key: str) -> None:
            self.aio = SimpleNamespace(models=FakeGenaiModels())

    import google.genai as genai_mod

    monkeypatch.setattr(genai_mod, "Client", FakeGenaiClient)
    gemini = GeminiLLMProvider(api_key="fake-gemini-key")
    assert await gemini.generate("sys", "usr") == "Hello Gemini"

    # 2. OpenAI adapter (mocked AsyncOpenAI client)
    class FakeOpenAICompletions:
        async def create(self, **kwargs):
            async def _gen():
                yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="Hello "))])
                yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="OpenAI"))])
            return _gen()

    class FakeAsyncOpenAI:
        def __init__(self, **kwargs) -> None:
            self.chat = SimpleNamespace(completions=FakeOpenAICompletions())

        async def close(self) -> None:
            return None

    import openai as openai_mod

    monkeypatch.setattr(openai_mod, "AsyncOpenAI", FakeAsyncOpenAI)
    openai_p = OpenAILLMProvider(api_key="fake-openai-key")
    assert await openai_p.generate("sys", "usr") == "Hello OpenAI"

    # 3. Ollama adapter (mocked httpx.AsyncClient transport)
    ndjson = (
        json.dumps({"message": {"content": "Hello "}, "done": False}) + "\n"
        + json.dumps({"message": {"content": "Ollama"}, "done": True}) + "\n"
    ).encode("utf-8")

    class FakeOllamaTransport(httpx.AsyncBaseTransport):
        def __init__(self, status_code: int = 200, content: bytes = ndjson) -> None:
            self._status_code = status_code
            self._content = content

        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            return httpx.Response(self._status_code, content=self._content)

    orig_async_client = httpx.AsyncClient

    def fake_client_factory(*args, **kwargs):
        return orig_async_client(transport=FakeOllamaTransport())

    monkeypatch.setattr(httpx, "AsyncClient", fake_client_factory)
    ollama = OllamaLLMProvider(base_url="http://localhost:11434")
    assert await ollama.generate("sys", "usr") == "Hello Ollama"

    def failing_client_factory(*args, **kwargs):
        return orig_async_client(transport=FakeOllamaTransport(status_code=500, content=b"server error"))

    monkeypatch.setattr(httpx, "AsyncClient", failing_client_factory)
    with pytest.raises(LLMProviderError):
        await ollama.generate("sys", "usr")


@pytest.mark.asyncio
async def test_citation_verifier_classifications(db_session) -> None:
    demo_path = Path(__file__).resolve().parent.parent / "demo-repositories" / "sample-fastapi-app"
    repo = await IngestionService().ingest_local_repository(
        session=db_session,
        local_path=demo_path,
        name="sample-fastapi-app",
    )
    symbols = list(
        (await db_session.execute(select(CodeSymbol).where(CodeSymbol.repository_id == repo.id))).scalars().all()
    )
    commit_sha = symbols[0].commit_sha
    verifier = CitationVerifier()

    # SOURCE_SUPPORTED
    supported = verifier.verify_response(
        answer="`calculate_discount` computes tier and item count discounts [app/pricing.py:1-12].",
        symbols=symbols,
        commit_sha=commit_sha,
        repo_local_path=demo_path,
    )
    assert supported["has_hallucinations"] is False
    assert supported["status_counts"]["SOURCE_SUPPORTED"] == 1
    assert "app.pricing.calculate_discount" in supported["citations"][0].matched_symbol_ids
    alternate = verifier.verify_response(
        "The function computes a discount 【app/pricing.py:1-12】.", symbols, commit_sha,
        evidence_spans=[("app/pricing.py", 1, 12)],
    )
    assert alternate["citations"][0].raw_citation == "[app/pricing.py:1-12]"
    assert alternate["citations"][0].status == "SOURCE_SUPPORTED"

    # CONTRADICTED: nonexistent file & out-of-bounds line range & symbol mismatch
    contradicted = verifier.verify_response(
        answer=(
            "Deleted helper lives in [app/ghost.py:1-10].\n"
            "Line overflow at [app/pricing.py:1-999].\n"
            "`calculate_discount` is defined in [app/routes.py:1-6]."
        ),
        symbols=symbols,
        commit_sha=commit_sha,
        repo_local_path=demo_path,
    )
    assert contradicted["has_hallucinations"] is True
    assert contradicted["status_counts"]["CONTRADICTED"] == 3

    # INFERRED: valid module line outside function/class symbols
    inferred = verifier.verify_response(
        answer="Router prefix is configured at module level [app/routes.py:4-5].",
        symbols=symbols,
        commit_sha=commit_sha,
        repo_local_path=demo_path,
    )
    assert inferred["has_hallucinations"] is False
    assert inferred["status_counts"]["INFERRED"] == 1

    # INSUFFICIENT_EVIDENCE: explicit refusal and uncited factual claim
    insufficient = verifier.verify_response(
        answer="Insufficient evidence in indexed repository",
        symbols=symbols,
        commit_sha=commit_sha,
        repo_local_path=demo_path,
    )
    assert insufficient["insufficient_evidence"] is True
    assert insufficient["status_counts"]["INSUFFICIENT_EVIDENCE"] == 1

    uncited = verifier.verify_response(
        answer="`calculate_discount` always returns 50 percent discount.",
        symbols=symbols,
        commit_sha=commit_sha,
        repo_local_path=demo_path,
    )
    assert uncited["insufficient_evidence"] is True
    assert uncited["status_counts"]["INSUFFICIENT_EVIDENCE"] == 1


@pytest.mark.asyncio
async def test_chat_endpoint_sse_streaming_verification_and_errors(
    api_client, db_session, tmp_path: Path, monkeypatch, offline_embedder
) -> None:
    demo_path = Path(__file__).resolve().parent.parent / "demo-repositories" / "sample-fastapi-app"
    repo = await IngestionService().ingest_local_repository(
        session=db_session,
        local_path=demo_path,
        name="sample-fastapi-app",
    )

    search_svc = HybridSearchService(Settings(indexes_storage_dir=tmp_path / "indexes"), offline_embedder)
    app = api_client._transport.app
    app.dependency_overrides[get_hybrid_search_service] = lambda: search_svc

    # Missing API key returns 400 before opening SSE
    monkeypatch.setattr("backend.llm.factory.get_settings", lambda: Settings(gemini_api_key=None))
    app.dependency_overrides.pop(get_llm_provider_override, None)
    no_key_resp = await api_client.post(
        "/api/chat",
        json={"repository_id": repo.id, "query": "How does calculate_discount work?", "provider": "gemini"},
    )
    assert no_key_resp.status_code == 400

    # Valid streaming chat with grounded citations
    fake_llm = FakeStreamingLLM(
        tokens=[
            "`calculate_discount` applies tier discounts ",
            "for vip and plus customers [app/pricing.py:1-12].",
        ]
    )
    app.dependency_overrides[get_llm_provider_override] = lambda: fake_llm

    events: list[tuple[str, dict]] = []
    async with api_client.stream(
        "POST",
        "/api/chat",
        json={"repository_id": repo.id, "query": "How does calculate_discount work?"},
    ) as resp:
        assert resp.status_code == 200
        curr_event = "message"
        async for line in resp.aiter_lines():
            if line.startswith("event:"):
                curr_event = line.removeprefix("event:").strip()
            elif line.startswith("data:"):
                events.append((curr_event, json.loads(line.removeprefix("data:").strip())))

    event_names = [ev for ev, _ in events]
    assert event_names == ["context", "token", "token", "review", "citations", "done"]

    cit_payload = next(data for ev, data in events if ev == "citations")
    assert cit_payload["has_hallucinations"] is False
    assert cit_payload["status_counts"]["SOURCE_SUPPORTED"] == 1
    assert cit_payload["context_tokens_used"] <= 3500

    # Mid-stream LLM failure emits SSE error event
    app.dependency_overrides[get_llm_provider_override] = lambda: FakeStreamingLLM(
        tokens=["part1", "part2"], fail_mid_stream=True
    )
    err_events: list[tuple[str, dict]] = []
    async with api_client.stream(
        "POST",
        "/api/chat",
        json={"repository_id": repo.id, "query": "How does calculate_discount work?"},
    ) as err_resp:
        assert err_resp.status_code == 200
        curr_event = "message"
        async for line in err_resp.aiter_lines():
            if line.startswith("event:"):
                curr_event = line.removeprefix("event:").strip()
            elif line.startswith("data:"):
                err_events.append((curr_event, json.loads(line.removeprefix("data:").strip())))
    assert any(ev == "error" for ev, _ in err_events)

    class StalledReply(FakeStreamingLLM):
        closed = False

        async def stream_chat(self, **kwargs):
            try:
                yield "Partial answer"
                await asyncio.Event().wait()
            finally:
                self.closed = True

    stalled = StalledReply([])
    app.dependency_overrides[get_llm_provider_override] = lambda: stalled
    with monkeypatch.context() as patch:
        patch.setattr("backend.api.chat.TOKEN_IDLE_TIMEOUT", 0.01)
        stalled_response = await api_client.post(
            "/api/chat", json={"repository_id": repo.id, "query": "What is the discount?"},
        )
    assert "Partial answer" in stalled_response.text
    assert "The answer stopped arriving" in stalled_response.text
    assert "event: done" not in stalled_response.text
    assert stalled.closed

    app.dependency_overrides[get_llm_provider_override] = lambda: FakeStreamingLLM([])
    empty = await api_client.post("/api/chat", json={"repository_id": repo.id, "query": "What is the discount?"})
    assert "The model returned an empty answer" in empty.text

    async def stalled_index(*args, **kwargs):
        await asyncio.Event().wait()

    with monkeypatch.context() as patch:
        patch.setattr(search_svc, "get_or_build_index", stalled_index)
        patch.setattr("backend.api.chat.EVIDENCE_TIMEOUT", 0.01)
        timed_out = await api_client.post("/api/chat", json={"repository_id": repo.id, "query": "What is the discount?"})
    assert timed_out.status_code == 504
    assert "Finding code evidence took too long" in timed_out.text

    # Nonexistent repository returns 404
    missing_repo = await api_client.post(
        "/api/chat",
        json={"repository_id": "missing-id", "query": "hello"},
    )
    assert missing_repo.status_code == 404


@pytest.mark.asyncio
async def test_chat_prioritizes_misspelled_class_definition(api_client, db_session, tmp_path, offline_embedder):
    root = tmp_path / "repo"
    git_repo = Repo.init(root, mkdir=True)
    (root / "diagnostics.py").write_text(
        "class Diagnostics:\n    def predict(self, readings):\n        return max(readings) > 10\n",
        encoding="utf-8",
    )
    (root / "test_diagnostics.py").write_text(
        "from diagnostics import Diagnostics\n\n"
        "def test_diagnostics():\n    assert Diagnostics().predict([11])\n",
        encoding="utf-8",
    )
    git_repo.index.add(["diagnostics.py", "test_diagnostics.py"])
    author = Actor("CodeAtlas Tests", "tests@example.invalid")
    git_repo.index.commit("Add diagnostics", author=author, committer=author)
    repository = await IngestionService().ingest_local_repository(db_session, root)
    service = HybridSearchService(
        Settings(indexes_storage_dir=tmp_path / "indexes", groq_chat_model="qwen/qwen3.8-27b"),
        offline_embedder,
    )
    fake_llm = FakeStreamingLLM(["Diagnostics flags high readings [diagnostics.py:1-3]."])
    fake_llm.provider_name = "groq"
    app = api_client._transport.app
    app.dependency_overrides[get_hybrid_search_service] = lambda: service
    app.dependency_overrides[get_llm_provider_override] = lambda: fake_llm

    response = await api_client.post("/api/chat", json={
        "repository_id": repository.id, "query": "explain about diagonstics class in short", "top_k": 1,
    })

    assert response.status_code == 200
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    assert events[0]["context_nodes"][0]["file_path"] == "diagnostics.py"
    assert events[0]["context_nodes"][0]["start_line"] == 1
    assert events[-2]["citations"][0]["status"] == "SOURCE_SUPPORTED"
    assert fake_llm.model == "qwen/qwen3.8-27b"
    follow_up = await api_client.post("/api/chat", json={
        "repository_id": repository.id, "query": "When does it flag a reading?",
        "previous_questions": ["explain about diagonstics class in short"], "top_k": 1,
    })
    assert follow_up.status_code == 200
    assert "diagonstics class" in fake_llm.user_prompt
    assert "return max(readings) > 10" in fake_llm.user_prompt


@pytest.mark.asyncio
async def test_search_and_chat_use_indexed_commit_evidence(api_client, db_session, tmp_path, offline_embedder):
    repo_path = tmp_path / "repo"
    git_repo = Repo.init(repo_path, mkdir=True)
    author = Actor("CodeAtlas Tests", "tests@example.invalid")
    code = repo_path / "lookup.py"
    readme = repo_path / "README.md"
    code.write_text("def lookup():\n    return 'original value'\n", encoding="utf-8")
    readme.write_text("# Original guide\n\nLookup returns the original value.\n", encoding="utf-8")
    git_repo.index.add(["lookup.py", "README.md"])
    indexed = git_repo.index.commit("Initial evidence", author=author, committer=author)

    # A dirty checkout must not contaminate the AST and cache for the original commit.
    code.write_text("\ndef replacement():\n    return 'later value'\n", encoding="utf-8")
    repository = await IngestionService().ingest_local_repository(db_session, repo_path)
    readme.write_text("# Later guide\n\nLookup returns the later value.\n", encoding="utf-8")
    git_repo.index.add(["lookup.py", "README.md"])
    git_repo.index.commit("Move checkout forward", author=author, committer=author)

    service = HybridSearchService(Settings(indexes_storage_dir=tmp_path / "indexes"), offline_embedder)
    app = api_client._transport.app
    app.dependency_overrides[get_hybrid_search_service] = lambda: service
    payload = {"repository_id": repository.id, "commit_sha": indexed.hexsha, "query": "lookup"}
    search = await api_client.post("/api/search", json=payload)
    assert search.status_code == 200
    result = search.json()["results"][0]
    assert result["symbol_id"] == "lookup.lookup"
    assert result["source_snippet"] == "def lookup():\n    return 'original value'"

    fake_llm = FakeStreamingLLM([
        "`lookup` returns the original value, so it avoids a database request [lookup.py:1-2].\n"
        "The guide documents the return value [README.md:3-3].\n"
        "Lookup fetches from a database."
    ])
    app.dependency_overrides[get_llm_provider_override] = lambda: fake_llm
    chat = await api_client.post("/api/chat", json=payload)
    assert chat.status_code == 200
    assert "Original guide" in fake_llm.user_prompt
    assert "Later guide" not in fake_llm.user_prompt
    assert "later value" not in fake_llm.user_prompt
    verification = next(
        json.loads(line.removeprefix("data: "))
        for line in chat.text.splitlines()
        if line.startswith("data: ") and '"status_counts"' in line
    )
    assert verification["status_counts"] == {
        "SOURCE_SUPPORTED": 1, "INFERRED": 1, "CONTRADICTED": 0, "INSUFFICIENT_EVIDENCE": 0,
    }
    assert "fetches from a database" not in verification["answer"]

    async def review(llm, question, claims, topic):
        assert question == "lookup"
        assert len(claims) == 3
        assert "return 'original value'" in claims[0]["citations"][0]["source"]
        assert "Original guide" not in claims[0]["citations"][0]["source"]
        assert claims[1]["group"] == claims[0]["group"]
        return {claims[0]["id"], claims[1]["id"]}

    app.dependency_overrides[get_claim_reviewer] = lambda: review
    reviewed = await api_client.post("/api/chat", json=payload)
    final = next(json.loads(line[6:]) for line in reviewed.text.splitlines()
                 if line.startswith("data: ") and '"status_counts"' in line)
    assert final["answer"] == "`lookup` returns the original value [lookup.py:1-2]."
    assert len(final["citations"]) == 1


@pytest.mark.asyncio
async def test_claim_review_rejects_malformed_model_verdicts():
    candidates = [{"id": 0, "claim": "The function returns a number.", "citations": []}]
    assert await approved_claims(FakeStreamingLLM(["[0]"]), "What does it return?", candidates) == {0}
    for invalid in ('[true]', '[1]', '{"keep":[0]}', 'invalid JSON'):
        assert await approved_claims(FakeStreamingLLM([invalid]), "What does it return?", candidates) is None
