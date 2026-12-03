from dataclasses import asdict, dataclass
from fnmatch import fnmatchcase
from functools import lru_cache
from itertools import islice
from pathlib import PurePosixPath

import networkx as nx

from backend.graph.builder import _resolve_relative_module
from backend.schemas.phase3 import LayerRule
from backend.temporal.snapshots import Snapshot

CYCLE_LIMIT = 200


@dataclass(frozen=True, order=True, slots=True)
class Dependency:
    source_file: str
    target: str
    edge_type: str
    external: bool = False


def import_dependencies(snapshot: Snapshot) -> set[Dependency]:
    module_paths = {}
    for path, file in sorted(snapshot.files.items()):
        if file.module_name not in module_paths or path.lower().endswith(".py"):
            module_paths[file.module_name] = path
    result = set()
    for path, parsed in snapshot.files.items():
        is_init = PurePosixPath(path).name in {"__init__.py", "__init__.pyi"}
        for entry in parsed.architecture_imports if parsed.architecture_imports is not None else parsed.imports:
            base = _resolve_relative_module(parsed.module_name, entry, is_init)
            name = ".".join(part for part in (base, entry.name) if part)
            target = module_paths.get(name) or module_paths.get(base)
            if target:
                result.add(Dependency(path, target, "IMPORTS"))
            elif not entry.is_relative and name:
                result.add(Dependency(path, name, "IMPORTS", external=True))
    return result


def dependencies(snapshot: Snapshot) -> set[Dependency]:
    result = import_dependencies(snapshot)
    symbols = snapshot.graph.symbols
    for edge in snapshot.graph.edges:
        if edge.edge_type not in {"CALLS", "INHERITS", "DEPENDS_ON"} or edge.resolution_status != "RESOLVED":
            continue
        source, target = symbols.get(edge.source_symbol_id), symbols.get(edge.target_symbol_id)
        if source and target and source.file_path != target.file_path:
            result.add(Dependency(source.file_path, target.file_path, edge.edge_type))
    return result


def dependency_delta(base: set[Dependency], target: set[Dependency]) -> dict[str, list[dict]]:
    return {
        "added": [asdict(edge) for edge in sorted(target - base)],
        "removed": [asdict(edge) for edge in sorted(base - target)],
    }


@lru_cache(maxsize=16384)
def _path_matches(pattern: tuple[str, ...], path: tuple[str, ...]) -> bool:
    positions = {0}
    for segment in pattern:
        if not positions:
            return False
        if segment == "**":
            positions = set(range(min(positions), len(path) + 1))
        else:
            positions = {
                index + 1 for index in positions
                if index < len(path) and fnmatchcase(path[index], segment)
            }
    return len(path) in positions


def _matches(pattern: str, path: str) -> bool:
    parts = tuple(pattern.split("/"))
    actual = tuple(path.split("/"))
    return _path_matches(parts, actual) or (
        parts[-1] != "**" and _path_matches(parts, (*actual[:-1], PurePosixPath(actual[-1]).stem))
    )


@dataclass(frozen=True, order=True, slots=True)
class Violation:
    kind: str
    paths: tuple[str, ...]
    source_glob: str = ""
    forbid_import_glob: str = ""

    def as_response(self) -> dict:
        if self.kind == "CYCLE":
            return {"kind": self.kind, "cycle": [*self.paths, self.paths[0]]}
        return {
            "kind": self.kind, "source_file": self.paths[0], "target_file": self.paths[1],
            "rule": {"source_glob": self.source_glob, "forbid_import_glob": self.forbid_import_glob},
        }


def _violations(edges: set[Dependency], rules: list[LayerRule]) -> tuple[set[Violation], bool]:
    imports = sorted(edge for edge in edges if edge.edge_type == "IMPORTS" and not edge.external)
    paths = sorted({path for edge in imports for path in (edge.source_file, edge.target)})
    node_ids = {path: node_id for node_id, path in enumerate(paths)}
    graph = nx.DiGraph()
    graph.add_edges_from((node_ids[edge.source_file], node_ids[edge.target]) for edge in imports)
    violations = {
        Violation("FORBIDDEN_IMPORT", (edge.source_file, edge.target), rule.source_glob, rule.forbid_import_glob)
        for rule in rules for edge in imports
        if _matches(rule.source_glob, edge.source_file) and _matches(rule.forbid_import_glob, edge.target)
    }
    cycles = list(islice(nx.simple_cycles(graph), CYCLE_LIMIT + 1))
    for cycle in cycles[:CYCLE_LIMIT]:
        start = cycle.index(min(cycle))
        violations.add(Violation("CYCLE", tuple(paths[node_id] for node_id in cycle[start:] + cycle[:start])))
    return violations, len(cycles) > CYCLE_LIMIT


def compare_architecture(base: Snapshot, target: Snapshot, rules: list[LayerRule]) -> dict:
    base_edges = dependencies(base)
    before, base_truncated = _violations(base_edges, rules)
    if base.sha == target.sha:
        target_edges, after, target_truncated = base_edges, before, base_truncated
    else:
        target_edges = dependencies(target)
        after, target_truncated = _violations(target_edges, rules)

    def serialize(items: set[Violation], include_cycles: bool = True) -> list[dict]:
        return [item.as_response() for item in sorted(items) if include_cycles or item.kind != "CYCLE"]

    complete = not (base_truncated or target_truncated)
    return {
        "base": {"violations": serialize(before), "count": len(before), "cycles_truncated": base_truncated},
        "target": {"violations": serialize(after), "count": len(after), "cycles_truncated": target_truncated},
        "introduced": serialize(after - before, not base_truncated),
        "resolved": serialize(before - after, not target_truncated),
        "persisting": serialize(before & after),
        "net_change": len(after) - len(before) if complete else None,
        "comparison_complete": complete,
        "dependency_deltas": dependency_delta(base_edges, target_edges),
    }
