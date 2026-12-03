"""Create the bundled Phase 3 commits without changing the checked-out branch."""

from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path

from git import Actor, Blob, Commit, IndexFile, Repo
from git.index.typ import BaseIndexEntry, IndexEntry
from gitdb import IStream

DEMO_PATH = Path(__file__).resolve().parent / "sample-fastapi-app"
BASE_SHA = "9cccd62292459107f7103ceb45b3265e40cfc633"
AUTHOR = Actor("CodeAtlas Demo", "demo@example.invalid")


def _commit(repo: Repo, parent: Commit, files: dict[str, bytes], message: str) -> Commit:
    index = IndexFile(repo)
    index.entries = {
        (blob.path, 0): IndexEntry.from_base(BaseIndexEntry.from_blob(blob))
        for blob in parent.tree.traverse() if blob.type == "blob"
    }
    for path, content in files.items():
        stored = repo.odb.store(IStream(b"blob", len(content), BytesIO(content)))
        blob = Blob(repo, stored.binsha, 0o100644, path)
        index.entries[(path, 0)] = IndexEntry.from_base(BaseIndexEntry.from_blob(blob))
    date = datetime.fromtimestamp(parent.committed_date + 60, timezone.utc)
    return Commit.create_from_tree(
        repo, index.write_tree(), message, parent_commits=[parent], author=AUTHOR, committer=AUTHOR,
        author_date=date, commit_date=date,
    )


def build_history() -> dict[str, str]:
    with Repo(DEMO_PATH) as repo:
        base = repo.commit(BASE_SHA)
        pricing = (base.tree / "app/pricing.py").data_stream.read()
        formatted_pricing = pricing.replace(b"if subtotal <= 0:", b"if subtotal  <=  0:  # guard invalid subtotal")
        formatted = _commit(
            repo, base, {"app/pricing.py": formatted_pricing},
            "style: align the subtotal guard without changing its behavior",
        )
        service = (base.tree / "app/service.py").data_stream.read()
        target = _commit(repo, formatted, {
            "app/pricing.py": formatted_pricing.replace(b"calculate_discount", b"compute_discount").replace(b"0.08", b"0.09"),
            "app/service.py": service.replace(b"calculate_discount", b"compute_discount") + (
                b"\n\ndef configured_tax_rate() -> float:\n"
                b"    from app.phase3_policy import tax_multiplier\n"
                b"    return tax_multiplier() - 1.0\n"
            ),
            "app/phase3_policy.py": (
                b"from app.service import OrderService\n\n\n"
                b"def tax_multiplier() -> float:\n"
                b"    return 1.09 if OrderService else 1.08\n"
            ),
            "coverage.xml": (DEMO_PATH / "coverage.xml").read_bytes().replace(b"\r\n", b"\n"),
        }, "refactor: rename discount calculation and update the sample tax rate")
        intended = {"phase3-base": base, "phase3-formatting": formatted, "phase3-demo": target}
        existing = {reference.path: reference for reference in repo.references}
        for name, commit in intended.items():
            is_branch = name == "phase3-demo"
            path = f"refs/{'heads' if is_branch else 'tags'}/{name}"
            if path in existing:
                if existing[path].commit.hexsha != commit.hexsha:
                    raise ValueError(f"{path} already points to a different commit")
            elif is_branch:
                repo.create_head(name, commit)
            else:
                repo.create_tag(name, commit)
        return {name: commit.hexsha for name, commit in intended.items()}


if __name__ == "__main__":
    for ref, sha in build_history().items():
        print(f"{ref} {sha}")
