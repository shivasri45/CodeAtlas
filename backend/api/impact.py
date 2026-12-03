import asyncio
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.database import get_db
from backend.core.workspace import snapshot_rows
from backend.api.phase3 import repository_snapshots
from backend.impact.simulator import ImpactSimulator, SymbolNotFoundError, build_nx_graph_from_rows
from backend.schemas.impact import ImpactAnalyzeRequest, ImpactAnalyzeResponse

router = APIRouter(prefix="/api/impact", tags=["impact"])


@router.post("/analyze", response_model=ImpactAnalyzeResponse)
async def analyze_impact(
    payload: ImpactAnalyzeRequest,
    db: AsyncSession = Depends(get_db),
) -> ImpactAnalyzeResponse:
    simulator = ImpactSimulator()
    try:
        return await simulator.analyze_from_db(
            session=db,
            repository_id=payload.repository_id,
            target_symbol_id=payload.target_symbol_id,
            action=payload.action,
            commit_sha=payload.commit_sha,
            dependency_target_id=payload.dependency_target_id,
            max_depth=payload.max_depth,
        )
    except SymbolNotFoundError as exc:
        if not payload.commit_sha:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    _, (snapshot,), _ = await repository_snapshots(db, payload.repository_id, [payload.commit_sha])

    def analyze_snapshot():
        symbols, edges = snapshot_rows(payload.repository_id, snapshot)
        graph, symbol_map = build_nx_graph_from_rows(symbols, edges)
        return simulator.analyze_graph(
            graph, symbol_map, payload.repository_id, snapshot.sha, payload.target_symbol_id,
            payload.action, payload.dependency_target_id, payload.max_depth,
        )

    try:
        return await asyncio.to_thread(analyze_snapshot)
    except SymbolNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
