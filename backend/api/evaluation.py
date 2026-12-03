import asyncio
import logging
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from backend.api.chat import get_llm_provider_override
from backend.api.search import get_hybrid_search_service
from backend.core.database import get_session_factory
from backend.evaluation.dataset import load_dataset
from backend.evaluation.results import create_record, get_record, list_records, save_record
from backend.evaluation.runner import run_benchmark
from backend.llm import BaseLLMProvider, LLMConfigurationError, create_llm_provider
from backend.retrieval.embedder import EmbeddingUnavailableError

router = APIRouter(prefix="/api/evaluation", tags=["evaluation"])
logger = logging.getLogger("codeatlas.evaluation")


class RunRequest(BaseModel):
    generation: Literal["off", "llm"] = "off"
    top_k: int = Field(default=5, ge=1, le=12)


@router.post("/run", status_code=202)
async def start(
    payload: RunRequest, request: Request, tasks: BackgroundTasks,
    factory=Depends(get_session_factory), search=Depends(get_hybrid_search_service),
    provider_override: BaseLLMProvider | None = Depends(get_llm_provider_override),
) -> dict:
    if getattr(request.app.state, "benchmark_active", None):
        raise HTTPException(409, "A benchmark is already running")
    try:
        provider = (provider_override or create_llm_provider()) if payload.generation == "llm" else None
    except LLMConfigurationError as exc:
        raise HTTPException(422, str(exc)) from exc
    dataset = load_dataset()
    record = create_record(payload.generation, len(dataset.questions))
    request.app.state.benchmark_active = record["id"]
    initial = record.copy()
    try:
        await asyncio.to_thread(save_record, initial)
    except Exception:
        request.app.state.benchmark_active = None
        raise

    async def execute():
        def progress(count: int):
            record["completed_questions"] = count
            save_record(record)

        record["status"] = "running"
        try:
            await asyncio.to_thread(save_record, record)
            async with factory() as db:
                async with asyncio.timeout(7200):
                    result = await run_benchmark(db, factory, dataset, search.embedder, provider, payload.top_k, progress=progress)
            record.update(result, status="completed")
        except EmbeddingUnavailableError:
            record.update(status="failed", error="The configured embedding model could not load")
        except Exception:
            logger.exception("Benchmark %s failed", record["id"])
            record.update(status="failed", error="Benchmark could not finish. Check server logs for details.")
        finally:
            try:
                await asyncio.to_thread(save_record, record)
            finally:
                request.app.state.benchmark_active = None

    tasks.add_task(execute)
    return initial


def _visible(run: dict, active: str | None) -> dict:
    if run["status"] in {"queued", "running"} and run["id"] != active:
        return {**run, "status": "failed", "error": "This run was interrupted before it finished."}
    return run


@router.get("/runs")
async def runs(request: Request) -> list[dict]:
    active = getattr(request.app.state, "benchmark_active", None)
    return [_visible(item, active) for item in await asyncio.to_thread(list_records)]


@router.get("/runs/{run_id}")
async def run_detail(run_id: UUID, request: Request) -> dict:
    result = await asyncio.to_thread(get_record, run_id.hex)
    if result is None:
        raise HTTPException(404, "Benchmark run not found")
    return _visible(result, getattr(request.app.state, "benchmark_active", None))
