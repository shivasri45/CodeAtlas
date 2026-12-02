import json
from pathlib import Path
import pytest
from sqlalchemy import select

from backend.ingestion.scanner import scan_repository_files
from backend.ingestion.security import (
    SecurityValidationError,
    assert_safe_path,
    redact_secrets,
    validate_git_ref,
    validate_github_url,
)
from backend.ingestion.service import IngestionService
from backend.models.repository import CodeEdge, CommitSnapshot, FileBlobCache, Repository


def test_validate_github_url_accepts_valid_https() -> None:
    norm, name = validate_github_url("https://github.com/tiangolo/fastapi")
    assert norm == "https://github.com/tiangolo/fastapi.git"
    assert name == "tiangolo/fastapi"

    norm2, name2 = validate_github_url("https://github.com/org-1/repo.name.git")
    assert norm2 == "https://github.com/org-1/repo.name.git"
    assert name2 == "org-1/repo.name"


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://github.com/owner/repo",
        "file:///etc/passwd",
        "ssh://git@github.com/owner/repo.git",
        "https://127.0.0.1/owner/repo",
        "https://169.254.169.254/latest/meta-data",
        "https://evil.com/owner/repo",
        "https://user:pass@github.com/owner/repo",
        "https://github.com/owner/repo?foo=bar",
        "https://github.com/../etc/passwd",
        "https://github.com/onlyowner",
    ],
)
def test_validate_github_url_blocks_ssrf_and_invalid_urls(bad_url: str) -> None:
    with pytest.raises(SecurityValidationError):
        validate_github_url(bad_url)


def test_validate_git_ref_blocks_injection() -> None:
    assert validate_git_ref("main") == "main"
    assert validate_git_ref("release/v1.0.0") == "release/v1.0.0"
    with pytest.raises(SecurityValidationError):
        validate_git_ref("--upload-pack=evil")
    with pytest.raises(SecurityValidationError):
        validate_git_ref("feature..main")


def test_scanner_skips_secrets_binaries_ignored_dirs_and_redacts(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("secret", encoding="utf-8")
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "mod.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "pkg.js").write_text("console.log(1)", encoding="utf-8")
    (tmp_path / ".env").write_text("DB_PASS=supersecret\n", encoding="utf-8")
    (tmp_path / "private.pem").write_text("key", encoding="utf-8")
    (tmp_path / "image.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")
    (tmp_path / "app.py").write_text(
        'TOKEN = "ghp_1234567890abcdefghij1234567890"\nAWS = "AKIA1234567890ABCDEF"\n',
        encoding="utf-8",
    )

    scanned, skipped = scan_repository_files(tmp_path)
    rel_paths = [f.rel_path for f in scanned]
    assert rel_paths == ["app.py"]
    assert "[REDACTED_GITHUB_TOKEN]" in (scanned[0].content or "")
    assert "[REDACTED_AWS_KEY]" in (scanned[0].content or "")
    assert "ghp_1234567890" not in (scanned[0].content or "")
    assert any("secret:.env" in s for s in skipped)
    assert any("secret:private.pem" in s for s in skipped)
    assert any("binary:image.png" in s for s in skipped)


def test_scanner_blocks_path_traversal_and_enforces_size_limit(tmp_path: Path) -> None:
    outside = tmp_path.parent / "outside_secret.txt"
    outside.write_text("nope", encoding="utf-8")
    with pytest.raises(SecurityValidationError):
        assert_safe_path(tmp_path, tmp_path / ".." / "outside_secret.txt")

    (tmp_path / "big.py").write_text("x = 1\n" * 5000, encoding="utf-8")
    with pytest.raises(SecurityValidationError):
        scan_repository_files(tmp_path, max_repo_size_mb=0)

    assert "PRIVATE_KEY" in redact_secrets("-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----")


@pytest.mark.asyncio
async def test_local_demo_repo_ingestion_commits_cochanges_and_blob_cache(db_session) -> None:
    demo_path = Path(__file__).resolve().parent.parent / "demo-repositories" / "sample-fastapi-app"
    service = IngestionService()
    repo = await service.ingest_local_repository(
        session=db_session,
        local_path=demo_path,
        name="sample-fastapi-app",
    )

    assert repo.status == "ready"
    assert repo.progress == 100
    assert repo.symbol_count > 0
    assert repo.edge_count > 0

    commits = (
        await db_session.execute(
            select(CommitSnapshot).where(CommitSnapshot.repository_id == repo.id)
        )
    ).scalars().all()
    assert len(commits) == 4

    co_edges = (
        await db_session.execute(
            select(CodeEdge).where(
                CodeEdge.repository_id == repo.id,
                CodeEdge.edge_type == "CO_CHANGED",
            )
        )
    ).scalars().all()
    pricing_service_edges = [
        e for e in co_edges
        if e.source_symbol_id == "file:app/pricing.py" and e.target_symbol_id == "file:app/service.py"
    ]
    assert len(pricing_service_edges) == 1
    assert pricing_service_edges[0].metadata_json["co_change_count"] >= 2

    caches = (
        await db_session.execute(
            select(FileBlobCache).where(FileBlobCache.repository_id == repo.id)
        )
    ).scalars().all()
    assert len(caches) >= 7

    # Re-run on same checkout to exercise FileBlobCache hits
    await service.process_local_checkout(db_session, repo, demo_path)
    caches_after = (
        await db_session.execute(
            select(FileBlobCache).where(FileBlobCache.repository_id == repo.id)
        )
    ).scalars().all()
    assert len(caches_after) == len(caches)


@pytest.mark.asyncio
async def test_import_endpoint_validation_and_sse_status(api_client, db_session, monkeypatch) -> None:
    bad_resp = await api_client.post(
        "/api/repositories/import",
        json={"repo_url": "http://127.0.0.1/internal/repo"},
    )
    assert bad_resp.status_code == 400

    async def noop_import(*args, **kwargs):
        return None

    monkeypatch.setattr(IngestionService, "run_github_import_task", noop_import)

    ok_resp = await api_client.post(
        "/api/repositories/import",
        json={"repo_url": "https://github.com/example/sample-app", "branch": "main"},
    )
    assert ok_resp.status_code == 202
    body = ok_resp.json()
    assert body["name"] == "example/sample-app"
    assert body["status"] == "pending"

    # Mark repository ready so SSE stream terminates cleanly after emitting initial event
    repo_row = await db_session.get(Repository, body["id"])
    repo_row.status = "ready"
    repo_row.progress = 100
    repo_row.status_message = "Done"
    await db_session.commit()

    async with api_client.stream("GET", f"/api/repositories/{body['id']}/status") as sse_resp:
        assert sse_resp.status_code == 200
        lines = [line async for line in sse_resp.aiter_lines() if line.startswith("data:")]
        assert len(lines) >= 1
        event_payload = json.loads(lines[0].removeprefix("data:").strip())
        assert event_payload["repository_id"] == body["id"]
        assert event_payload["status"] == "ready"
        assert event_payload["progress"] == 100


def test_clone_github_repository_windows_safe(tmp_path: Path) -> None:
    from git import Repo
    from backend.ingestion.git_extractor import clone_github_repository

    demo_path = Path(__file__).resolve().parent.parent / "demo-repositories" / "sample-fastapi-app"
    dest = tmp_path / "cloned_repo"
    cloned = clone_github_repository(str(demo_path), dest, branch="main", timeout_seconds=30)
    assert cloned.head.is_valid()
    assert (dest / "app" / "routes.py").exists()

    first_commit = list(Repo(str(demo_path)).iter_commits())[-1].hexsha
    dest_commit = tmp_path / "cloned_commit"
    cloned_at_commit = clone_github_repository(str(demo_path), dest_commit, commit=first_commit, timeout_seconds=30)
    assert cloned_at_commit.head.commit.hexsha == first_commit
