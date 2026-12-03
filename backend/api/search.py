from functools import lru_cache
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.database import get_db
from backend.models.repository import Repository
from backend.retrieval.embedder import EmbeddingUnavailableError
from backend.retrieval.hybrid_index import HybridSearchService
from backend.schemas.retrieval import SearchRequest, SearchResponse, SearchResultItem

router = APIRouter(prefix="/api", tags=["search"])


@lru_cache
def get_hybrid_search_service() -> HybridSearchService:
    return HybridSearchService()


@router.post("/search", response_model=SearchResponse)
async def hybrid_search(
    payload: SearchRequest,
    db: AsyncSession = Depends(get_db),
    search_service: HybridSearchService = Depends(get_hybrid_search_service),
) -> SearchResponse:
    repo = await db.get(Repository, payload.repository_id)
    if repo is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found")

    try:
        commit_sha, hits, latency_ms = await search_service.search_repository(
            session=db,
            repository_id=payload.repository_id,
            query=payload.query,
            commit_sha=payload.commit_sha,
            top_k=payload.top_k,
            symbol_types=payload.symbol_types,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except EmbeddingUnavailableError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc

    return SearchResponse(
        repository_id=payload.repository_id,
        commit_sha=commit_sha,
        query=payload.query,
        total_results=len(hits),
        latency_ms=latency_ms,
        results=[
            SearchResultItem(
                symbol_id=h.chunk.symbol_id,
                name=h.chunk.name,
                qualified_name=h.chunk.qualified_name,
                symbol_type=h.chunk.symbol_type,
                file_path=h.chunk.file_path,
                start_line=h.chunk.start_line,
                end_line=h.chunk.end_line,
                signature=h.chunk.signature,
                docstring=h.chunk.docstring,
                source_snippet=h.chunk.source_snippet,
                callers=h.chunk.callers,
                callees=h.chunk.callees,
                rrf_score=h.rrf_score,
                semantic_score=h.semantic_score,
                semantic_rank=h.semantic_rank,
                bm25_score=h.bm25_score,
                bm25_rank=h.bm25_rank,
            )
            for h in hits
        ],
    )
