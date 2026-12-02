import asyncio
from datetime import datetime, timezone
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sse_starlette.sse import EventSourceResponse

from backend.core.database import get_db, get_session_factory
from backend.ingestion.progress import progress_broker
from backend.ingestion.security import SecurityValidationError
from backend.ingestion.service import IngestionService
from backend.models.repository import Repository
from backend.schemas.repository import (
    RepositoryImportRequest,
    RepositoryImportResponse,
    RepositoryStatusEvent,
)

router = APIRouter(prefix="/api/repositories", tags=["repositories"])


@router.post(
    "/import",
    response_model=RepositoryImportResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def import_repository(
    payload: RepositoryImportRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> RepositoryImportResponse:
    service = IngestionService()
    try:
        repo_row = await service.create_github_import(
            session=db,
            repo_url=payload.repo_url,
            branch=payload.branch,
            tag=payload.tag,
            commit=payload.commit,
        )
    except SecurityValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    background_tasks.add_task(
        service.run_github_import_task,
        session_factory,
        repo_row.id,
        payload.branch,
        payload.tag,
        payload.commit,
    )
    return RepositoryImportResponse(
        id=repo_row.id,
        name=repo_row.name,
        repo_url=repo_row.repo_url,
        requested_ref=repo_row.requested_ref,
        status=repo_row.status,
        progress=repo_row.progress,
        status_message=repo_row.status_message,
    )


@router.get("/{repository_id}/status")
async def stream_repository_status(
    repository_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> EventSourceResponse:
    repo_row = await db.get(Repository, repository_id)
    if repo_row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found")

    initial_event = RepositoryStatusEvent(
        repository_id=repo_row.id,
        status=repo_row.status,  # type: ignore[arg-type]
        progress=repo_row.progress,
        message=repo_row.status_message,
        error_message=repo_row.error_message,
        file_count=repo_row.file_count,
        symbol_count=repo_row.symbol_count,
        edge_count=repo_row.edge_count,
        timestamp=repo_row.updated_at or datetime.now(timezone.utc),
    )

    async def event_generator():
        yield {
            "event": "status",
            "data": initial_event.model_dump_json(),
        }
        if initial_event.status in {"ready", "failed"}:
            return

        queue = progress_broker.subscribe(repository_id)
        try:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield {
                        "event": "status",
                        "data": event.model_dump_json(),
                    }
                    if event.status in {"ready", "failed"}:
                        break
                except asyncio.TimeoutError:
                    yield {"event": "ping", "data": "{}"}
        finally:
            progress_broker.unsubscribe(repository_id, queue)

    return EventSourceResponse(event_generator())
