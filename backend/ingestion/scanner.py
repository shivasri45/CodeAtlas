from dataclasses import dataclass
import os
from pathlib import Path
from backend.ingestion.security import (
    SecurityValidationError,
    assert_safe_path,
    is_binary_file,
    is_ignored_dir,
    is_secret_file,
    redact_secrets,
)


@dataclass(slots=True)
class ScannedFile:
    rel_path: str
    abs_path: Path
    size_bytes: int
    language: str
    content: str | None = None


LANGUAGE_BY_EXT = {
    ".py": "python",
    ".pyi": "python",
    ".js": "javascript",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".jsx": "jsx",
}


def scan_repository_files(
    repo_root: Path,
    max_repo_size_mb: int = 250,
    max_file_size_bytes: int = 1_048_576,
    max_repo_files: int = 10_000,
    load_python_content: bool = True,
) -> tuple[list[ScannedFile], list[str]]:
    resolved_root = repo_root.resolve()
    max_total_bytes = max_repo_size_mb * 1024 * 1024
    total_bytes = 0
    scanned: list[ScannedFile] = []
    skipped: list[str] = []

    for current_dir, dirnames, filenames in os.walk(resolved_root, topdown=True, followlinks=False):
        current_path = Path(current_dir)
        kept_dirs: list[str] = []
        for d in sorted(dirnames):
            if is_ignored_dir(d):
                continue
            candidate_dir = current_path / d
            if candidate_dir.is_symlink() or os.path.islink(candidate_dir):
                skipped.append(f"symlink:{candidate_dir.relative_to(resolved_root).as_posix()}")
                continue
            try:
                assert_safe_path(resolved_root, candidate_dir)
                kept_dirs.append(d)
            except SecurityValidationError:
                skipped.append(f"traversal:{d}")
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            candidate = current_path / fname
            rel_path = candidate.relative_to(resolved_root).as_posix()

            if candidate.is_symlink() or os.path.islink(candidate):
                skipped.append(f"symlink:{rel_path}")
                continue
            try:
                safe_path = assert_safe_path(resolved_root, candidate)
            except SecurityValidationError:
                skipped.append(f"traversal:{rel_path}")
                continue

            if is_secret_file(rel_path):
                skipped.append(f"secret:{rel_path}")
                continue

            try:
                size = safe_path.stat().st_size
            except OSError:
                skipped.append(f"unreadable:{rel_path}")
                continue

            total_bytes += size
            if total_bytes > max_total_bytes:
                raise SecurityValidationError(
                    f"Repository exceeds maximum allowed size of {max_repo_size_mb} MB"
                )

            if len(scanned) >= max_repo_files:
                raise SecurityValidationError(
                    f"Repository exceeds maximum file count limit of {max_repo_files}"
                )

            if size > max_file_size_bytes:
                skipped.append(f"oversize:{rel_path}")
                continue

            if is_binary_file(safe_path):
                skipped.append(f"binary:{rel_path}")
                continue

            language = LANGUAGE_BY_EXT.get(safe_path.suffix.lower(), "text")
            content: str | None = None
            if load_python_content and language == "python":
                try:
                    raw_text = safe_path.read_text(encoding="utf-8", errors="replace")
                    content = redact_secrets(raw_text)
                except OSError:
                    skipped.append(f"unreadable:{rel_path}")
                    continue

            scanned.append(
                ScannedFile(
                    rel_path=rel_path,
                    abs_path=safe_path,
                    size_bytes=size,
                    language=language,
                    content=content,
                )
            )

    return scanned, skipped
