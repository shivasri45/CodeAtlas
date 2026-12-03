from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
from uuid import uuid4

from backend.core.config import get_settings


def create_record(generation: str, count: int) -> dict:
    return {
        "id": uuid4().hex, "generation": generation, "status": "queued",
        "created_at": datetime.now(timezone.utc).isoformat(), "total_questions": count,
        "completed_questions": 0,
    }


def save_record(record: dict, directory: Path | None = None) -> Path:
    folder = directory or get_settings().evaluation_storage_dir
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{record['id']}.json"
    with tempfile.NamedTemporaryFile(dir=folder, delete=False, mode="w", encoding="utf-8") as handle:
        temporary = Path(handle.name)
        json.dump(record, handle, indent=2, ensure_ascii=False)
    try:
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def get_record(run_id: str, directory: Path | None = None) -> dict | None:
    folder = directory or get_settings().evaluation_storage_dir
    try:
        return json.loads((folder / f"{run_id}.json").read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def list_records(directory: Path | None = None) -> list[dict]:
    folder = directory or get_settings().evaluation_storage_dir
    files = sorted(folder.glob("*.json"), key=lambda file: file.stat().st_mtime, reverse=True)[:30]
    entries = []
    for file in files:
        result = get_record(file.stem, folder)
        if result is not None:
            result.pop("questions", None)
            entries.append(result)
    return entries
