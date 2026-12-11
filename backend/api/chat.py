import asyncio
from collections.abc import Awaitable, Callable
from contextlib import aclosing
import json
from pathlib import Path
import time
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from backend.api.search import get_hybrid_search_service
from backend.core.database import get_db
from backend.core.workspace import snapshot_rows
from backend.impact.simulator import build_nx_graph_from_rows
from backend.llm import (
    BaseLLMProvider,
    CitationVerifier,
    LLMConfigurationError,
    LLMProviderError,
    SYSTEM_PROMPT,
    build_rag_user_prompt,
    create_llm_provider,
)
from backend.models.repository import CodeEdge, CodeSymbol, Repository
from backend.llm.answer_boundaries import correct_quoted_length_boundaries
from backend.llm.claim_review import approved_claims, review_candidates
from backend.llm.prompts import previous_topic
from backend.retrieval.context_builder import GraphRagContextBuilder
from backend.retrieval.embedder import EmbeddingUnavailableError
from backend.retrieval.hybrid_index import HybridSearchService
from backend.schemas.chat import ChatRequest, ChatVerificationPayload, ContextNodeSummary
from backend.temporal.snapshots import load_snapshots

router = APIRouter(prefix="/api", tags=["chat"])
EVIDENCE_TIMEOUT = 45
FIRST_TOKEN_TIMEOUT = 25
TOKEN_IDLE_TIMEOUT = 15
ANSWER_TIMEOUT = 70


def get_llm_provider_override() -> BaseLLMProvider | None:
    return None


def get_claim_reviewer():
    return approved_claims


@router.post("/chat")
async def chat_with_repository(
    payload: ChatRequest,
    db: AsyncSession = Depends(get_db),
    search_service: HybridSearchService = Depends(get_hybrid_search_service),
    provider_override: BaseLLMProvider | None = Depends(get_llm_provider_override),
    review_claims: Callable[..., Awaitable[set[int] | None]] = Depends(get_claim_reviewer),
) -> EventSourceResponse:
    t0 = time.perf_counter()
    repo = await db.get(Repository, payload.repository_id)
    if repo is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found")

    try:
        async with asyncio.timeout(10):
            commit_sha = await search_service.resolve_commit_sha(db, payload.repository_id, payload.commit_sha)
    except TimeoutError as exc:
        raise HTTPException(504, "Selecting this revision took too long. Try again.") from exc
    if not commit_sha:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No indexed commit '{payload.commit_sha or 'latest'}' found for repository",
        )

    try:
        llm = provider_override or create_llm_provider(payload.provider)
    except LLMConfigurationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    settings = search_service.settings
    chat_model = settings.groq_chat_model if llm.provider_name == "groq" else None
    model_name = payload.model or chat_model or llm.default_model
    top_k = payload.top_k if "top_k" in payload.model_fields_set else settings.rag_top_k
    max_context_tokens = (
        payload.max_context_tokens
        if "max_context_tokens" in payload.model_fields_set
        else settings.rag_max_context_tokens
    )
    if "max_context_tokens" not in payload.model_fields_set and llm.provider_name == "groq" and model_name == "qwen/qwen3.8-27b":
        max_context_tokens = min(max_context_tokens, 2500)
    topic = previous_topic(payload.query, payload.previous_questions)
    search_query = f"{payload.query}\n{topic}" if topic else payload.query
    async def prepare_evidence():
        index = await search_service.get_or_build_index(db, payload.repository_id, commit_sha, allow_lexical=True)
        if index.evidence_graph is None:
            if any(chunk.symbol_id.startswith("js:") for chunk in index.chunks):
                (snapshot,), _ = await load_snapshots(db, repo, [commit_sha])
                symbols, edges = snapshot_rows(repo.id, snapshot)
            else:
                symbols = list((await db.scalars(select(CodeSymbol).where(
                    CodeSymbol.repository_id == repo.id, CodeSymbol.commit_sha == commit_sha,
                ))).all())
                edges = list((await db.scalars(select(CodeEdge).where(
                    CodeEdge.repository_id == repo.id, CodeEdge.commit_sha == commit_sha,
                ))).all())
                if not symbols:
                    (snapshot,), _ = await load_snapshots(db, repo, [commit_sha])
                    symbols, edges = snapshot_rows(repo.id, snapshot)

            graph, _ = await asyncio.to_thread(build_nx_graph_from_rows, symbols, edges)
            index.evidence_graph = (symbols, graph)

        symbols, graph = index.evidence_graph
        repo_local_path = Path(repo.local_path) if repo.local_path else None

        def build_context():
            return GraphRagContextBuilder().build_context(
                seed_hits=index.search_for_chat(search_query, top_k),
                graph=graph,
                chunks_by_symbol={chunk.symbol_id: chunk for chunk in index.chunks},
                snapshot_ref=(repo_local_path, commit_sha, settings.max_file_size_bytes),
                max_hops=payload.max_hops,
                max_context_tokens=max_context_tokens,
                query=search_query,
            )

        return symbols, await asyncio.to_thread(build_context)

    try:
        async with asyncio.timeout(EVIDENCE_TIMEOUT):
            symbols, rag_context = await prepare_evidence()
    except TimeoutError as exc:
        raise HTTPException(504, "Finding code evidence took too long. Try again in a moment.") from exc
    except EmbeddingUnavailableError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc

    user_prompt = build_rag_user_prompt(payload.query, rag_context.wrapped_context, topic)

    context_summaries = [
        ContextNodeSummary(
            symbol_id=n.symbol_id,
            file_path=n.file_path,
            start_line=n.start_line,
            end_line=n.end_line,
            relation=n.relation,
            hop_distance=n.hop_distance,
            score=n.score,
        )
        for n in rag_context.selected_nodes
    ]

    async def event_stream():
        yield {
            "event": "context",
            "data": json.dumps(
                {
                    "repository_id": payload.repository_id,
                    "commit_sha": commit_sha,
                    "context_tokens_used": rag_context.total_tokens,
                    "readme_included": rag_context.readme_included,
                    "context_nodes": [c.model_dump() for c in context_summaries],
                }
            ),
        }

        token_parts: list[str] = []
        deadline = time.monotonic() + ANSWER_TIMEOUT
        tokens = llm.stream_chat(
            system_prompt=SYSTEM_PROMPT,
            user_prompt=user_prompt,
            model=model_name,
            temperature=payload.temperature,
        )
        error = ""
        try:
            async with aclosing(tokens):
                while True:
                    idle = TOKEN_IDLE_TIMEOUT if token_parts else FIRST_TOKEN_TIMEOUT
                    async with asyncio.timeout(min(idle, deadline - time.monotonic())):
                        token = await anext(tokens, None)
                    if token is None:
                        break
                    token_parts.append(token)
                    yield {"event": "token", "data": json.dumps({"token": token})}
        except TimeoutError:
            error = ("The answer stopped arriving. Try again." if token_parts
                     else "The model took too long to start answering. Try again.")
        except LLMProviderError as exc:
            error = str(exc)
        if not token_parts and not error:
            error = "The model returned an empty answer. Try again."
        if error:
            yield {"event": "error", "data": json.dumps({"detail": error, "provider": llm.provider_name})}
            return

        full_answer = correct_quoted_length_boundaries("".join(token_parts), rag_context.wrapped_context)
        verifier = CitationVerifier()
        evidence_spans = [(c.file_path, c.start_line, c.end_line) for c in context_summaries]
        verified = verifier.verify_response(
            answer=full_answer,
            symbols=symbols,
            commit_sha=commit_sha,
            evidence_spans=evidence_spans,
            readme_span=rag_context.readme_span,
        )
        candidates = review_candidates(verified, rag_context, payload.query)
        if candidates:
            yield {"event": "review", "data": "{}"}
        approved = await review_claims(llm, payload.query, candidates, topic) if candidates else set()
        if approved is None:
            full_answer = "I couldn't finish checking the cited lines. Try again."
        else:
            accepted: dict[int, str] = {}
            for claim in candidates:
                if claim["id"] in approved:
                    current = accepted.get(claim["group"])
                    if current is None or len(claim["claim"]) < len(current):
                        accepted[claim["group"]] = claim["claim"]
            full_answer = "\n".join(accepted.values())
            if not full_answer:
                full_answer = "Insufficient evidence in indexed repository to confirm an answer."
        verified = verifier.verify_response(
            full_answer, symbols, commit_sha, evidence_spans=evidence_spans, readme_span=rag_context.readme_span,
        )
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        verification_payload = ChatVerificationPayload(
            repository_id=payload.repository_id,
            commit_sha=commit_sha,
            provider=llm.provider_name,
            model=model_name,
            answer=full_answer,
            insufficient_evidence=verified["insufficient_evidence"],
            has_hallucinations=verified["has_hallucinations"],
            status_counts=verified["status_counts"],
            citations=verified["citations"],
            claims=verified["claims"],
            context_nodes=context_summaries,
            context_tokens_used=rag_context.total_tokens,
            latency_ms=latency_ms,
        )
        yield {
            "event": "citations",
            "data": verification_payload.model_dump_json(),
        }
        yield {"event": "done", "data": "{}"}

    return EventSourceResponse(event_stream(), headers={"Cache-Control": "no-cache, no-transform"})
