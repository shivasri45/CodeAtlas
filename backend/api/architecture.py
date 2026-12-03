import asyncio

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.phase3 import repository_snapshots
from backend.core.database import get_db
from backend.graph.drift import compare_architecture
from backend.schemas.phase3 import ArchitectureRequest

router = APIRouter(prefix="/api/architecture", tags=["architecture"])


@router.post("/rules")
async def compare_rules(payload: ArchitectureRequest, db: AsyncSession = Depends(get_db)) -> dict:
    _, (base, target), _ = await repository_snapshots(
        db, payload.repository_id, [payload.base_ref, payload.target_ref],
    )
    report = await asyncio.to_thread(compare_architecture, base, target, payload.rules)
    return {
        "repository_id": payload.repository_id, "base_sha": base.sha, "target_sha": target.sha,
        **report,
    }
