import asyncio
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
import re

from git import Repo
from git.exc import BadName, BadObject, GitError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import Settings, get_settings
from backend.graph.builder import BuiltCodeGraph, TwoPassGraphBuilder
from backend.ingestion.security import SecurityValidationError, is_ignored_dir, is_secret_file, redact_secrets, validate_git_ref
from backend.ingestion.snapshot import SnapshotSource
from backend.models.repository import FileBlobCache, Repository
from backend.parsers.base import PARSE_CACHE_VERSION, ParsedFileResult
from backend.parsers.python_parser import PythonTreeSitterParser, rebase_cached_python
from backend.parsers.scip_typescript import SCRIPT_EXTENSIONS, index_scripts

HEX_REF = re.compile(r"[0-9a-fA-F]{7,40}")
GIT_READ_ERRORS = (BadName, BadObject, GitError, OSError, ValueError)
CACHE_QUERY_BATCH_SIZE = 400


class SnapshotUnavailable(LookupError):
    pass


class UnknownGitRef(LookupError):
    pass


@dataclass(slots=True)
class Snapshot:
    sha: str
    files: dict[str, ParsedFileResult]
    graph: BuiltCodeGraph


@dataclass(slots=True)
class CacheStats:
    file_versions: int = 0
    cache_hits: int = 0
    parsed_blobs: int = 0


def _resolve_ref(repo: Repo, ref: str, references: set[str]) -> str:
    if not ref or validate_git_ref(ref) != ref:
        raise SecurityValidationError("Invalid Git reference")
    if ref == "HEAD":
        try:
            return repo.head.commit.hexsha
        except GIT_READ_ERRORS as exc:
            raise UnknownGitRef("Repository has no HEAD commit") from exc

    if len(ref) == 40 and HEX_REF.fullmatch(ref):
        candidates = [ref.lower()]
    elif ref.startswith("refs/"):
        namespaces = ("refs/heads/", "refs/tags/", "refs/remotes/origin/")
        if not ref.startswith(namespaces):
            raise SecurityValidationError("Unsupported Git reference namespace")
        candidates = [ref] if ref in references else []
    else:
        names = {f"refs/heads/{ref}", f"refs/tags/{ref}", f"refs/remotes/origin/{ref}"}
        if ref.startswith("origin/"):
            names.add(f"refs/remotes/{ref}")
        candidates = sorted(references & names)
        if f"refs/heads/{ref}" in candidates and f"refs/remotes/origin/{ref}" in candidates:
            candidates.remove(f"refs/remotes/origin/{ref}")
        if HEX_REF.fullmatch(ref):
            # Disambiguation yields object IDs only, so a SHA-like tag cannot silently win.
            objects = repo.git.rev_parse(f"--disambiguate={ref.lower()}", "--").splitlines()
            candidates.extend(value for value in objects if len(value) == 40)
    resolved = set()
    for candidate in candidates:
        try:
            resolved.add(repo.commit(candidate).hexsha)
        except GIT_READ_ERRORS:
            continue
    if not resolved:
        raise UnknownGitRef(f"Git reference '{ref}' does not resolve to a commit")
    if len(resolved) > 1:
        raise SecurityValidationError(f"Ambiguous Git reference '{ref}'. Use its full ref name or commit SHA")
    return resolved.pop()


def _inventory(repo: Repo, sha: str, settings: Settings) -> dict[str, str]:
    raw = repo.git.ls_tree("-r", "-l", "-z", sha, stdout_as_string=False)
    files = {}
    total_size = 0
    for entry in raw.split(b"\0"):
        if not entry:
            continue
        metadata, encoded_path = entry.split(b"\t", 1)
        mode, kind, blob_sha, size = metadata.split()
        if kind != b"blob" or mode not in {b"100644", b"100755"}:
            continue
        path = encoded_path.decode("utf-8", errors="replace")
        parts = path.split("/")
        if (
            PurePosixPath(path).suffix.lower() not in {*PythonTreeSitterParser.file_extensions, *SCRIPT_EXTENSIONS}
            or "\\" in path or ":" in path or "\ufffd" in path
            or any(part in {"", ".", ".."} or is_ignored_dir(part) for part in parts)
            or is_secret_file(path)
        ):
            continue
        byte_count = int(size)
        total_size += byte_count
        if total_size > settings.max_repo_size_mb * 1024 * 1024 or len(files) >= settings.max_repo_files:
                raise SecurityValidationError("Historical source snapshot exceeds repository limits")
        if byte_count <= settings.max_file_size_bytes:
            files[path] = blob_sha.decode("ascii")
    return files


def _inspect_repository(path: Path, refs: list[str], settings: Settings) -> tuple[list[str], dict[str, dict[str, str]]]:
    try:
        with Repo(path) as repo:
            references = {reference.path for reference in repo.references}
            shas = [_resolve_ref(repo, ref, references) for ref in refs]
            return shas, {sha: _inventory(repo, sha, settings) for sha in dict.fromkeys(shas)}
    except SecurityValidationError:
        raise
    except GIT_READ_ERRORS as exc:
        raise SnapshotUnavailable("Repository Git objects cannot be read") from exc


def _build_snapshots(
    path: Path, inventories: dict[str, dict[str, str]], payloads: dict[str, dict], settings: Settings,
) -> tuple[dict[str, Snapshot], list[dict], CacheStats]:
    parser = PythonTreeSitterParser()
    builder = TwoPassGraphBuilder()
    statistics = CacheStats()
    new_payloads = []
    snapshots = {}
    files_by_version: dict[tuple[str, str], ParsedFileResult | None] = {}
    for sha, inventory in inventories.items():
        source = None
        files = {}
        for file_path, blob_sha in sorted(inventory.items()):
            if Path(file_path).suffix.lower() in SCRIPT_EXTENSIONS:
                continue
            statistics.file_versions += 1
            key = (file_path, blob_sha)
            if key in files_by_version:
                statistics.cache_hits += 1
                if parsed := files_by_version[key]:
                    files[file_path] = parsed
                continue
            payload = payloads.get(blob_sha)
            if payload is not None:
                statistics.cache_hits += 1
                parsed = ParsedFileResult.from_dict(payload)
                if parsed.file_path != file_path:
                    parsed = rebase_cached_python(parsed, file_path)
            else:
                if source is None:
                    source = SnapshotSource(path, sha, settings.max_file_size_bytes)
                    if source.tree is None:
                        raise SnapshotUnavailable("Commit source tree cannot be read")
                content = source.read_text(file_path)
                if content is None:
                    files_by_version[key] = None
                    continue
                parsed = parser.parse_file(file_path, redact_secrets(content))
                statistics.parsed_blobs += 1
                payload = {**parsed.to_dict(), "version": PARSE_CACHE_VERSION}
                payloads[blob_sha] = payload
                new_payloads.append({
                    "blob_sha": blob_sha, "file_path": file_path,
                    "language": parsed.language, "parsed_payload": payload,
                })
            files_by_version[key] = parsed
            files[file_path] = parsed
        scripts = tuple(sorted(file for file in inventory if Path(file).suffix.lower() in SCRIPT_EXTENSIONS))
        script_files, links = index_scripts(path, sha, scripts, settings.max_file_size_bytes)
        files.update((item.file_path, item) for item in script_files)
        # An implementation takes precedence over the same qualified name in a stub.
        build_order = sorted(files, key=lambda path: (not path.lower().endswith(".pyi"), path))
        snapshots[sha] = Snapshot(sha, files, builder.build([files[path] for path in build_order], resolved_links=links))
    return snapshots, new_payloads, statistics


async def load_snapshots(
    session: AsyncSession, repository: Repository, refs: list[str],
) -> tuple[list[Snapshot], CacheStats]:
    if not repository.local_path or repository.status != "ready":
        raise SnapshotUnavailable("Repository must have a completed local import")
    path = Path(repository.local_path)
    repository_id = repository.id
    settings = get_settings()
    shas, inventories = await asyncio.to_thread(_inspect_repository, path, refs, settings)
    blob_shas = sorted({sha for inventory in inventories.values() for sha in inventory.values()})
    payloads = {}
    for offset in range(0, len(blob_shas), CACHE_QUERY_BATCH_SIZE):
        query = select(FileBlobCache.blob_sha, FileBlobCache.parsed_payload).where(
            FileBlobCache.repository_id == repository_id,
            FileBlobCache.blob_sha.in_(blob_shas[offset:offset + CACHE_QUERY_BATCH_SIZE]),
            FileBlobCache.parsed_payload["version"].as_integer() == PARSE_CACHE_VERSION,
        ).order_by(FileBlobCache.file_path)
        for blob_sha, payload in (await session.execute(query)).all():
            payloads.setdefault(blob_sha, payload)

    snapshots, new_payloads, statistics = await asyncio.to_thread(
        _build_snapshots, path, inventories, payloads, settings,
    )
    if new_payloads:
        insert = sqlite_insert if session.bind.dialect.name == "sqlite" else postgres_insert
        # Batch payloads so a large comparison does not exhaust the database's bind parameters.
        for offset in range(0, len(new_payloads), CACHE_QUERY_BATCH_SIZE):
            values = [{"repository_id": repository_id, **row} for row in new_payloads[offset:offset + CACHE_QUERY_BATCH_SIZE]]
            statement = insert(FileBlobCache).values(values)
            await session.execute(statement.on_conflict_do_update(
                index_elements=["repository_id", "blob_sha", "file_path"],
                set_={"parsed_payload": statement.excluded.parsed_payload},
            ))
        await session.commit()
    return [snapshots[sha] for sha in shas], statistics
