from collections import Counter, deque
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
import re
import networkx as nx
import tiktoken

from backend.ingestion.security import SecurityValidationError, assert_safe_path, is_secret_file, redact_secrets
from backend.ingestion.snapshot import SnapshotSource
from backend.retrieval.chunker import SymbolChunk
from backend.retrieval.hybrid_index import HybridSearchHit, tokenize_code

UNTRUSTED_OPEN_TAG = "<untrusted_repo_content>"
UNTRUSTED_CLOSE_TAG = "</untrusted_repo_content>"
TAG_ESCAPE_RE = re.compile(r"</?untrusted_repo_content>", re.IGNORECASE)
DEPENDENCY_EDGE_TYPES = frozenset({"CALLS", "IMPORTS", "DEPENDS_ON", "INHERITS", "RENDERS"})
README_CANDIDATES = ("README.md", "README.rst", "README.txt", "readme.md")


@lru_cache(maxsize=1)
def _context_encoding():
    try:
        return tiktoken.get_encoding("cl100k_base")
    except (OSError, ValueError):
        return None


def count_tokens(text: str) -> int:
    encoding = _context_encoding()
    if encoding is None:
        # cl100k starts with individual bytes, so this upper bound keeps offline budgets safe.
        return len(text.encode("utf-8"))
    return len(encoding.encode(text, disallowed_special=()))


def sanitize_untrusted_content(text: str) -> str:
    cleaned = redact_secrets(text)
    return TAG_ESCAPE_RE.sub("[ESCAPED_TAG]", cleaned)


@dataclass(slots=True)
class ContextNodeItem:
    symbol_id: str
    file_path: str
    start_line: int
    end_line: int
    relation: str
    hop_distance: int
    score: float
    block_text: str
    tokens: int


@dataclass(slots=True)
class BuiltRagContext:
    wrapped_context: str
    selected_nodes: list[ContextNodeItem] = field(default_factory=list)
    total_tokens: int = 0
    readme_included: bool = False
    readme_span: tuple[str, int, int] | None = None


@lru_cache(maxsize=64)
def _snapshot_readme(repo_path: Path | None, commit_sha: str, max_file_bytes: int, budget: int):
    source = SnapshotSource(repo_path, commit_sha, max_file_bytes)
    return GraphRagContextBuilder()._load_readme_snippet(None, budget, source)


class GraphRagContextBuilder:
    def _dependencies(
        self, graph: nx.MultiDiGraph, symbol_id: str, module_id: str | None,
    ) -> Iterator[tuple[str, str]]:
        sources = [symbol_id]
        if module_id and module_id != symbol_id:
            sources.append(module_id)
        for source_id in sources:
            for target_id in sorted(graph.successors(source_id)):
                edge_types = {
                    edge.get("edge_type") for edge in graph[source_id][target_id].values()
                }
                allowed = DEPENDENCY_EDGE_TYPES if source_id == symbol_id else {"IMPORTS"}
                for edge_type in sorted(edge_types & allowed):
                    if graph.nodes[target_id].get("symbol_type") == "MODULE":
                        for definition_id in sorted(graph.successors(target_id)):
                            if any(
                                edge.get("edge_type") == "DEFINES"
                                for edge in graph[target_id][definition_id].values()
                            ):
                                yield definition_id, edge_type
                    else:
                        yield target_id, edge_type

    def _load_readme_snippet(
        self, repo_local_path: Path | None, max_tokens: int, source: SnapshotSource | None,
    ) -> tuple[str, tuple[str, int, int]] | None:
        resolved_root = repo_local_path.resolve() if repo_local_path else None
        for candidate_name in README_CANDIDATES:
            raw = None
            if source is not None:
                raw = source.read_text(candidate_name)
            elif resolved_root is not None and not is_secret_file(candidate_name):
                try:
                    safe_path = assert_safe_path(resolved_root, resolved_root / candidate_name)
                    if safe_path.is_file():
                        raw = safe_path.read_text(encoding="utf-8", errors="replace")
                except (OSError, SecurityValidationError):
                    continue
            if not raw:
                continue

            sanitized = sanitize_untrusted_content(raw)
            if not sanitized.strip():
                continue
            body = ""
            block = ""
            end_line = 0
            for idx, line in enumerate(sanitized.removesuffix("\n").split("\n"), start=1):
                body += f"\n{idx}: {line}"
                candidate_text = f"### [{candidate_name}:1-{idx}]{body}"
                if count_tokens(candidate_text) > max_tokens:
                    break
                block = candidate_text
                end_line = idx
            if end_line:
                return block, (candidate_name, 1, end_line)
        return None

    def _format_chunk_block(self, chunk: SymbolChunk, relation: str, hop_distance: int) -> str:
        snippet_lines = sanitize_untrusted_content(chunk.source_snippet).split("\n") if chunk.source_snippet else []
        numbered = [
            f"{chunk.start_line + offset}: {line}"
            for offset, line in enumerate(snippet_lines)
        ]
        lines = [
            f"### [{chunk.file_path}:{chunk.start_line}-{chunk.end_line}] {chunk.qualified_name} ({chunk.symbol_type}, relation={relation}, hop={hop_distance})"
        ]
        if chunk.signature:
            lines.append(f"Signature: {chunk.signature}")
        if chunk.route_metadata:
            methods = ",".join(chunk.route_metadata.get("methods", []))
            lines.append(f"Route: {methods} {chunk.route_metadata.get('path', '')}")
            if chunk.route_metadata.get("framework") == "nextjs":
                router = chunk.route_metadata["router"]
                lines.append(f"Next.js {router} router, {chunk.route_metadata['kind']}, inferred from the source path.")
        if chunk.callers:
            lines.append(f"Callers: {', '.join(chunk.callers[:10])}")
        if chunk.callees:
            lines.append(f"Callees: {', '.join(chunk.callees[:10])}")
        if numbered:
            lines.append("\n".join(numbered))
        return sanitize_untrusted_content("\n".join(lines))

    def build_context(
        self,
        seed_hits: list[HybridSearchHit],
        graph: nx.MultiDiGraph,
        chunks_by_symbol: dict[str, SymbolChunk],
        repo_local_path: Path | None = None,
        max_hops: int = 2,
        max_context_tokens: int = 3500,
        *,
        source: SnapshotSource | None = None,
        snapshot_ref: tuple[Path | None, str, int] | None = None,
        query: str = "",
    ) -> BuiltRagContext:
        wrapper_overhead = count_tokens(f"{UNTRUSTED_OPEN_TAG}\n\n{UNTRUSTED_CLOSE_TAG}")
        budget_remaining = max(max_context_tokens - wrapper_overhead, 0)

        readme_budget = min(500, budget_remaining // 4)
        readme = (_snapshot_readme(*snapshot_ref, readme_budget) if snapshot_ref is not None
                  else self._load_readme_snippet(repo_local_path, readme_budget, source))

        candidates: dict[str, tuple[float, int, str]] = {}
        queue: deque[tuple[str, int, float]] = deque()
        modules_by_file = {
            node["file_path"]: symbol_id
            for symbol_id, node in graph.nodes(data=True)
            if node.get("symbol_type") == "MODULE" and "file_path" in node
        }

        for hit in seed_hits:
            sid = hit.chunk.symbol_id
            base_score = max(hit.rrf_score, 0.001)
            existing = candidates.get(sid)
            if existing is None or base_score > existing[0]:
                candidates[sid] = (base_score, 0, "SEED")
            queue.append((sid, 0, base_score))

        best_hop: dict[str, int] = {sid: 0 for sid, _, _ in queue}
        while queue:
            curr_id, hop, seed_score = queue.popleft()
            if hop >= max_hops or not graph.has_node(curr_id):
                continue
            next_hop = hop + 1

            # Incoming CALLS (callers) and TESTS (covering tests)
            for pred in sorted(graph.predecessors(curr_id)):
                edge_dict = graph.get_edge_data(pred, curr_id) or {}
                for data in edge_dict.values():
                    etype = data.get("edge_type", "")
                    if etype in {"CALLS", "RENDERS"}:
                        relation = "CALLER"
                        boost = 1.0
                    elif etype == "TESTS":
                        relation = "TEST"
                        boost = 1.15
                    else:
                        continue
                    self._consider_neighbor(
                        pred, next_hop, seed_score * boost, relation,
                        chunks_by_symbol, candidates, best_hop, queue,
                    )

            module_id = modules_by_file.get(graph.nodes[curr_id].get("file_path"))
            for dependency_id, edge_type in self._dependencies(graph, curr_id, module_id):
                self._consider_neighbor(
                    dependency_id, next_hop, seed_score, f"DEPENDENCY:{edge_type}",
                    chunks_by_symbol, candidates, best_hop, queue,
                )

        named_definitions = {hit.chunk.symbol_id for hit in seed_hits if hit.named_definition}
        ranked_candidates = sorted(
            candidates.items(),
            key=lambda item: (item[0] not in named_definitions, -item[1][0], item[1][1], item[0]),
        )

        selected: list[ContextNodeItem] = []
        blocks: list[str] = []
        readme_span = None
        tokens_used = wrapper_overhead + (count_tokens(readme[0]) + 2 if readme else 0)

        for sid, (score, hop, relation) in ranked_candidates:
            chunk = chunks_by_symbol.get(sid)
            if chunk is None:
                continue
            if (source is not None or snapshot_ref is not None) and not chunk.source_snippet:
                continue
            block = self._format_chunk_block(chunk, relation=relation, hop_distance=hop)
            block_tokens = count_tokens(block) + 2
            remaining = max_context_tokens - tokens_used
            limit = remaining
            if query and chunk.symbol_type in {"CLASS", "MODULE"}:
                limit = min(remaining, max(256, max_context_tokens // 3))
            if block_tokens > limit and (sid in named_definitions or (query and hop == 0 and limit >= 150)):
                # Keep a contiguous, citable excerpt around the most distinctive query terms.
                lines = chunk.source_snippet.splitlines()
                terms = {word for word in tokenize_code(query) if len(word) > 2}
                matches = [terms.intersection(tokenize_code(line)) for line in lines]
                frequency = Counter(word for match in matches for word in match)
                anchor = max(range(len(lines)), key=lambda i: sum(1 / frequency[w] for w in matches[i]), default=0)
                size = len(lines)
                first_line = chunk.start_line
                chunk = replace(chunk, signature=None, callers=[], callees=[], route_metadata=None)
                block = self._format_chunk_block(chunk, relation=relation, hop_distance=hop)
                block_tokens = count_tokens(block) + 2
                while size > 1 and block_tokens > limit:
                    size = (size + 1) // 2
                    begin = min(max(0, anchor - size // 2), len(lines) - size)
                    chunk = replace(
                        chunk, source_snippet="\n".join(lines[begin:begin + size]),
                        start_line=first_line + begin, end_line=first_line + begin + size - 1,
                    )
                    block = self._format_chunk_block(chunk, relation=relation, hop_distance=hop)
                    block_tokens = count_tokens(block) + 2
            if tokens_used + block_tokens <= max_context_tokens:
                blocks.append(block)
                tokens_used += block_tokens
                selected.append(
                    ContextNodeItem(
                        symbol_id=sid,
                        file_path=chunk.file_path,
                        start_line=chunk.start_line,
                        end_line=chunk.end_line,
                        relation=relation,
                        hop_distance=hop,
                        score=round(score, 6),
                        block_text=block,
                        tokens=block_tokens,
                    )
                )

        if readme:
            blocks.append(readme[0])
            readme_span = readme[1]

        while blocks:
            body = "\n\n".join(blocks)
            wrapped = f"{UNTRUSTED_OPEN_TAG}\n{body}\n{UNTRUSTED_CLOSE_TAG}"
            if count_tokens(wrapped) <= max_context_tokens:
                break
            blocks.pop()
            if readme_span is not None:
                readme_span = None
            elif selected:
                selected.pop()

        body = "\n\n".join(blocks)
        wrapped = f"{UNTRUSTED_OPEN_TAG}\n{body}\n{UNTRUSTED_CLOSE_TAG}"
        final_tokens = count_tokens(wrapped)
        return BuiltRagContext(
            wrapped_context=wrapped,
            selected_nodes=selected,
            total_tokens=final_tokens,
            readme_included=readme_span is not None,
            readme_span=readme_span,
        )

    def _consider_neighbor(
        self,
        neighbor_id: str,
        next_hop: int,
        base_score: float,
        relation: str,
        chunks_by_symbol: dict[str, SymbolChunk],
        candidates: dict[str, tuple[float, int, str]],
        best_hop: dict[str, int],
        queue: deque[tuple[str, int, float]],
    ) -> None:
        if neighbor_id not in chunks_by_symbol:
            return
        decayed_score = base_score / (1.0 + next_hop)
        existing = candidates.get(neighbor_id)
        if existing is None or decayed_score > existing[0]:
            candidates[neighbor_id] = (decayed_score, next_hop, relation)
        prev_hop = best_hop.get(neighbor_id)
        if prev_hop is None or next_hop < prev_hop:
            best_hop[neighbor_id] = next_hop
            queue.append((neighbor_id, next_hop, base_score))
