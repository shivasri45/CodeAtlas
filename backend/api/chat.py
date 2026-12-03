import asyncio
import json
from pathlib import Path
import time
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from backend.api.search import get_hybrid_search_service
from backend.core.database import get_db
from backend.core.workspace import snapshot_rows
from backend.impact.simulator import build_nx_graph_from_rows
from backend.ingestion.snapshot import SnapshotSource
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
from backend.retrieval.context_builder import GraphRagContextBuilder
from backend.retrieval.embedder import EmbeddingUnavailableError
from backend.retrieval.hybrid_index import HybridSearchService
from backend.schemas.chat import ChatRequest, ChatVerificationPayload, ContextNodeSummary
from backend.temporal.snapshots import load_snapshots

router = APIRouter(prefix="/api", tags=["chat"])


def get_llm_provider_override() -> BaseLLMProvider | None:
    return None


@router.post("/chat")
async def chat_with_repository(
    payload: ChatRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    search_service: HybridSearchService = Depends(get_hybrid_search_service),
    provider_override: BaseLLMProvider | None = Depends(get_llm_provider_override),
) -> EventSourceResponse:
    t0 = time.perf_counter()
    repo = await db.get(Repository, payload.repository_id)
    if repo is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found")

    commit_sha = await search_service.resolve_commit_sha(
        session=db,
        repository_id=payload.repository_id,
        commit_sha=payload.commit_sha,
    )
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
    top_k = payload.top_k if "top_k" in payload.model_fields_set else settings.rag_top_k
    max_context_tokens = (
        payload.max_context_tokens
        if "max_context_tokens" in payload.model_fields_set
        else settings.rag_max_context_tokens
    )
    try:
        index = await search_service.get_or_build_index(db, payload.repository_id, commit_sha)
        seed_hits = await asyncio.to_thread(index.search, payload.query, top_k)
    except EmbeddingUnavailableError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc

    symbols = list(
        (
            await db.execute(
                select(CodeSymbol).where(
                    CodeSymbol.repository_id == payload.repository_id,
                    CodeSymbol.commit_sha == commit_sha,
                )
            )
        ).scalars().all()
    )
    edges = list(
        (
            await db.execute(
                select(CodeEdge).where(
                    CodeEdge.repository_id == payload.repository_id,
                    CodeEdge.commit_sha == commit_sha,
                )
            )
        ).scalars().all()
    )

    if not symbols:
        (snapshot,), _ = await load_snapshots(db, repo, [commit_sha])
        symbols, edges = snapshot_rows(repo.id, snapshot)
    graph, _ = build_nx_graph_from_rows(symbols, edges)
    chunks_by_symbol = {c.symbol_id: c for c in index.chunks}
    repo_local_path = Path(repo.local_path) if repo.local_path else None

    def build_context():
        return GraphRagContextBuilder().build_context(
            seed_hits=seed_hits,
            graph=graph,
            chunks_by_symbol=chunks_by_symbol,
            source=SnapshotSource(repo_local_path, commit_sha, settings.max_file_size_bytes),
            max_hops=payload.max_hops,
            max_context_tokens=max_context_tokens,
        )

    rag_context = await asyncio.to_thread(build_context)
    user_prompt = build_rag_user_prompt(payload.query, rag_context.wrapped_context)
    model_name = payload.model or llm.default_model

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
        try:
            async for token in llm.stream_chat(
                system_prompt=SYSTEM_PROMPT,
                user_prompt=user_prompt,
                model=model_name,
                temperature=payload.temperature,
            ):
                if await request.is_disconnected():
                    return
                token_parts.append(token)
                yield {
                    "event": "token",
                    "data": json.dumps({"token": token}),
                }
        except LLMProviderError as exc:
            yield {
                "event": "error",
                "data": json.dumps({"detail": str(exc), "provider": llm.provider_name}),
            }
            return

        full_answer = "".join(token_parts)
        verified = CitationVerifier().verify_response(
            answer=full_answer,
            symbols=symbols,
            commit_sha=commit_sha,
            evidence_spans=[(c.file_path, c.start_line, c.end_line) for c in context_summaries],
            readme_span=rag_context.readme_span,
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

    return EventSourceResponse(event_stream())
