from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from backend.ingestion.security import SecurityValidationError
from backend.models.repository import Repository
from backend.temporal.snapshots import CacheStats, Snapshot, SnapshotUnavailable, UnknownGitRef, load_snapshots


async def repository_snapshots(
    session: AsyncSession, repository_id: str, refs: list[str],
) -> tuple[Repository, list[Snapshot], CacheStats]:
    repository = await session.get(Repository, repository_id)
    if repository is None:
        raise HTTPException(status_code=404, detail="Repository not found")
    try:
        snapshots, stats = await load_snapshots(session, repository, refs)
    except UnknownGitRef as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SnapshotUnavailable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except SecurityValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return repository, snapshots, stats
