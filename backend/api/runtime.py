import asyncio
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.phase3 import repository_snapshots
from backend.core.database import get_db
from backend.models.repository import _utcnow
from backend.models.runtime import RuntimeReport
from backend.runtime.analytics import analytics, normalize_coverage
from backend.runtime.artifacts import ArtifactError, MAX_ARTIFACT_BYTES, parse_artifact, parse_json
from backend.schemas.phase3 import ArtifactFormat, RuntimeImportRequest

router = APIRouter(prefix="/api", tags=["runtime"])
XML_MEDIA_TYPES = {"application/xml", "text/xml"}


async def _read_artifact(request: Request) -> str:
    length = request.headers.get("content-length")
    if length is not None and (not length.isascii() or not length.isdecimal() or len(length) > 20):
        raise HTTPException(status_code=400, detail="Invalid Content-Length")
    if length is not None and int(length) > MAX_ARTIFACT_BYTES:
        raise HTTPException(status_code=413, detail="Runtime artifact exceeds the 5 MiB limit")
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > MAX_ARTIFACT_BYTES:
            raise HTTPException(status_code=413, detail="Runtime artifact exceeds the 5 MiB limit")
        content.extend(chunk)
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=422, detail="Runtime artifacts must use UTF-8") from exc


@router.post(
    "/runtime/import",
    openapi_extra={"requestBody": {"required": True, "content": {
        "application/json": {"schema": RuntimeImportRequest.model_json_schema()},
        "application/xml": {"schema": {"type": "string"}},
    }}},
)
async def import_runtime(
    request: Request,
    db: AsyncSession = Depends(get_db),
    repository_id: str | None = Query(default=None, min_length=1, max_length=36),
    ref: str = Query(default="HEAD", min_length=1, max_length=255),
    artifact_format: ArtifactFormat | None = None,
) -> dict:
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type not in XML_MEDIA_TYPES | {"application/json"}:
        raise HTTPException(status_code=415, detail="Use application/json or application/xml")
    content = await _read_artifact(request)
    try:
        if repository_id is None and media_type == "application/json":
            payload = RuntimeImportRequest.model_validate(await asyncio.to_thread(parse_json, content))
        else:
            payload = RuntimeImportRequest(
                repository_id=repository_id,
                ref=ref,
                artifact_format=artifact_format or ("coverage_xml" if media_type in XML_MEDIA_TYPES else "pytest_json"),
                artifact=content,
            )
        raw = await asyncio.to_thread(parse_artifact, payload.artifact_format, payload.artifact)
    except (ArtifactError, ValidationError) as exc:
        detail = str(exc) if isinstance(exc, ArtifactError) else "Invalid runtime import metadata or artifact format"
        raise HTTPException(status_code=422, detail=detail) from exc
    repository, (snapshot,), _ = await repository_snapshots(db, payload.repository_id, [payload.ref])
    try:
        coverage = await asyncio.to_thread(normalize_coverage, raw, snapshot, Path(repository.local_path))
    except ArtifactError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    insert = sqlite_insert if db.bind.dialect.name == "sqlite" else postgres_insert
    statement = insert(RuntimeReport).values(
        repository_id=payload.repository_id, commit_sha=snapshot.sha, artifact_format=payload.artifact_format,
        coverage_payload=coverage, imported_at=_utcnow(),
    )
    statement = statement.on_conflict_do_update(
        index_elements=["repository_id", "commit_sha"],
        set_={
            "artifact_format": statement.excluded.artifact_format,
            "coverage_payload": statement.excluded.coverage_payload,
            "imported_at": statement.excluded.imported_at,
        },
    ).returning(RuntimeReport.id)
    report_id = (await db.execute(statement)).scalar_one()
    await db.commit()
    return {
        "repository_id": payload.repository_id, "commit_sha": snapshot.sha,
        "report_id": report_id, "artifact_format": payload.artifact_format,
        **(await asyncio.to_thread(analytics, snapshot, coverage)),
    }


@router.get("/analytics/{id}")
async def get_analytics(
    id: str, ref: str = Query(default="HEAD", min_length=1, max_length=255),
    db: AsyncSession = Depends(get_db),
) -> dict:
    _, (snapshot,), _ = await repository_snapshots(db, id, [ref])
    report = await db.scalar(select(RuntimeReport).where(
        RuntimeReport.repository_id == id, RuntimeReport.commit_sha == snapshot.sha,
    ))
    coverage = report.coverage_payload if report else None
    return {
        "repository_id": id, "commit_sha": snapshot.sha, "report_id": report.id if report else None,
        "artifact_format": report.artifact_format if report else None,
        **(await asyncio.to_thread(analytics, snapshot, coverage)),
    }
