from pathlib import Path

from git import Repo
from git.exc import BadName, BadObject, GitError

from backend.ingestion.security import BINARY_EXTENSIONS, is_ignored_dir, is_secret_file


class SnapshotSource:
    """Read regular text blobs directly from an indexed Git commit."""

    def __init__(self, repo_path: Path | None, commit_sha: str, max_file_size_bytes: int) -> None:
        self.max_file_size_bytes = max_file_size_bytes
        self.tree = None
        if repo_path is not None:
            try:
                self.tree = Repo(repo_path).commit(commit_sha).tree
            except (BadName, BadObject, GitError, OSError, ValueError):
                pass

    def read_text(self, file_path: str) -> str | None:
        parts = file_path.split("/")
        if (
            self.tree is None
            or "\\" in file_path
            or ":" in file_path
            or any(part in {"", ".", ".."} or is_ignored_dir(part) for part in parts)
            or is_secret_file(file_path)
            or Path(file_path).suffix.lower() in BINARY_EXTENSIONS
        ):
            return None
        try:
            blob = self.tree / file_path
            if blob.mode not in {0o100644, 0o100755} or blob.size > self.max_file_size_bytes:
                return None
            data = blob.data_stream.read()
        except (BadName, BadObject, GitError, KeyError, OSError, ValueError):
            return None
        if b"\x00" in data[:8192]:
            return None
        return data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
