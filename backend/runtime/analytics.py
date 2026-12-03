from collections import Counter, defaultdict
from heapq import heappop, heappush
from itertools import groupby
from pathlib import Path, PurePosixPath

from backend.graph.drift import import_dependencies
from backend.parsers.base import ParsedSymbol
from backend.parsers.python_parser import is_test_file
from backend.runtime.artifacts import ArtifactError, DRIVE, RawCoverage
from backend.temporal.snapshots import Snapshot

CALLABLE_TYPES = {"FUNCTION", "METHOD"}
RUNTIME_STATUSES = ("RUNTIME_CONFIRMED", "STATIC_ONLY_UNCOVERED", "DYNAMIC_ONLY")


def _absolute(path: str) -> bool:
    return path.startswith("/") or bool(DRIVE.match(path))


def _strip_root(path: str, root: str) -> str | None:
    prefix = root.rstrip("/") + "/"
    compare_path, compare_prefix = (path.casefold(), prefix.casefold()) if DRIVE.match(root) else (path, prefix)
    return path[len(prefix):] if compare_path.startswith(compare_prefix) else None


def normalize_coverage(raw: RawCoverage, snapshot: Snapshot, repository_path: Path) -> dict:
    path_root = repository_path.resolve().as_posix()
    sources = sorted(set(raw.source_roots + [path_root]))
    files: dict[str, dict[int, bool]] = defaultdict(dict)
    unmapped = []
    out_of_bounds = 0
    known_files = set(snapshot.files)
    project_directories = {
        directory.as_posix() for path in known_files for directory in PurePosixPath(path).parents
        if directory.as_posix() != "."
    }
    source_prefixes = {}
    for root in sources:
        if root == path_root or root == ".":
            source_prefixes[root] = {""}
        elif not _absolute(root):
            source_prefixes[root] = {root}
        elif relative := _strip_root(root, path_root):
            source_prefixes[root] = {relative}
        else:
            parts = root.split("/")
            source_prefixes[root] = {
                suffix for index in range(len(parts))
                if (suffix := "/".join(parts[index:])) in project_directories
            } or {""}
    for path, lines in sorted(raw.files.items()):
        if path in known_files:
            candidates = {path}
        elif _absolute(path):
            candidates = {
                f"{prefix}/{suffix}".lstrip("/")
                for root, prefixes in source_prefixes.items()
                if _absolute(root) and (suffix := _strip_root(path, root))
                for prefix in prefixes
            } & known_files
        else:
            candidates = {
                f"{prefix}/{path}"
                for prefixes in source_prefixes.values() for prefix in prefixes if prefix
            } & known_files
        if len(candidates) > 1:
            raise ArtifactError(f"Coverage file '{path}' matches multiple repository paths")
        if not candidates:
            unmapped.append(path)
            continue
        resolved = candidates.pop()
        maximum = snapshot.files[resolved].symbols[0].end_line
        for line, hit in lines.items():
            if line > maximum:
                out_of_bounds += 1
            else:
                files[resolved][line] = files[resolved].get(line, False) or hit
    return {
        "files": {
            path: {
                "executed_lines": [line for line, hit in sorted(lines.items()) if hit],
                "missing_lines": [line for line, hit in sorted(lines.items()) if not hit],
            }
            for path, lines in sorted(files.items())
        },
        "unmapped_files": unmapped,
        "out_of_bounds_lines": out_of_bounds,
    }


def _execution_by_symbol(
    symbols: list[ParsedSymbol], executed: list[int], missing: list[int],
) -> tuple[dict[str, dict[str, list[int]]], list[int]]:
    # Executing a def statement is not evidence that Python entered its function body.
    intervals = iter(sorted(
        (
            max((item.definition_line or item.start_line) + 1, item.body_start_line or item.start_line),
            item.end_line,
            item.symbol_id,
        )
        for item in symbols
    ))
    next_symbol = next(intervals, None)
    active = []
    grouped = defaultdict(lambda: {"executed_lines": [], "missing_lines": []})
    dynamic = []
    observed = sorted([(line, True) for line in executed] + [(line, False) for line in missing])
    for line, hit in observed:
        while next_symbol is not None and next_symbol[0] <= line:
            start, end, symbol_id = next_symbol
            if start <= end:
                heappush(active, (-start, end, symbol_id))
            next_symbol = next(intervals, None)
        while active and active[0][1] < line:
            heappop(active)
        if active:
            grouped[active[0][2]]["executed_lines" if hit else "missing_lines"].append(line)
        elif hit:
            dynamic.append(line)
    return grouped, dynamic


def _ranges(lines: list[int]) -> list[dict]:
    result = []
    for _, members in groupby(enumerate(lines), key=lambda item: item[1] - item[0]):
        start = end = next(members)[1]
        for _, end in members:
            pass
        result.append({"start_line": start, "end_line": end})
    return result


def analytics(snapshot: Snapshot, coverage: dict | None) -> dict:
    files = coverage["files"] if coverage else {}
    referenced = {
        edge.target_symbol_id for edge in snapshot.graph.edges
        if edge.edge_type in {"CALLS", "TESTS"} and edge.resolution_status == "RESOLVED"
        and edge.source_symbol_id != edge.target_symbol_id
    }
    uncertain_names = {
        edge.target_symbol_id.partition(":")[-1].rsplit(".", 1)[-1]
        for edge in snapshot.graph.edges
        if edge.edge_type == "CALLS" and edge.resolution_status == "DYNAMIC_UNCERTAIN"
    }
    overlays = []
    dynamic_only = []
    coverage_gaps = []
    dead_code = []
    for path, parsed in sorted(snapshot.files.items()):
        # Use the same symbol identity as the static graph when a definition is shadowed.
        callables = {symbol.symbol_id: symbol for symbol in parsed.symbols if symbol.symbol_type in CALLABLE_TYPES}
        observed = files.get(path, {"executed_lines": [], "missing_lines": []})
        grouped, dynamic = _execution_by_symbol(
            list(callables.values()), observed["executed_lines"], observed["missing_lines"],
        )
        dynamic_only.extend({
            "file_path": path, "runtime_status": "DYNAMIC_ONLY", "symbol_id": None, **span,
        } for span in _ranges(dynamic))
        for symbol in sorted(callables.values(), key=lambda item: (item.start_line, item.symbol_id)):
            hits = grouped.get(symbol.symbol_id, {"executed_lines": [], "missing_lines": []})
            covered, missed = len(hits["executed_lines"]), len(hits["missing_lines"])
            measured = covered + missed
            record = {
                "symbol_id": symbol.symbol_id, "file_path": path, "start_line": symbol.start_line,
                "end_line": symbol.end_line, "cyclomatic_complexity": symbol.cyclomatic_complexity,
                "runtime_status": "RUNTIME_CONFIRMED" if covered else "STATIC_ONLY_UNCOVERED",
                "coverage_status": (
                    "UNMEASURED" if not measured else "UNCOVERED" if not covered else "PARTIAL" if missed else "COVERED"
                ),
                "executed_ranges": _ranges(hits["executed_lines"]),
                "missing_ranges": _ranges(hits["missing_lines"]),
                "executed_line_count": covered, "measured_line_count": measured,
                "line_coverage_percent": round(100 * covered / measured, 2) if measured else None,
            }
            overlays.append(record)
            if missed and not symbol.is_test:
                coverage_gaps.append({
                    "symbol_id": symbol.symbol_id, "file_path": path, "missing_line_count": missed,
                    "missing_ranges": record["missing_ranges"],
                })
            if (
                not covered and not symbol.is_test and not symbol.decorators and not symbol.route_metadata
                and not symbol.name.startswith("__") and symbol.symbol_id not in referenced
                and symbol.name not in uncertain_names
            ):
                dead_code.append({
                    "symbol_id": symbol.symbol_id, "file_path": path,
                    "reason": "No known inbound call, covering test or observed execution",
                })

    incoming, outgoing = Counter(), Counter()
    production_files = {file for file in snapshot.files if not is_test_file(file)}
    for edge in import_dependencies(snapshot):
        if (
            edge.edge_type == "IMPORTS" and not edge.external and edge.source_file != edge.target
            and edge.source_file in production_files and edge.target in production_files
        ):
            outgoing[edge.source_file] += 1
            incoming[edge.target] += 1
    complexities = sorted(overlays, key=lambda item: (-item["cyclomatic_complexity"], item["symbol_id"], item["file_path"]))
    counts = Counter(entry["runtime_status"] for entry in [*overlays, *dynamic_only])
    executed_total = sum(len(file["executed_lines"]) for file in files.values())
    missing_total = sum(len(file["missing_lines"]) for file in files.values())
    measured_total = executed_total + missing_total
    return {
        "runtime_counts": {status: counts[status] for status in RUNTIME_STATUSES},
        "symbols": overlays,
        "dynamic_only": dynamic_only,
        "health": {
            "cyclomatic_complexity": {
                "average": round(sum(item["cyclomatic_complexity"] for item in overlays) / len(overlays), 2) if overlays else None,
                "maximum": complexities[0]["cyclomatic_complexity"] if complexities else None,
                "hotspots": [
                    {key: item[key] for key in ("symbol_id", "file_path", "cyclomatic_complexity")}
                    for item in complexities[:20]
                ],
            },
            "coupling": [
                {"module": file, "fan_in": incoming[file], "fan_out": outgoing[file]}
                for file in sorted(production_files)
            ],
            "dead_code_candidates": dead_code,
            "test_coverage_gaps": sorted(coverage_gaps, key=lambda item: (-item["missing_line_count"], item["symbol_id"])),
            "coverage": {
                "measured_line_count": measured_total,
                "executed_line_count": executed_total,
                "line_coverage_percent": round(100 * executed_total / measured_total, 2) if measured_total else None,
                "unmapped_files": coverage["unmapped_files"] if coverage else [],
                "out_of_bounds_lines": coverage["out_of_bounds_lines"] if coverage else 0,
            },
        },
    }
