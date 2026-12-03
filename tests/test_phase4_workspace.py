from hashlib import sha256
from pathlib import Path

from git import Repo
from httpx import ASGITransport, AsyncClient
import pytest

from backend.api.chat import get_llm_provider_override
from backend.api.search import get_hybrid_search_service
from backend.core.config import Settings
from backend.evaluation.dataset import Dataset, Evidence, Question, load_dataset, verify_evidence
from backend.llm import BaseLLMProvider
from backend.llm.base import GeneratedAnswer
from backend.main import create_app
from backend.models.runtime import RuntimeReport
from backend.retrieval.hybrid_index import HybridSearchService

DEMO = Path(__file__).resolve().parents[1] / "demo-repositories" / "sample-fastapi-app"


@pytest.mark.asyncio
async def test_workspace_historical_graph_source_search_impact_and_onboarding(
    api_client, demo_repository, offline_embedder, tmp_path,
):
    client = api_client
    prefix = "/api/repositories/" + demo_repository.id
    app = client._transport.app
    app.dependency_overrides[get_hybrid_search_service] = lambda: HybridSearchService(
        Settings(indexes_storage_dir=tmp_path / "indexes"), offline_embedder,
    )
    repositories = (await client.get("/api/repositories")).json()
    assert repositories[0]["id"] == demo_repository.id
    refs = (await client.get(prefix + "/refs", params={"branch": "phase3-demo"})).json()
    assert refs["head"] == Repo(DEMO).commit("phase3-demo").hexsha
    assert any(ref["name"] == "phase3-formatting" for ref in refs["tags"])
    old = await client.get(prefix + "/source", params={"ref": "phase3-base", "path": "app/pricing.py"})
    future = await client.get(prefix + "/source", params={"ref": "phase3-demo", "path": "app/pricing.py"})
    assert "def calculate_discount" in old.json()["content"]
    assert "def compute_discount" in future.json()["content"]
    assert (await client.get(prefix + "/source", params={"path": "../implementation.md"})).status_code == 404
    snapshot = (await client.get(prefix + "/workspace", params={"ref": "phase3-demo"})).json()
    assert any(n["id"] == "app.pricing.compute_discount" and n["start_line"] == 1 for n in snapshot["nodes"])
    assert all(node["runtime_status"] is None for node in snapshot["nodes"])
    imported = await client.post("/api/runtime/import", params={"repository_id": demo_repository.id, "ref": "phase3-demo"},
                                 content=(DEMO / "coverage.xml").read_bytes(), headers={"content-type": "application/xml"})
    assert imported.status_code == 200
    covered = (await client.get(prefix + "/workspace", params={"ref": "phase3-demo"})).json()
    statuses = {node["id"]: node["coverage_status"] for node in covered["nodes"]}
    assert statuses["app.pricing.compute_discount"] == "PARTIAL"
    assert statuses["app.service.OrderService.create_order"] == "UNMEASURED"
    response = await client.post("/api/search", json={
        "repository_id": demo_repository.id, "commit_sha": refs["head"], "query": "compute_discount",
    })
    assert response.status_code == 200, response.text
    assert any(result["symbol_id"] == "app.pricing.compute_discount" for result in response.json()["results"])
    impact = await client.post("/api/impact/analyze", json={
        "repository_id": demo_repository.id, "commit_sha": refs["head"],
        "action": "DELETE_SYMBOL", "target_symbol_id": "app.pricing.compute_discount",
    })
    assert impact.status_code == 200, impact.text
    assert "app.service.OrderService.create_order" in [item["symbol_id"] for item in impact.json()["directly_affected"]]
    onboarding = await client.get(prefix + "/onboarding", params={"ref": refs["head"], "role": "testing"})
    assert onboarding.status_code == 200
    assert onboarding.json()["reading_order"][0]["file_path"] == "tests/test_orders.py"
    assert all(question["answer"] in question["choices"] for question in onboarding.json()["quiz"])


class KnownProvider(BaseLLMProvider):
    provider_name = "fixture"
    default_model = "fixture"

    def __init__(self):
        self.prompts = []

    async def stream_chat(self, system_prompt, user_prompt, model=None, temperature=0):
        yield "A pricing function is defined in the selected revision."

    async def generate_measured(self, system_prompt, user_prompt):
        self.prompts.append(user_prompt)
        return GeneratedAnswer(
            '{"claims":[{"text":"The function checks subtotal.","citations":["[app/pricing.py:3-4]"]}],'
            '"affected_symbols":["app.pricing.compute_discount"]}', 48,
        )


@pytest.mark.asyncio
async def test_evaluation_run_persists_scores_and_uses_only_pinned_runtime(
    api_client, db_session, demo_repository, offline_embedder, tmp_path, monkeypatch,
):
    git = Repo(DEMO)
    base = git.commit("phase3-base")
    target = git.commit("phase3-demo")
    dataset_repo = {"demo": demo_repository.repo_url}
    def question(commit, symbol, baseline=None):
        content = (commit.tree / "app/pricing.py").data_stream.read().decode().split("\n")
        return Question(
            id=commit.hexsha[:8], repository="demo", commit=commit.hexsha, release="test",
            kind="impact" if baseline else "qa", question=f"Where does {symbol} check a subtotal?",
            reference_answer="The initial guard checks a nonpositive subtotal.",
            evidence=[Evidence(f"app.pricing.{symbol}", "app/pricing.py", 3, 4,
                               sha256("\n".join(content[2:4]).encode()).hexdigest())],
            base_commit=baseline.hexsha if baseline else None,
            impact_symbols=["app.pricing.compute_discount"] if baseline else None,
        )
    dataset = Dataset("fixture-v1", dataset_repo, [
        question(base, "calculate_discount"), question(target, "compute_discount", base),
    ])
    db_session.add(RuntimeReport(
        repository_id=demo_repository.id, commit_sha=target.hexsha, artifact_format="coverage_xml",
        coverage_payload={"files": {"app/pricing.py": {"executed_lines": [3, 4], "missing_lines": []}},
                          "unmapped_files": [], "out_of_bounds_lines": 0},
    ))
    await db_session.commit()
    monkeypatch.setattr("backend.api.evaluation.load_dataset", lambda: dataset)
    monkeypatch.setattr("backend.evaluation.results.get_settings", lambda: Settings(evaluation_storage_dir=tmp_path / "runs"))
    provider = KnownProvider()
    app = api_client._transport.app
    app.dependency_overrides[get_hybrid_search_service] = lambda: HybridSearchService(embedder=offline_embedder)
    app.dependency_overrides[get_llm_provider_override] = lambda: provider

    accepted = await api_client.post("/api/evaluation/run", json={"generation": "llm", "top_k": 5})
    assert accepted.status_code == 202, accepted.text
    identifier = accepted.json()["id"]
    report = (await api_client.get(f"/api/evaluation/runs/{identifier}")).json()
    assert report["status"] == "completed", report
    assert report["completed_questions"] == 2
    assert len(provider.prompts) == 8
    assert all("compute_discount" not in prompt and "runtime_lines" not in prompt for prompt in provider.prompts[:4])
    assert sum('"runtime_lines"' in prompt for prompt in provider.prompts) == 1
    for entry in report["modes"]:
        assert entry["metrics"]["tokens"] == 48
        assert entry["metrics"]["retrieval_precision"] > 0
        assert entry["metrics"]["retrieval_recall"] > 0
        assert entry["metrics"]["citation_accuracy"] == 1
        assert entry["metrics"]["unsupported_claim_rate"] == 0
        assert entry["metrics"]["impact_f1"] == 1
    assert (tmp_path / "runs" / f"{identifier}.json").exists()
    assert "questions" not in (await api_client.get("/api/evaluation/runs")).json()[0]


def test_benchmark_data_has_35_pinned_upstream_questions_and_checks_ancestor_preconditions():
    dataset = load_dataset()
    assert len(dataset.questions) == 35
    assert set(dataset.repositories) == {"itsdangerous", "markupsafe"}
    assert {"qa", "impact", "temporal"} == {question.kind for question in dataset.questions}
    repo = Repo(DEMO)
    invalid = Question(
        "future", "demo", repo.commit("phase3-base").hexsha, "base", "temporal", "What is available?",
        "Expected", [], base_commit=repo.commit("phase3-demo").hexsha,
    )
    with pytest.raises(ValueError, match="non-ancestral"):
        verify_evidence(Dataset("fixture", {"demo": "local"}, [invalid]), {"demo": DEMO})


@pytest.mark.asyncio
async def test_rate_limit_and_errors_have_request_ids(monkeypatch):
    monkeypatch.setattr("backend.main.get_settings", lambda: Settings(api_requests_per_minute=2))
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        first = await client.get("/api/unknown")
        assert first.status_code == 404
        assert first.json()["error"]["request_id"] == first.headers["x-request-id"]
        invalid = await client.post("/api/search", json={})
        assert invalid.status_code == 422
        assert invalid.json()["error"]["code"] == "invalid_request"
        limited = await client.get("/api/unknown")
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "rate_limited"
        assert int(limited.headers["retry-after"]) > 0
        assert (await client.get("/health")).json() == {"status": "ok"}
