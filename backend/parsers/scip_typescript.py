"""Index the JavaScript and TypeScript files from one immutable Git snapshot."""

from functools import lru_cache
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
from tempfile import TemporaryDirectory

from backend.parsers.base import ParsedFileResult

SCRIPT_EXTENSIONS = frozenset({".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"})
INDEXER = Path(__file__).resolve().parents[2] / "frontend" / "scip-index.mjs"


@lru_cache(maxsize=8)
def index_scripts(
    repo_path: Path, sha: str, paths: tuple[str, ...], max_bytes: int,
) -> tuple[list[ParsedFileResult], list[tuple[str, str, str, int]]]:
    from backend.ingestion.security import redact_secrets
    from backend.ingestion.snapshot import SnapshotSource

    if not paths:
        return [], []
    source = SnapshotSource(repo_path, sha, max_bytes)
    with TemporaryDirectory(prefix="codeatlas-scip-") as work:
        root = Path(work)
        written = []
        destinations = set()
        for path in paths:
            if Path(path).is_reserved() or any(c in path for c in '<>"|?*'):
                continue
            text = source.read_text(path)
            if text is None:
                continue
            destination = root / path
            key = os.path.normcase(str(destination))
            if key in destinations or not destination.resolve().is_relative_to(root.resolve()):
                continue
            destinations.add(key)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(redact_secrets(text), encoding="utf-8", newline="\n")
            written.append(path)
        if not written:
            return [], []
        project_dirs = {parent.as_posix() for file in written for parent in PurePosixPath(file).parents}
        next_roots = []
        for folder in sorted(project_dirs):
            manifest = source.read_text(str(PurePosixPath(folder) / "package.json"))
            try:
                package = json.loads(manifest) if manifest else {}
            except (ValueError, TypeError):
                continue
            if isinstance(package, dict) and any(
                isinstance(package.get(field), dict) and "next" in package[field]
                for field in ("dependencies", "devDependencies", "peerDependencies")
            ):
                next_roots.append(folder)
        (root / "sources.json").write_text(json.dumps({"files": written, "nextRoots": next_roots}), encoding="utf-8")
        (root / "package.json").write_text('{"name":"codeatlas-snapshot","version":"1.0.0"}', encoding="utf-8")
        (root / "tsconfig.json").write_text(json.dumps({
            "compilerOptions": {"allowJs": True, "noEmit": True, "jsx": "preserve",
                                "module": "esnext", "moduleResolution": "bundler", "types": []},
            "files": ["./" + path for path in written],
        }), encoding="utf-8")
        env = {key: value for key, value in os.environ.items()
               if key.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP"}}
        try:
            subprocess.run(["node", str(INDEXER)], cwd=work, env=env, check=True, timeout=120,
                           capture_output=True)
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError("JavaScript/TypeScript indexing failed. Install the frontend dependencies with npm ci.") from exc
        graph = json.loads((root / "graph.json").read_text(encoding="utf-8"))
    links = [(source_id, target_id, kind, line) for source_id, target_id, kind, line in graph["links"]]
    return [ParsedFileResult.from_dict(item) for item in graph["files"]], links
