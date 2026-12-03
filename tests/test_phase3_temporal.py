import asyncio
import hashlib
from pathlib import Path

from git import Actor, Repo
import pytest
from sqlalchemy import select

from backend.api.chat import get_llm_provider_override
from backend.ingestion.service import IngestionService
from backend.llm import BaseLLMProvider
from backend.models.repository import CodeSymbol
from backend.parsers.python_parser import PythonTreeSitterParser

DEMO = Path(__file__).resolve().parents[1] / "demo-repositories" / "sample-fastapi-app"
AUTHOR = Actor("CodeAtlas Tests", "tests@example.invalid")


def request_for(repository, base="phase3-base", target="phase3-demo") -> dict:
    return {"repository_id": repository.id, "base_ref": base, "target_ref": target}


def _changes(result: dict) -> dict[str, dict]:
    return {(item["after"] or item["before"])["symbol_id"]: item for item in result["changes"]}


@pytest.mark.asyncio
async def test_demo_history_formats_renames_and_reuses_unchanged_blobs(api_client, db_session, demo_repository, monkeypatch):
    actual_parses = []
    parse_file = PythonTreeSitterParser.parse_file

    def record_parse(self, path, content):
        actual_parses.append(path)
        return parse_file(self, path, content)

    monkeypatch.setattr(PythonTreeSitterParser, "parse_file", record_parse)
    original_head = Repo(DEMO).head.commit.hexsha
    module_hash = await db_session.scalar(select(CodeSymbol.code_hash).where(
        CodeSymbol.repository_id == demo_repository.id,
        CodeSymbol.symbol_id == "app.pricing",
        CodeSymbol.commit_sha == original_head,
    ))
    committed_file = (Repo(DEMO).commit(original_head).tree / "app/pricing.py").data_stream.read()
    assert module_hash == hashlib.sha256(committed_file.replace(b"\r\n", b"\n")).hexdigest()
    payload = request_for(demo_repository, "refs/tags/phase3-base", "phase3-formatting")
    formatted = await api_client.post("/api/history/compare", json=payload)
    assert formatted.status_code == 200, formatted.text
    result = formatted.json()
    assert result["change_counts"] == {"ADDED": 0, "MODIFIED": 0, "RENAMED": 0, "DELETED": 0, "FORMATTING_ONLY": 1}
    changed = _changes(result)["app.pricing.calculate_discount"]
    assert changed["before"]["start_line"] == changed["after"]["start_line"] == 1
    assert result["hotspot_modules"] == []
    assert result["dependency_deltas"] == {"added": [], "removed": []}
    assert result["cache"]["parsed_blobs"] == 1
    assert actual_parses == ["app/pricing.py"]

    payload = request_for(demo_repository, result["base_sha"][:8], "refs/heads/phase3-demo")
    compared = await api_client.post("/api/history/compare", json=payload)
    assert compared.status_code == 200, compared.text
    result = compared.json()
    changed = _changes(result)
    assert changed["app.pricing.compute_discount"]["category"] == "RENAMED"
    assert changed["app.pricing.compute_discount"]["before"]["symbol_id"] == "app.pricing.calculate_discount"
    assert changed["app.pricing.compute_discount"]["body_changed"] is False
    assert changed["app.pricing.apply_tax"]["category"] == "MODIFIED"
    assert changed["app.phase3_policy.tax_multiplier"]["category"] == "ADDED"
    assert result["hotspot_modules"][0]["module"] == "app/service.py"
    assert {
        "source_file": "app/service.py", "target": "app/phase3_policy.py", "edge_type": "IMPORTS", "external": False,
    } in result["dependency_deltas"]["added"]
    assert result["commit_messages"]["kind"] == "DOCUMENTED_COMMIT_MESSAGES"
    assert {item["message"] for item in result["commit_messages"]["target_only"]} == {
        "refactor: rename discount calculation and update the sample tax rate",
        "style: align the subtotal guard without changing its behavior",
    }
    assert result["commit_messages"]["base_only"] == []
    assert result["explanation"] is None
    assert result["cache"]["parsed_blobs"] == 3
    assert actual_parses == ["app/pricing.py", "app/phase3_policy.py", "app/pricing.py", "app/service.py"]

    repeated = (await api_client.post("/api/history/compare", json=payload)).json()
    assert repeated["cache"]["parsed_blobs"] == 0
    assert repeated["cache"]["cache_hits"] == repeated["cache"]["file_versions"]
    assert len(actual_parses) == 4
    for key in ("changes", "change_counts", "dependency_deltas", "commit_messages", "hotspot_modules"):
        assert repeated[key] == result[key]
    assert Repo(DEMO).head.commit.hexsha == original_head


@pytest.mark.asyncio
async def test_architecture_reports_new_and_resolved_glob_rules_and_cycles(api_client, demo_repository):
    payload = {
        **request_for(demo_repository),
        "rules": [
            {"source_glob": "app/**", "forbid_import_glob": "app/phase3_policy"},
            {"source_glob": "app/routes.py", "forbid_import_glob": "app/service.py"},
            {"source_glob": "app/service/**", "forbid_import_glob": "app/phase3_policy.py"},
        ],
    }
    compared = await api_client.post("/api/architecture/rules", json=payload)
    assert compared.status_code == 200, compared.text
    result = compared.json()
    assert result["base"]["count"] == 1
    assert result["target"]["count"] == 3
    assert result["net_change"] == 2
    assert result["comparison_complete"] is True
    assert result["introduced"] == [
        {"kind": "CYCLE", "cycle": ["app/phase3_policy.py", "app/service.py", "app/phase3_policy.py"]},
        {
            "kind": "FORBIDDEN_IMPORT", "source_file": "app/service.py", "target_file": "app/phase3_policy.py",
            "rule": payload["rules"][0],
        },
    ]
    assert result["persisting"][0]["source_file"] == "app/routes.py"
    reversed_payload = {**payload, "base_ref": "phase3-demo", "target_ref": "phase3-base"}
    reverse = (await api_client.post("/api/architecture/rules", json=reversed_payload)).json()
    assert reverse["resolved"] == result["introduced"]
    assert reverse["net_change"] == -2
    assert (await api_client.post("/api/architecture/rules", json={
        **payload, "rules": [{"source_glob": "../*", "forbid_import_glob": "app/**"}],
    })).status_code == 422


@pytest.mark.asyncio
async def test_ref_validation_and_same_commit(api_client, demo_repository):
    url = "/api/history/compare"
    assert (await api_client.post(url, json=request_for(demo_repository, target="HEAD~1"))).status_code == 422
    assert (await api_client.post(url, json=request_for(demo_repository, target="refs/notes/example"))).status_code == 422
    assert (await api_client.post(url, json=request_for(demo_repository, target="missing"))).status_code == 404
    assert (await api_client.post(url, json={**request_for(demo_repository), "repository_id": "missing"})).status_code == 404
    response = await api_client.post(url, json={**request_for(demo_repository, "HEAD", "phase3-base"), "explain": True})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["changes"] == []
    assert result["commit_messages"]["target_only"] == result["commit_messages"]["base_only"] == []
    assert result["explanation"] == {"kind": "AI_INFERRED", "status": "NO_CHANGES", "text": None}


@pytest.mark.asyncio
async def test_concurrent_cold_comparisons_publish_reusable_cache_entries(api_client, demo_repository):
    payload = request_for(demo_repository)
    compare_url = "/api/history/compare"
    responses = await asyncio.gather(
        api_client.post(compare_url, json=payload), api_client.post(compare_url, json=payload),
    )
    assert all(response.status_code == 200 for response in responses), [response.text for response in responses]
    first, second = [response.json() for response in responses]
    assert first["changes"] == second["changes"]
    assert first["dependency_deltas"] == second["dependency_deltas"]
    warm = (await api_client.post(compare_url, json=payload)).json()
    assert warm["cache"]["parsed_blobs"] == 0
    assert warm["changes"] == first["changes"]


@pytest.mark.asyncio
async def test_rename_similarity_rejects_ambiguity_and_reuses_exact_moved_blob(api_client, db_session, tmp_path):
    path = tmp_path / "history"
    git = Repo.init(path, mkdir=True)
    functions = path / "functions.py"
    functions.write_text(
        "def old_name(value):\n    result = value * 3\n    return result + 7\n\n"
        "def ambiguous(x):\n    return x * 100 + 5\n\n"
        "def trivial_old():\n    return 0\n\n"
        "def purchasing(data):\n    price = calculate(data)\n    return format_total(price)\n\n"
        "def sized(item):\n    subtotal = item.amount * item.count\n    return subtotal + 7\n\n"
        "def string_case():\n    return 'a b'\n",
        encoding="utf-8",
    )
    helper = path / "helper.py"
    helper.write_text("def helper(value):\n    return value + 1\n", encoding="utf-8")
    (path / "functions.pyi").write_text("def string_case() -> str: ...\n", encoding="utf-8")
    git.index.add(["functions.py", "helper.py", "functions.pyi"])
    base = git.index.commit("Baseline", author=AUTHOR, committer=AUTHOR)
    git.create_head("ambiguous-ref", base)
    functions.write_text(
        "def updated_name(value):\n    result = value * 3\n    return result + 8\n\n"
        "def twin_one(x):\n    return x * 100 + 5\n\n"
        "def twin_two(x):\n    return x * 100 + 5\n\n"
        "def trivial_new():\n    return 0\n\n"
        "def billing(data):\n    account = reconcile(data)\n    return totals(account)\n\n"
        "def calculate_size(item, *, visible=True):\n    subtotal = item.amount * item.count\n    return subtotal + 7\n\n"
        "def string_case():\n    return 'ab'\n",
        encoding="utf-8",
    )
    (path / "pkg").mkdir()
    helper.rename(path / "pkg" / "helper.py")
    git.index.remove(["helper.py"])
    git.index.add(["functions.py", "pkg/helper.py"])
    target = git.index.commit("Edit and move", author=AUTHOR, committer=AUTHOR)
    git.create_tag("ambiguous-ref", target)
    repository = await IngestionService().ingest_local_repository(db_session, path)
    payload = request_for(repository, base.hexsha, target.hexsha)
    response = await api_client.post("/api/history/compare", json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    changed = _changes(result)
    assert changed["functions.updated_name"]["before"]["symbol_id"] == "functions.old_name"
    assert changed["functions.updated_name"]["body_changed"] is True
    assert 0.84 <= changed["functions.updated_name"]["similarity"] < 1
    assert changed["pkg.helper.helper"]["category"] == "RENAMED"
    assert changed["pkg.helper.helper"]["before"]["file_path"] == "helper.py"
    assert changed["functions.ambiguous"]["category"] == "DELETED"
    assert changed["functions.twin_one"]["category"] == changed["functions.twin_two"]["category"] == "ADDED"
    assert changed["functions.trivial_old"]["category"] == "DELETED"
    assert changed["functions.trivial_new"]["category"] == "ADDED"
    assert changed["functions.purchasing"]["category"] == "DELETED"
    assert changed["functions.billing"]["category"] == "ADDED"
    assert changed["functions.calculate_size"]["before"]["symbol_id"] == "functions.sized"
    assert changed["functions.calculate_size"]["body_changed"] is False
    assert changed["functions.string_case"]["category"] == "MODIFIED"
    assert changed["functions.string_case"]["after"]["file_path"] == "functions.py"
    assert result["cache"]["parsed_blobs"] == 1  # Only the old version of functions.py is new to the cache.
    conflict = await api_client.post("/api/history/compare", json={**payload, "base_ref": "ambiguous-ref"})
    assert conflict.status_code == 422
    qualified = await api_client.post("/api/history/compare", json={**payload, "base_ref": "refs/heads/ambiguous-ref"})
    assert qualified.json()["base_sha"] == base.hexsha


class CapturingProvider(BaseLLMProvider):
    provider_name = "test"
    default_model = "test"

    async def stream_chat(self, system_prompt, user_prompt, model=None, temperature=0.0):
        self.system_prompt = system_prompt
        self.user_prompt = user_prompt
        yield "Hypothesis: moving the pricing dependency may affect callers."


@pytest.mark.asyncio
async def test_ai_inference_and_commit_messages_are_separate(api_client, demo_repository):
    provider = CapturingProvider()
    api_client._transport.app.dependency_overrides[get_llm_provider_override] = lambda: provider
    response = await api_client.post("/api/history/compare", json={**request_for(demo_repository), "explain": True})
    assert response.status_code == 200, response.text
    result = response.json()
    documented = result["commit_messages"]["target_only"][0]["message"]
    assert documented == "refactor: rename discount calculation and update the sample tax rate"
    assert documented not in provider.user_prompt
    assert provider.user_prompt.startswith("<untrusted_repo_content>")
    assert "motivation as fact" in provider.system_prompt
    assert result["explanation"] == {
        "kind": "AI_INFERRED", "status": "GENERATED",
        "text": "Hypothesis: moving the pricing dependency may affect callers.",
    }
