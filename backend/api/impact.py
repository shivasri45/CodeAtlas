from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.database import get_db
from backend.impact.simulator import ImpactSimulator, SymbolNotFoundError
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
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
