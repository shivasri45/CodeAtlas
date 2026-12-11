import asyncio
from dataclasses import asdict
from pathlib import Path
import shutil
from git import Repo
from sqlalchemy import delete, inspect, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.core.config import Settings, get_settings
from backend.graph.builder import TwoPassGraphBuilder
from backend.ingestion.git_extractor import (
    clone_github_repository,
    extract_commit_history,
    get_head_blob_shas,
)
from backend.ingestion.progress import make_status_event, progress_broker
from backend.ingestion.scanner import scan_repository_files
from backend.ingestion.security import redact_secrets, validate_git_ref, validate_github_url
from backend.ingestion.snapshot import SnapshotSource
from backend.models.repository import (
    CodeEdge,
    CodeSymbol,
    CommitSnapshot,
    FileBlobCache,
    Repository,
)
from backend.parsers import ParsedFileResult, create_default_registry
from backend.parsers.base import PARSE_CACHE_VERSION
from backend.parsers.scip_typescript import SCRIPT_EXTENSIONS, index_scripts


class IngestionService:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.parser_registry = create_default_registry()
        self.graph_builder = TwoPassGraphBuilder()

    async def create_github_import(
        self,
        session: AsyncSession,
        repo_url: str,
        branch: str | None = None,
        tag: str | None = None,
        commit: str | None = None,
    ) -> Repository:
        normalized_url, repo_name = validate_github_url(repo_url)
        validated_branch = validate_git_ref(branch)
        validated_tag = validate_git_ref(tag)
        validated_commit = validate_git_ref(commit)
        requested_ref = validated_commit or validated_tag or validated_branch

        repo_row = Repository(
            name=repo_name,
            repo_url=normalized_url,
            requested_ref=requested_ref,
            status="pending",
            progress=0,
            status_message="Queued for ingestion",
        )
        session.add(repo_row)
        await session.commit()
        await session.refresh(repo_row)

        progress_broker.publish(
            make_status_event(
                repository_id=repo_row.id,
                status="pending",
                progress=0,
                message="Queued for ingestion",
            )
        )
        return repo_row

    async def run_github_import_task(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        repository_id: str,
        branch: str | None = None,
        tag: str | None = None,
        commit: str | None = None,
    ) -> None:
        async with session_factory() as session:
            repo_row = await session.get(Repository, repository_id)
            if repo_row is None:
                return
            dest_dir = (self.settings.repos_storage_dir / repository_id).resolve()
            if dest_dir.exists():
                shutil.rmtree(dest_dir, ignore_errors=True)
            try:
                await self._update_status(
                    session, repo_row, "cloning", 15, f"Cloning {repo_row.repo_url}"
                )
                await asyncio.to_thread(
                    clone_github_repository,
                    repo_row.repo_url,
                    dest_dir,
                    branch,
                    tag,
                    commit,
                    self.settings.clone_timeout_seconds,
                )
                repo_row.local_path = str(dest_dir)
                await session.commit()
                await self.process_local_checkout(session, repo_row, dest_dir)
            except Exception as exc:
                await self._mark_failed(session, repo_row, str(exc))

    async def ingest_local_repository(
        self,
        session: AsyncSession,
        local_path: Path,
        name: str | None = None,
        repo_url: str | None = None,
    ) -> Repository:
        resolved = local_path.resolve()
        repo_row = Repository(
            name=name or resolved.name,
            repo_url=repo_url or f"local://{resolved.name}",
            local_path=str(resolved),
            status="pending",
            progress=0,
            status_message="Starting local repository ingestion",
        )
        session.add(repo_row)
        await session.commit()
        await session.refresh(repo_row)
        try:
            await self.process_local_checkout(session, repo_row, resolved)
        except Exception as exc:
            await self._mark_failed(session, repo_row, str(exc))
            raise
        return repo_row

    async def process_local_checkout(
        self,
        session: AsyncSession,
        repo_row: Repository,
        repo_path: Path,
    ) -> None:
        await self._update_status(
            session, repo_row, "extracting_git", 30, "Extracting Git commits and co-change history"
        )
        head_sha, active_branch, commits, co_changes = await asyncio.to_thread(
            extract_commit_history, repo_path
        )
        git_repo = await asyncio.to_thread(Repo, str(repo_path))
        blob_shas = await asyncio.to_thread(get_head_blob_shas, git_repo, head_sha)

        if active_branch and not repo_row.default_branch:
            repo_row.default_branch = active_branch

        existing_commits_result = await session.execute(
            select(CommitSnapshot.commit_sha).where(CommitSnapshot.repository_id == repo_row.id)
        )
        existing_shas = set(existing_commits_result.scalars().all())
        for c in commits:
            if c.commit_sha in existing_shas:
                continue
            session.add(
                CommitSnapshot(
                    repository_id=repo_row.id,
                    commit_sha=c.commit_sha,
                    branch_or_ref=active_branch,
                    author_name=c.author_name,
                    author_email=c.author_email,
                    message=c.message,
                    committed_at=c.committed_at,
                    parent_shas=c.parent_shas,
                    changed_files=c.changed_files,
                    is_indexed=False,
                )
            )
        await session.commit()

        await self._update_status(
            session, repo_row, "parsing", 55, "Scanning files and running Tree-sitter AST parser"
        )
        scanned_files, _ = await asyncio.to_thread(
            scan_repository_files,
            repo_path,
            self.settings.max_repo_size_mb,
            self.settings.max_file_size_bytes,
            self.settings.max_repo_files,
            False,
        )

        cached_result = await session.execute(
            select(FileBlobCache).where(FileBlobCache.repository_id == repo_row.id)
        )
        cache_map = {
            (row.blob_sha, row.file_path): row for row in cached_result.scalars().all()
        }

        parsed_files: list[ParsedFileResult] = []
        source = await asyncio.to_thread(SnapshotSource, repo_path, head_sha, self.settings.max_file_size_bytes)
        for sf in scanned_files:
            parser = self.parser_registry.get_for_path(sf.rel_path)
            blob_sha = blob_shas.get(sf.rel_path)
            if parser is None or not blob_sha:
                continue
            cached_entry = cache_map.get((blob_sha, sf.rel_path))
            if cached_entry is not None and cached_entry.parsed_payload.get("version") == PARSE_CACHE_VERSION:
                parsed = ParsedFileResult.from_dict(cached_entry.parsed_payload)
            else:
                content = await asyncio.to_thread(source.read_text, sf.rel_path)
                if content is None:
                    continue
                parsed = parser.parse_file(sf.rel_path, redact_secrets(content))
                payload = {**parsed.to_dict(), "version": PARSE_CACHE_VERSION}
                if cached_entry is not None:
                    cached_entry.parsed_payload = payload
                else:
                    session.add(
                        FileBlobCache(
                            repository_id=repo_row.id,
                            blob_sha=blob_sha,
                            file_path=sf.rel_path,
                            language=sf.language,
                            parsed_payload=payload,
                        )
                    )
            parsed_files.append(parsed)
        await session.commit()

        await self._update_status(
            session,
            repo_row,
            "building_graph",
            80,
            "Resolving symbols and constructing code knowledge graph",
        )
        scripts = tuple(sorted(sf.rel_path for sf in scanned_files if sf.rel_path in blob_shas
                               and Path(sf.rel_path).suffix.lower() in SCRIPT_EXTENSIONS))
        script_files, links = await asyncio.to_thread(
            index_scripts, repo_path, head_sha, scripts, self.settings.max_file_size_bytes,
        )
        built = self.graph_builder.build([*parsed_files, *script_files], co_changes, resolved_links=links)

        await session.execute(
            delete(CodeSymbol).where(
                CodeSymbol.repository_id == repo_row.id,
                CodeSymbol.commit_sha == head_sha,
            )
        )
        await session.execute(
            delete(CodeEdge).where(
                CodeEdge.repository_id == repo_row.id,
                CodeEdge.commit_sha == head_sha,
            )
        )

        for sym in built.symbols.values():
            session.add(
                CodeSymbol(
                    repository_id=repo_row.id,
                    commit_sha=head_sha,
                    symbol_id=sym.symbol_id,
                    name=sym.name,
                    qualified_name=sym.qualified_name,
                    symbol_type=sym.symbol_type,
                    language=sym.language,
                    file_path=sym.file_path,
                    start_line=sym.start_line,
                    end_line=sym.end_line,
                    signature=sym.signature,
                    docstring=sym.docstring,
                    parameters=[asdict(p) for p in sym.parameters],
                    return_type=sym.return_type,
                    decorators=sym.decorators,
                    route_metadata=sym.route_metadata,
                    cyclomatic_complexity=sym.cyclomatic_complexity,
                    is_test=sym.is_test,
                    is_async=sym.is_async,
                    code_hash=sym.code_hash,
                    blob_sha=blob_shas.get(sym.file_path),
                    metadata_json={
                        "base_classes": sym.base_classes,
                        "parent_symbol_id": sym.parent_symbol_id,
                    },
                )
            )

        for edge in built.edges:
            session.add(
                CodeEdge(
                    repository_id=repo_row.id,
                    commit_sha=head_sha,
                    source_symbol_id=edge.source_symbol_id,
                    target_symbol_id=edge.target_symbol_id,
                    edge_type=edge.edge_type,
                    resolution_status=edge.resolution_status,
                    weight=edge.weight,
                    metadata_json=edge.metadata_json,
                )
            )

        repo_row.file_count = len(scanned_files)
        repo_row.symbol_count = len(built.symbols)
        repo_row.edge_count = len(built.edges)
        repo_row.status = "ready"
        repo_row.progress = 100
        repo_row.status_message = "Ingestion and graph build complete"
        repo_row.error_message = None
        snapshot = await session.scalar(select(CommitSnapshot).where(
            CommitSnapshot.repository_id == repo_row.id,
            CommitSnapshot.commit_sha == head_sha,
        ))
        if snapshot is not None:
            snapshot.is_indexed = True
        await session.commit()
        await session.refresh(repo_row)

        progress_broker.publish(
            make_status_event(
                repository_id=repo_row.id,
                status="ready",
                progress=100,
                message=repo_row.status_message,
                file_count=repo_row.file_count,
                symbol_count=repo_row.symbol_count,
                edge_count=repo_row.edge_count,
                commit_sha=head_sha,
            )
        )

    async def _update_status(
        self,
        session: AsyncSession,
        repo_row: Repository,
        status: str,
        progress: int,
        message: str,
    ) -> None:
        repo_row.status = status
        repo_row.progress = progress
        repo_row.status_message = message
        await session.commit()
        progress_broker.publish(
            make_status_event(
                repository_id=repo_row.id,
                status=status,
                progress=progress,
                message=message,
                file_count=repo_row.file_count,
                symbol_count=repo_row.symbol_count,
                edge_count=repo_row.edge_count,
            )
        )

    async def _mark_failed(
        self,
        session: AsyncSession,
        repo_row: Repository,
        error_message: str,
    ) -> None:
        repository_id = inspect(repo_row).identity[0]
        await session.rollback()
        repo_row = await session.get(Repository, repository_id)
        if repo_row is None:
            return
        repo_row.status = "failed"
        repo_row.error_message = error_message
        repo_row.status_message = "Ingestion failed"
        await session.commit()
        progress_broker.publish(
            make_status_event(
                repository_id=repo_row.id,
                status="failed",
                progress=repo_row.progress,
                message="Ingestion failed",
                error_message=error_message,
            )
        )
