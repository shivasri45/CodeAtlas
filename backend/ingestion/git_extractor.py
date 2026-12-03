from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import combinations
import os
from pathlib import Path
import subprocess
from git import Repo
from backend.ingestion.security import is_ignored_dir, is_secret_file


@dataclass(slots=True)
class CommitRecord:
    commit_sha: str
    author_name: str
    author_email: str
    message: str
    committed_at: datetime
    parent_shas: list[str]
    changed_files: list[dict]


@dataclass(slots=True)
class CoChangeEdgeData:
    file_a: str
    file_b: str
    co_change_count: int
    file_a_commits: int
    file_b_commits: int
    jaccard_score: float
    sample_commits: list[str]


def _should_track_git_path(rel_path: str) -> bool:
    parts = Path(rel_path).parts
    if any(is_ignored_dir(p) for p in parts[:-1]):
        return False
    return not is_secret_file(rel_path)


def clone_github_repository(
    repo_url: str,
    dest_dir: Path,
    branch: str | None = None,
    tag: str | None = None,
    commit: str | None = None,
    timeout_seconds: int = 120,
) -> Repo:
    dest_dir.parent.mkdir(parents=True, exist_ok=True)
    null_device = "NUL" if os.name == "nt" else "/dev/null"
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"

    cmd = [
        "git",
        "clone",
        "-c",
        "core.symlinks=false",
        "-c",
        f"core.hooksPath={null_device}",
    ]
    ref = branch or tag
    if ref:
        cmd.extend(["--branch", ref])
    cmd.extend(["--", repo_url, str(dest_dir)])

    result = subprocess.run(
        cmd,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout_seconds,
        check=False,
    )
    if result.returncode != 0:
        err = (result.stderr or result.stdout or "git clone failed").strip()
        raise RuntimeError(f"git clone failed: {err}")

    if commit:
        co = subprocess.run(
            ["git", "-C", str(dest_dir), "checkout", commit, "--"],
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
        if co.returncode != 0:
            err = (co.stderr or co.stdout or f"git checkout {commit} failed").strip()
            raise ValueError(f"Failed to checkout commit {commit}: {err}")

    return Repo(str(dest_dir))


def get_head_blob_shas(repo: Repo, commit_sha: str | None = None) -> dict[str, str]:
    blobs: dict[str, str] = {}
    if commit_sha == "0" * 40 or (commit_sha is None and not repo.head.is_valid()):
        return blobs
    commit = repo.commit(commit_sha) if commit_sha else repo.head.commit
    for item in commit.tree.traverse():
        if item.type == "blob":
            blobs[item.path.replace("\\", "/")] = item.hexsha
    return blobs


def extract_commit_history(
    repo_path: Path,
    max_commits: int = 500,
    max_files_per_commit_for_cochange: int = 40,
    min_cochange_count: int = 1,
) -> tuple[str, str | None, list[CommitRecord], list[CoChangeEdgeData]]:
    repo = Repo(str(repo_path))
    if not repo.head.is_valid():
        return "0" * 40, None, [], []

    head_sha = repo.head.commit.hexsha
    try:
        active_branch = repo.active_branch.name if not repo.head.is_detached else None
    except TypeError:
        active_branch = None

    commits_out: list[CommitRecord] = []
    file_commit_counts: Counter[str] = Counter()
    pair_counts: Counter[tuple[str, str]] = Counter()
    pair_commits: dict[tuple[str, str], list[str]] = defaultdict(list)

    for commit in repo.iter_commits(head_sha, max_count=max_commits):
        committed_dt = datetime.fromtimestamp(commit.committed_date, tz=timezone.utc)
        parent_shas = [p.hexsha for p in commit.parents]
        changed_files: list[dict] = []

        if commit.parents:
            diffs = commit.parents[0].diff(commit)
            for diff in diffs:
                path = diff.b_path or diff.a_path
                if not path:
                    continue
                norm_path = path.replace("\\", "/")
                if not _should_track_git_path(norm_path):
                    continue
                blob_sha = diff.b_blob.hexsha if diff.b_blob is not None else None
                changed_files.append(
                    {
                        "path": norm_path,
                        "change_type": diff.change_type or "M",
                        "blob_sha": blob_sha,
                    }
                )
        else:
            for item in commit.tree.traverse():
                if item.type == "blob":
                    norm_path = item.path.replace("\\", "/")
                    if not _should_track_git_path(norm_path):
                        continue
                    changed_files.append(
                        {
                            "path": norm_path,
                            "change_type": "A",
                            "blob_sha": item.hexsha,
                        }
                    )

        commits_out.append(
            CommitRecord(
                commit_sha=commit.hexsha,
                author_name=commit.author.name or "Unknown",
                author_email=commit.author.email or "",
                message=(commit.message or "").strip(),
                committed_at=committed_dt,
                parent_shas=parent_shas,
                changed_files=changed_files,
            )
        )

        unique_files = sorted({entry["path"] for entry in changed_files})
        for fpath in unique_files:
            file_commit_counts[fpath] += 1

        if 2 <= len(unique_files) <= max_files_per_commit_for_cochange:
            for a, b in combinations(unique_files, 2):
                pair = (a, b)
                pair_counts[pair] += 1
                if len(pair_commits[pair]) < 10:
                    pair_commits[pair].append(commit.hexsha)

    co_changed: list[CoChangeEdgeData] = []
    for (a, b), count in pair_counts.items():
        if count < min_cochange_count:
            continue
        union_commits = file_commit_counts[a] + file_commit_counts[b] - count
        jaccard = round(count / union_commits, 4) if union_commits > 0 else 0.0
        co_changed.append(
            CoChangeEdgeData(
                file_a=a,
                file_b=b,
                co_change_count=count,
                file_a_commits=file_commit_counts[a],
                file_b_commits=file_commit_counts[b],
                jaccard_score=jaccard,
                sample_commits=pair_commits[(a, b)],
            )
        )

    return head_sha, active_branch, commits_out, co_changed
