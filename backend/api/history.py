import asyncio
from dataclasses import asdict
from pathlib import Path
from time import perf_counter

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.chat import get_llm_provider_override
from backend.api.phase3 import repository_snapshots
from backend.core.database import get_db
from backend.llm import BaseLLMProvider
from backend.schemas.phase3 import HistoryRequest
from backend.temporal.diff import commit_messages, compare_snapshots
from backend.temporal.explain import explain_changes
from backend.temporal.snapshots import GIT_READ_ERRORS

router = APIRouter(prefix="/api/history", tags=["history"])


@router.post("/compare")
async def compare_history(
    payload: HistoryRequest,
    db: AsyncSession = Depends(get_db),
    provider_override: BaseLLMProvider | None = Depends(get_llm_provider_override),
) -> dict:
    started_at = perf_counter()
    repository, (base, target), stats = await repository_snapshots(
        db, payload.repository_id, [payload.base_ref, payload.target_ref],
    )
    try:
        comparison, documented = await asyncio.gather(
            asyncio.to_thread(compare_snapshots, base, target),
            asyncio.to_thread(commit_messages, Path(repository.local_path), base.sha, target.sha),
        )
    except GIT_READ_ERRORS as exc:
        raise HTTPException(status_code=409, detail="Repository history cannot be read") from exc
    analysis_latency = round((perf_counter() - started_at) * 1000, 2)
    inferred = None
    if payload.explain:
        inferred = await explain_changes(comparison, payload.provider, provider_override)
    return {
        "repository_id": payload.repository_id, "base_sha": base.sha, "target_sha": target.sha,
        **comparison,
        "commit_messages": {"kind": "DOCUMENTED_COMMIT_MESSAGES", **documented},
        "explanation": inferred,
        "cache": asdict(stats),
        "analysis_latency_ms": analysis_latency,
    }
