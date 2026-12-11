from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from backend.ingestion.security import SecurityValidationError, assert_safe_path, is_secret_file, redact_secrets
from backend.ingestion.snapshot import SnapshotSource
from backend.models.repository import CodeEdge, CodeSymbol

CHUNKABLE_SYMBOL_TYPES = frozenset({"CLASS", "FUNCTION", "METHOD"})
SCRIPT_LANGUAGES = frozenset({"javascript", "typescript"})


@dataclass(slots=True)
class SymbolChunk:
    symbol_id: str
    name: str
    qualified_name: str
    symbol_type: str
    file_path: str
    start_line: int
    end_line: int
    signature: str | None
    docstring: str | None
    source_snippet: str
    callers: list[str] = field(default_factory=list)
    callees: list[str] = field(default_factory=list)
    route_metadata: dict | None = None
    is_test: bool = False
    cyclomatic_complexity: int = 1
    document_text: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "SymbolChunk":
        return cls(**data)


def _read_symbol_snippet(
    repo_root: Path | None,
    file_path: str,
    start_line: int,
    end_line: int,
    file_lines_cache: dict[str, list[str]],
    fallback_signature: str | None,
    fallback_docstring: str | None,
    source: SnapshotSource | None,
) -> str:
    if (source is not None or repo_root is not None) and not is_secret_file(file_path):
        if file_path not in file_lines_cache:
            try:
                raw = None
                if source is not None:
                    raw = source.read_text(file_path)
                elif repo_root is not None:
                    safe_file = assert_safe_path(repo_root, repo_root / file_path)
                    if safe_file.is_file():
                        raw = safe_file.read_text(encoding="utf-8", errors="replace")
                file_lines_cache[file_path] = redact_secrets(raw).split("\n") if raw else []
            except (OSError, SecurityValidationError):
                file_lines_cache[file_path] = []

        lines = file_lines_cache.get(file_path, [])
        if lines:
            start_idx = max(start_line - 1, 0)
            line_count = len(lines) - (lines[-1] == "")
            if start_idx < end_line <= line_count:
                return "\n".join(lines[start_idx:end_line])

    parts = []
    if fallback_signature:
        parts.append(fallback_signature)
    if fallback_docstring:
        parts.append(f'    """{fallback_docstring}"""')
    return "\n".join(parts)


def build_symbol_chunks(
    symbols: list[CodeSymbol],
    edges: list[CodeEdge],
    repo_local_path: Path | None = None,
    *,
    source: SnapshotSource | None = None,
) -> list[SymbolChunk]:
    callers_by_target: dict[str, list[str]] = defaultdict(list)
    callees_by_source: dict[str, list[str]] = defaultdict(list)

    for edge in edges:
        if edge.edge_type in {"CALLS", "RENDERS"}:
            callees_by_source[edge.source_symbol_id].append(edge.target_symbol_id)
            callers_by_target[edge.target_symbol_id].append(edge.source_symbol_id)

    file_lines_cache: dict[str, list[str]] = {}
    resolved_root = repo_local_path.resolve() if repo_local_path and repo_local_path.exists() else None

    chunks: list[SymbolChunk] = []
    for sym in sorted(symbols, key=lambda s: (s.file_path, s.start_line, s.symbol_id)):
        if sym.symbol_type not in CHUNKABLE_SYMBOL_TYPES and not (
            sym.symbol_type == "MODULE" and sym.language in SCRIPT_LANGUAGES
        ):
            continue
        callers = sorted(set(callers_by_target.get(sym.symbol_id, [])))[:15]
        callees = sorted(set(callees_by_source.get(sym.symbol_id, [])))[:15]
        signature = redact_secrets(sym.signature) if sym.signature else None
        docstring = redact_secrets(sym.docstring) if sym.docstring else None
        snippet = _read_symbol_snippet(
            repo_root=resolved_root,
            file_path=sym.file_path,
            start_line=sym.start_line,
            end_line=sym.end_line,
            file_lines_cache=file_lines_cache,
            fallback_signature=signature if source is None else None,
            fallback_docstring=docstring if source is None else None,
            source=source,
        )

        lines = [
            f"Symbol: {sym.qualified_name} ({sym.symbol_type})",
            f"File: {sym.file_path}:{sym.start_line}-{sym.end_line}",
        ]
        if signature:
            lines.append(f"Signature: {signature}")
        if sym.route_metadata:
            methods = ",".join(sym.route_metadata.get("methods", []))
            route_path = sym.route_metadata.get("path", "")
            lines.append(f"Endpoint: {methods} {route_path}")
        if docstring:
            lines.append(f"Docstring: {docstring}")
        if callers:
            lines.append(f"Callers: {', '.join(callers)}")
        if callees:
            lines.append(f"Callees: {', '.join(callees)}")
        if snippet:
            lines.append("Source:")
            lines.append(snippet)

        chunks.append(
            SymbolChunk(
                symbol_id=sym.symbol_id,
                name=sym.name,
                qualified_name=sym.qualified_name,
                symbol_type=sym.symbol_type,
                file_path=sym.file_path,
                start_line=sym.start_line,
                end_line=sym.end_line,
                signature=signature,
                docstring=docstring,
                source_snippet=snippet,
                callers=callers,
                callees=callees,
                route_metadata=sym.route_metadata,
                is_test=sym.is_test,
                cyclomatic_complexity=sym.cyclomatic_complexity,
                document_text=redact_secrets("\n".join(lines)),
            )
        )
    return chunks
