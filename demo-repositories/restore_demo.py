"""Restore the demo Git refs without replacing checked-out source files."""

from pathlib import Path

from git import Repo

root = Path(__file__).resolve().parent
directory = root / "sample-fastapi-app"
bundle = root / "sample-fastapi-app.bundle"


def restore() -> None:
    if (directory / ".git").exists():
        return
    directory.mkdir(exist_ok=True)
    with Repo.init(directory) as repository:
        repository.git.symbolic_ref("HEAD", "refs/heads/bootstrap")
        repository.git.fetch(str(bundle), "refs/heads/*:refs/heads/*", "refs/tags/*:refs/tags/*")
        repository.git.symbolic_ref("HEAD", "refs/heads/main")
        # A clean CI clone may carry a gitlink and no files. Only fill missing paths.
        for item in repository.head.commit.tree.traverse():
            if item.type != "blob":
                continue
            path = directory / item.path
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(item.data_stream.read())
        coverage = directory / "coverage.xml"
        if not coverage.exists():
            coverage.write_bytes((repository.commit("phase3-demo").tree / "coverage.xml").data_stream.read())
        repository.git.read_tree("HEAD")


if __name__ == "__main__":
    restore()
