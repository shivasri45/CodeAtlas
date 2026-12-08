import asyncio
from dataclasses import dataclass
from difflib import get_close_matches
import hashlib
import json
from pathlib import Path
import re
import tempfile
import threading
import time
from zipfile import BadZipFile, ZipFile
import faiss
import numpy as np
from rank_bm25 import BM25Okapi
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import Settings, get_settings
from backend.core.workspace import snapshot_rows
from backend.ingestion.snapshot import SnapshotSource
from backend.models.repository import CodeEdge, CodeSymbol, CommitSnapshot, Repository
from backend.retrieval.chunker import SymbolChunk, build_symbol_chunks
from backend.retrieval.embedder import BaseEmbedder, SentenceTransformerEmbedder
from backend.temporal.snapshots import load_snapshots

CAMEL_SPLIT_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
TOKEN_SPLIT_RE = re.compile(r"[A-Za-z0-9_]+")
NAMED_SYMBOL_PATTERNS = (
    re.compile(r"\b(?P<kind>class|function|method)\s+`?(?P<name>\w+(?:\.\w+)*)\b", re.IGNORECASE),
    re.compile(r"\b(?P<name>\w+(?:\.\w+)*)`?\s+(?P<kind>class|function|method)\b", re.IGNORECASE),
)
INDEX_FORMAT_VERSION = 2


def tokenize_code(text: str) -> list[str]:
    tokens: list[str] = []
    for raw in TOKEN_SPLIT_RE.findall(text):
        lower_raw = raw.lower()
        tokens.append(lower_raw)
        for part in raw.split("_"):
            if not part:
                continue
            camel_parts = CAMEL_SPLIT_RE.sub(" ", part).split()
            if len(camel_parts) > 1:
                for cp in camel_parts:
                    cp_low = cp.lower()
                    if cp_low != lower_raw:
                        tokens.append(cp_low)
            part_low = part.lower()
            if part_low != lower_raw:
                tokens.append(part_low)
    return tokens


@dataclass(slots=True)
class HybridSearchHit:
    chunk: SymbolChunk
    rrf_score: float
    semantic_score: float | None
    semantic_rank: int | None
    bm25_score: float | None
    bm25_rank: int | None
    named_definition: bool = False


class RepositoryHybridIndex:
    def __init__(
        self,
        repository_id: str,
        commit_sha: str,
        chunks: list[SymbolChunk],
        faiss_index: faiss.Index | None,
        bm25: BM25Okapi | None,
        embedder: BaseEmbedder,
    ) -> None:
        self.repository_id = repository_id
        self.commit_sha = commit_sha
        self.chunks = chunks
        self.faiss_index = faiss_index
        self.bm25 = bm25
        self.embedder = embedder

    @classmethod
    def build(
        cls,
        repository_id: str,
        commit_sha: str,
        chunks: list[SymbolChunk],
        embedder: BaseEmbedder,
    ) -> "RepositoryHybridIndex":
        if not chunks:
            return cls(repository_id, commit_sha, [], None, None, embedder)

        texts = [c.document_text for c in chunks]
        vectors = embedder.encode_documents(texts)
        if vectors.ndim != 2 or vectors.shape[0] != len(chunks):
            raise ValueError("Invalid embedding matrix shape")
        faiss.normalize_L2(vectors)
        dim = vectors.shape[1]
        index = faiss.IndexFlatIP(dim)
        index.add(vectors)

        tokenized = [tokenize_code(t) or ["empty"] for t in texts]
        bm25 = BM25Okapi(tokenized)
        return cls(repository_id, commit_sha, chunks, index, bm25, embedder)

    def save(self, base_dir: Path) -> None:
        target_file = self._cache_path(base_dir, self.repository_id, self.commit_sha, self.embedder)
        target_dir = target_file.parent
        target_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target_dir, delete=False) as temp:
            temp_path = Path(temp.name)
        try:
            with ZipFile(temp_path, "w") as archive:
                archive.writestr("chunks.json", json.dumps([c.to_dict() for c in self.chunks]))
                if self.faiss_index is not None:
                    archive.writestr("faiss.index", faiss.serialize_index(self.faiss_index).tobytes())
            try:
                temp_path.replace(target_file)
            except PermissionError:
                # A reader can prevent replacement on Windows. Its complete index is reusable.
                if self.load(base_dir, self.repository_id, self.commit_sha, self.embedder) is None:
                    raise
        finally:
            temp_path.unlink(missing_ok=True)

    @staticmethod
    def _cache_path(base_dir: Path, repository_id: str, commit_sha: str, embedder: BaseEmbedder) -> Path:
        model_id = embedder.cache_identity
        model_key = hashlib.sha256(model_id.encode()).hexdigest()
        return base_dir / repository_id / commit_sha / f"index-v{INDEX_FORMAT_VERSION}-{model_key}.zip"

    @classmethod
    def load(
        cls,
        base_dir: Path,
        repository_id: str,
        commit_sha: str,
        embedder: BaseEmbedder,
    ) -> "RepositoryHybridIndex | None":
        target_file = cls._cache_path(base_dir, repository_id, commit_sha, embedder)
        try:
            with ZipFile(target_file) as archive:
                raw_chunks = json.loads(archive.read("chunks.json"))
                chunks = [SymbolChunk.from_dict(item) for item in raw_chunks]
                if not chunks:
                    return cls(repository_id, commit_sha, [], None, None, embedder)
                vectors = np.frombuffer(archive.read("faiss.index"), dtype=np.uint8)
                faiss_index = faiss.deserialize_index(vectors)
        except (BadZipFile, KeyError, OSError, RuntimeError, TypeError, ValueError):
            return None
        if faiss_index.ntotal != len(chunks):
            return None
        tokenized = [tokenize_code(c.document_text) or ["empty"] for c in chunks]
        bm25 = BM25Okapi(tokenized)
        return cls(repository_id, commit_sha, chunks, faiss_index, bm25, embedder)

    def search_for_chat(self, query: str, top_k: int) -> list[HybridSearchHit]:
        hits = self.search(query, top_k)
        names = dict.fromkeys(
            (match["kind"].upper(), match["name"].casefold())
            for pattern in NAMED_SYMBOL_PATTERNS
            for match in pattern.finditer(query)
        )
        for kind, name in names:
            definitions: dict[str, list[SymbolChunk]] = {}
            exact = []
            for chunk in self.chunks:
                if chunk.symbol_type != kind or chunk.is_test or not chunk.source_snippet:
                    continue
                if name in (chunk.name.casefold(), chunk.qualified_name.casefold()):
                    exact.append(chunk)
                definitions.setdefault(chunk.name.casefold(), []).append(chunk)
            if not exact and 6 <= len(name) <= 80 and "." not in name:
                close = get_close_matches(name, definitions, n=2, cutoff=0.86)
                if len(close) == 1:
                    exact = definitions[close[0]]
            if len(exact) == 1:
                definition = exact[0]
                existing = next((hit for hit in hits if hit.chunk.symbol_id == definition.symbol_id), None)
                if existing is None:
                    existing = HybridSearchHit(definition, 0.0, None, None, None, None)
                existing.named_definition = True
                return [existing, *[hit for hit in hits if hit is not existing]][:top_k]
        return hits

    def search(
        self,
        query: str,
        top_k: int = 10,
        symbol_types: list[str] | None = None,
        rrf_k: int = 60,
    ) -> list[HybridSearchHit]:
        if not self.chunks or self.faiss_index is None or self.bm25 is None:
            return []

        allowed_types = {t.upper() for t in symbol_types} if symbol_types else None
        candidate_indices = [
            idx for idx, c in enumerate(self.chunks)
            if allowed_types is None or c.symbol_type.upper() in allowed_types
        ]
        if not candidate_indices:
            return []
        candidate_set = set(candidate_indices)

        q_vec = self.embedder.encode_queries([query])
        faiss.normalize_L2(q_vec)
        search_k = len(self.chunks)
        sem_scores_arr, sem_idx_arr = self.faiss_index.search(q_vec, search_k)

        semantic_ranks: dict[int, tuple[int, float]] = {}
        rank_counter = 1
        for idx, score in zip(sem_idx_arr[0].tolist(), sem_scores_arr[0].tolist()):
            if idx < 0 or idx not in candidate_set:
                continue
            semantic_ranks[idx] = (rank_counter, float(score))
            rank_counter += 1

        q_tokens = tokenize_code(query)
        bm25_scores = self.bm25.get_scores(q_tokens) if q_tokens else np.zeros(len(self.chunks))
        positive_bm25 = [
            (idx, float(bm25_scores[idx]))
            for idx in candidate_indices
            if float(bm25_scores[idx]) > 0.0
        ]
        positive_bm25.sort(key=lambda item: (-item[1], item[0]))
        bm25_ranks: dict[int, tuple[int, float]] = {
            idx: (r_idx, score)
            for r_idx, (idx, score) in enumerate(positive_bm25, start=1)
        }

        hits: list[HybridSearchHit] = []
        for idx in candidate_indices:
            sem_entry = semantic_ranks.get(idx)
            bm_entry = bm25_ranks.get(idx)
            if sem_entry is None and bm_entry is None:
                continue
            rrf = 0.0
            if sem_entry is not None:
                rrf += 1.0 / (rrf_k + sem_entry[0])
            if bm_entry is not None:
                rrf += 1.0 / (rrf_k + bm_entry[0])
            hits.append(
                HybridSearchHit(
                    chunk=self.chunks[idx],
                    rrf_score=round(rrf, 6),
                    semantic_score=round(sem_entry[1], 6) if sem_entry else None,
                    semantic_rank=sem_entry[0] if sem_entry else None,
                    bm25_score=round(bm_entry[1], 6) if bm_entry else None,
                    bm25_rank=bm_entry[0] if bm_entry else None,
                )
            )

        hits.sort(
            key=lambda h: (
                -h.rrf_score,
                -(h.semantic_score or 0.0),
                h.chunk.symbol_id,
            )
        )
        return hits[:top_k]


class HybridSearchService:
    def __init__(
        self,
        settings: Settings | None = None,
        embedder: BaseEmbedder | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.embedder = embedder or SentenceTransformerEmbedder(self.settings.embedding_model)
        self._cache: dict[tuple[str, str], RepositoryHybridIndex] = {}
        self._lock = threading.Lock()

    def invalidate(self, repository_id: str, commit_sha: str | None = None) -> None:
        with self._lock:
            keys = [
                k for k in self._cache
                if k[0] == repository_id and (commit_sha is None or k[1] == commit_sha)
            ]
            for k in keys:
                self._cache.pop(k, None)

    async def resolve_commit_sha(
        self,
        session: AsyncSession,
        repository_id: str,
        commit_sha: str | None = None,
    ) -> str | None:
        indexed = select(CommitSnapshot.commit_sha).where(
            CommitSnapshot.repository_id == repository_id,
            CommitSnapshot.is_indexed.is_(True),
        )
        legacy = select(CodeSymbol.commit_sha).where(CodeSymbol.repository_id == repository_id)
        if commit_sha:
            indexed = indexed.where(CommitSnapshot.commit_sha == commit_sha)
            legacy = legacy.where(CodeSymbol.commit_sha == commit_sha)
        resolved = (
            await session.execute(
                indexed
                .order_by(desc(CommitSnapshot.committed_at), desc(CommitSnapshot.created_at))
                .limit(1)
            )
        ).scalar_one_or_none()
        if resolved:
            return resolved

        resolved = (await session.execute(legacy.order_by(CodeSymbol.commit_sha).limit(1))).scalar_one_or_none()
        if resolved or not commit_sha:
            return resolved
        repository = await session.get(Repository, repository_id)
        if repository is None:
            return None
        try:
            (snapshot,), _ = await load_snapshots(session, repository, [commit_sha])
        except (LookupError, ValueError):
            return None
        return snapshot.sha

    async def build_and_store_index(
        self,
        session: AsyncSession,
        repository_id: str,
        commit_sha: str,
    ) -> RepositoryHybridIndex:
        repo = await session.get(Repository, repository_id)
        if repo is None:
            raise ValueError(f"Repository '{repository_id}' not found")

        symbols = (
            await session.execute(
                select(CodeSymbol).where(
                    CodeSymbol.repository_id == repository_id,
                    CodeSymbol.commit_sha == commit_sha,
                )
            )
        ).scalars().all()
        edges = (
            await session.execute(
                select(CodeEdge).where(
                    CodeEdge.repository_id == repository_id,
                    CodeEdge.commit_sha == commit_sha,
                )
            )
        ).scalars().all()
        if not symbols:
            (snapshot,), _ = await load_snapshots(session, repo, [commit_sha])
            symbols, edges = snapshot_rows(repository_id, snapshot)

        local_path = Path(repo.local_path) if repo.local_path else None
        def build_index() -> RepositoryHybridIndex:
            source = SnapshotSource(local_path, commit_sha, self.settings.max_file_size_bytes)
            chunks = build_symbol_chunks(list(symbols), list(edges), source=source)
            index = RepositoryHybridIndex.build(repository_id, commit_sha, chunks, self.embedder)
            index.save(self.settings.indexes_storage_dir)
            return index

        index = await asyncio.to_thread(build_index)
        with self._lock:
            self._cache[(repository_id, commit_sha)] = index
        return index

    async def get_or_build_index(
        self,
        session: AsyncSession,
        repository_id: str,
        commit_sha: str,
    ) -> RepositoryHybridIndex:
        key = (repository_id, commit_sha)
        with self._lock:
            cached = self._cache.get(key)
        if cached is not None:
            return cached

        loaded = await asyncio.to_thread(
            RepositoryHybridIndex.load,
            self.settings.indexes_storage_dir,
            repository_id,
            commit_sha,
            self.embedder,
        )
        if loaded is not None:
            with self._lock:
                self._cache[key] = loaded
            return loaded

        return await self.build_and_store_index(session, repository_id, commit_sha)

    async def search_repository(
        self,
        session: AsyncSession,
        repository_id: str,
        query: str,
        commit_sha: str | None = None,
        top_k: int = 10,
        symbol_types: list[str] | None = None,
    ) -> tuple[str, list[HybridSearchHit], float]:
        t0 = time.perf_counter()
        resolved_sha = await self.resolve_commit_sha(session, repository_id, commit_sha)
        if not resolved_sha:
            raise LookupError(f"No indexed commit '{commit_sha or 'latest'}' found for repository '{repository_id}'")
        index = await self.get_or_build_index(session, repository_id, resolved_sha)
        hits = await asyncio.to_thread(index.search, query, top_k, symbol_types)
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return resolved_sha, hits, latency_ms
