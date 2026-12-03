from backend.models.repository import CodeEdge, CodeSymbol
from backend.temporal.snapshots import Snapshot


def snapshot_rows(repository_id: str, snapshot: Snapshot) -> tuple[list[CodeSymbol], list[CodeEdge]]:
    """Adapt historical snapshots to the same readers used for indexed commits."""
    symbols = [
        CodeSymbol(
            repository_id=repository_id, commit_sha=snapshot.sha, symbol_id=symbol.symbol_id,
            name=symbol.name, qualified_name=symbol.qualified_name, symbol_type=symbol.symbol_type,
            language=symbol.language, file_path=symbol.file_path,
            start_line=symbol.start_line, end_line=symbol.end_line, signature=symbol.signature,
            docstring=symbol.docstring, route_metadata=symbol.route_metadata,
            cyclomatic_complexity=symbol.cyclomatic_complexity, is_test=symbol.is_test,
            is_async=symbol.is_async,
        )
        for symbol in snapshot.graph.symbols.values()
    ]
    edges = [
        CodeEdge(
            repository_id=repository_id, commit_sha=snapshot.sha,
            source_symbol_id=edge.source_symbol_id, target_symbol_id=edge.target_symbol_id,
            edge_type=edge.edge_type, resolution_status=edge.resolution_status,
            weight=edge.weight, metadata_json=edge.metadata_json,
        )
        for edge in snapshot.graph.edges
    ]
    return symbols, edges
