from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re

from git import Repo

DATASET = Path(__file__).resolve().parents[2] / "benchmarks" / "questions.json"
SHA = re.compile(r"[0-9a-f]{40}")


@dataclass(frozen=True, slots=True)
class Evidence:
    symbol_id: str
    file_path: str
    start_line: int
    end_line: int
    sha256: str


@dataclass(frozen=True, slots=True)
class Question:
    id: str
    repository: str
    commit: str
    release: str
    kind: str
    question: str
    reference_answer: str
    evidence: list[Evidence]
    base_commit: str | None = None
    impact_symbols: list[str] | None = None


@dataclass(frozen=True, slots=True)
class Dataset:
    version: str
    repositories: dict[str, str]
    questions: list[Question]


def load_dataset(path: Path = DATASET) -> Dataset:
    raw = json.loads(path.read_text(encoding="utf-8"))
    questions = [
        Question(**{**entry, "evidence": [Evidence(**item) for item in entry["evidence"]]})
        for entry in raw["questions"]
    ]
    if len({item.id for item in questions}) != len(questions):
        raise ValueError("Benchmark question IDs must be unique")
    for question in questions:
        if question.repository not in raw["repositories"] or not SHA.fullmatch(question.commit):
            raise ValueError(f"{question.id} must point to an allowlisted repository and full commit SHA")
        if question.base_commit and not SHA.fullmatch(question.base_commit):
            raise ValueError(f"{question.id} must pin the temporal baseline to a full commit SHA")
        if not question.evidence or any(not 1 <= item.start_line <= item.end_line for item in question.evidence):
            raise ValueError(f"{question.id} lacks valid gold line spans")
    return Dataset(raw["version"], raw["repositories"], questions)


def verify_evidence(dataset: Dataset, paths: dict[str, Path]) -> None:
    """Check the actual immutable source lines without loading upstream modules."""
    for name, path in paths.items():
        with Repo(path) as repo:
            source_lines: dict[tuple[str, str], list[str]] = {}
            checked_ancestry = set()
            for question in dataset.questions:
                if question.repository != name:
                    continue
                commit = repo.commit(question.commit)
                if question.base_commit and (question.base_commit, question.commit) not in checked_ancestry:
                    if not repo.is_ancestor(repo.commit(question.base_commit), commit) or question.base_commit == question.commit:
                        raise ValueError(f"{question.id} has a non-ancestral temporal baseline")
                    checked_ancestry.add((question.base_commit, question.commit))
                for evidence in question.evidence:
                    key = (commit.hexsha, evidence.file_path)
                    if key not in source_lines:
                        blob = commit.tree / evidence.file_path
                        source_lines[key] = blob.data_stream.read().decode("utf-8").replace("\r\n", "\n").split("\n")
                    block = source_lines[key][evidence.start_line - 1:evidence.end_line]
                    if (
                        len(block) != evidence.end_line - evidence.start_line + 1
                        or hashlib.sha256("\n".join(block).encode()).hexdigest() != evidence.sha256
                    ):
                        raise ValueError(f"{question.id} gold evidence does not match {evidence.file_path} at its pinned commit")
