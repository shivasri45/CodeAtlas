from collections import Counter, defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

from git import Repo

from backend.graph.drift import dependencies, dependency_delta
from backend.ingestion.security import redact_secrets
from backend.parsers.base import ParsedSymbol
from backend.temporal.snapshots import Snapshot

CHANGE_TYPES = ("ADDED", "MODIFIED", "RENAMED", "DELETED", "FORMATTING_ONLY")
DEFINITION_TYPES = {"CLASS", "FUNCTION", "METHOD"}
COMMIT_LIMIT = 50
RENAME_SIMILARITY = 0.84
RENAME_MARGIN = 0.05
SymbolKey = tuple[str, str]


def _location(symbol: ParsedSymbol | None) -> dict | None:
    if symbol is None:
        return None
    return {
        "symbol_id": symbol.symbol_id, "name": symbol.name, "symbol_type": symbol.symbol_type,
        "file_path": symbol.file_path, "start_line": symbol.start_line, "end_line": symbol.end_line,
        "signature": symbol.signature,
    }


@dataclass(slots=True)
class Change:
    category: str
    before: ParsedSymbol | None = None
    after: ParsedSymbol | None = None
    similarity: float | None = None
    body_changed: bool | None = None

    def as_response(self) -> dict:
        return {
            "category": self.category, "before": _location(self.before), "after": _location(self.after),
            "similarity": self.similarity, "body_changed": self.body_changed,
        }


def _renames(removed: dict[SymbolKey, ParsedSymbol], added: dict[SymbolKey, ParsedSymbol]) -> list[Change]:
    exact = defaultdict(list)
    signatures = defaultdict(list)
    for target_key, target in added.items():
        if target.symbol_type in DEFINITION_TYPES and target.rename_signature:
            exact[(target.symbol_type, target.rename_body_hash)].append((target_key, target))
            signatures[(target.symbol_type, target.parent_symbol_id, target.rename_signature)].append((target_key, target))

    candidates = defaultdict(list)
    reverse = defaultdict(list)
    for source_key, source in removed.items():
        if source.symbol_type not in DEFINITION_TYPES or not source.rename_signature:
            continue
        matching = exact[(source.symbol_type, source.rename_body_hash)]
        if len(matching) > 24:
            continue  # Many identical bodies cannot identify a unique rename.
        scores = {}
        for target_key, target in matching:
            same_signature = source.rename_signature == target.rename_signature
            if same_signature and (min(source.body_nodes, target.body_nodes) >= 5 or source.name == target.name):
                scores[target_key] = 1.0
            elif source.parent_symbol_id == target.parent_symbol_id and min(source.body_nodes, target.body_nodes) >= 8:
                scores[target_key] = 0.92

        same_scope = signatures[(source.symbol_type, source.parent_symbol_id, source.rename_signature)]
        if source.body_nodes >= 8 and len(same_scope) <= 24:
            for target_key, target in same_scope:
                if target_key in scores or target.body_nodes < 8:
                    continue
                # A complete token prefix alone cannot establish similarity between long, unrelated bodies.
                if max(len(source.rename_tokens), len(target.rename_tokens)) >= 192:
                    continue
                score = SequenceMatcher(None, source.rename_tokens, target.rename_tokens, autojunk=False).ratio()
                if score >= RENAME_SIMILARITY:
                    scores[target_key] = score
        for target_key, score in scores.items():
            candidates[source_key].append((score, target_key))
            reverse[target_key].append((score, source_key))

    def unique_best(options: list[tuple[float, SymbolKey]]) -> tuple[float, SymbolKey] | None:
        ranked = sorted(options, reverse=True)
        if len(ranked) == 1 or ranked[0][0] - ranked[1][0] >= RENAME_MARGIN:
            return ranked[0]
        return None

    result = []
    for source_id, options in sorted(candidates.items()):
        best = unique_best(options)
        if best is None:
            continue
        score, target_id = best
        if unique_best(reverse[target_id]) != (score, source_id):
            continue
        before, after = removed.pop(source_id), added.pop(target_id)
        result.append(Change("RENAMED", before, after, round(score, 4), before.rename_body_hash != after.rename_body_hash))
    return result


def compare_snapshots(base: Snapshot, target: Snapshot) -> dict:
    if base.sha == target.sha:
        return {
            "change_counts": dict.fromkeys(CHANGE_TYPES, 0), "changes": [],
            "dependency_deltas": {"added": [], "removed": []}, "hotspot_modules": [],
        }

    def index_symbols(snapshot: Snapshot) -> dict[SymbolKey, ParsedSymbol]:
        return {
            (symbol.symbol_id, path): symbol
            for path, file in snapshot.files.items()
            for symbol in file.symbols if symbol.symbol_type != "FILE"
        }

    before, after = index_symbols(base), index_symbols(target)
    changes = []
    for key in sorted(before.keys() & after.keys()):
        previous, current = before[key], after[key]
        if (previous.comparison_source_hash or previous.code_hash) == (current.comparison_source_hash or current.code_hash):
            continue
        if previous.structural_hash and previous.structural_hash == current.structural_hash:
            category = "FORMATTING_ONLY"
        else:
            category = "MODIFIED"
        changes.append(Change(category, previous, current))
    deleted = {key: before[key] for key in before.keys() - after.keys()}
    added = {key: after[key] for key in after.keys() - before.keys()}
    changes.extend(_renames(deleted, added))
    changes.extend(Change("DELETED", before=deleted[key]) for key in sorted(deleted))
    changes.extend(Change("ADDED", after=added[key]) for key in sorted(added))

    # File-level whitespace outside definitions can change without affecting a symbol's source span.
    touched = {symbol.file_path for change in changes for symbol in (change.before, change.after) if symbol}
    for path in sorted((base.files.keys() & target.files.keys()) - touched):
        old_file = base.files[path].symbols[0]
        new_file = target.files[path].symbols[0]
        if old_file.code_hash != new_file.code_hash:
            changes.append(Change("FORMATTING_ONLY", old_file, new_file))

    base_deps, target_deps = dependencies(base), dependencies(target)
    deltas = dependency_delta(base_deps, target_deps)
    counts = Counter(change.category for change in changes)
    modules = defaultdict(Counter)
    for change in changes:
        for path in {s.file_path for s in (change.before, change.after) if s}:
            modules[path]["formatting_changes" if change.category == "FORMATTING_ONLY" else "symbol_changes"] += 1
    for edge in base_deps ^ target_deps:
        modules[edge.source_file]["dependency_changes"] += 1
    hotspots = [
        {
            "module": path, "structural_churn": counts["symbol_changes"] + counts["dependency_changes"],
            "symbol_changes": counts["symbol_changes"], "dependency_changes": counts["dependency_changes"],
            "formatting_changes": counts["formatting_changes"],
        }
        for path, counts in modules.items() if counts["symbol_changes"] or counts["dependency_changes"]
    ]
    return {
        "change_counts": {category: counts[category] for category in CHANGE_TYPES},
        "changes": [change.as_response() for change in changes],
        "dependency_deltas": deltas,
        "hotspot_modules": sorted(hotspots, key=lambda item: (-item["structural_churn"], item["module"])),
    }


def commit_messages(path: Path, base_sha: str, target_sha: str) -> dict:
    if base_sha == target_sha:
        return {"target_only": [], "base_only": [], "target_only_truncated": False, "base_only_truncated": False}
    messages = {}
    with Repo(path) as repo:
        for side, start, end in (("target_only", base_sha, target_sha), ("base_only", target_sha, base_sha)):
            commits = list(repo.iter_commits(f"{start}..{end}", max_count=COMMIT_LIMIT + 1))
            messages[side] = [
                {
                    "sha": commit.hexsha,
                    "message": redact_secrets(str(commit.message).strip())[:2000],
                    "committed_at": commit.committed_datetime.isoformat(),
                }
                for commit in commits[:COMMIT_LIMIT]
            ]
            messages[f"{side}_truncated"] = len(commits) > COMMIT_LIMIT
    return messages
