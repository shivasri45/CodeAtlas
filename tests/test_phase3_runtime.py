from pathlib import Path

from git import Actor, Repo
import pytest

from backend.ingestion.service import IngestionService
from backend.runtime.artifacts import MAX_ARTIFACT_BYTES

DEMO = Path(__file__).resolve().parents[1] / "demo-repositories" / "sample-fastapi-app"


@pytest.mark.asyncio
async def test_demo_xml_runtime_and_analytics_are_commit_scoped(api_client, demo_repository):
    query = {"repository_id": demo_repository.id, "ref": "phase3-demo"}
    imported = await api_client.post(
        "/api/runtime/import", params=query, content=(DEMO / "coverage.xml").read_bytes(),
        headers={"content-type": "application/xml"},
    )
    assert imported.status_code == 200, imported.text
    result = imported.json()
    assert result["commit_sha"] == Repo(DEMO).commit("phase3-demo").hexsha
    assert result["artifact_format"] == "coverage_xml"
    symbols = {item["symbol_id"]: item for item in result["symbols"]}
    discount = symbols["app.pricing.compute_discount"]
    assert discount["runtime_status"] == "RUNTIME_CONFIRMED"
    assert discount["coverage_status"] == "PARTIAL"
    assert discount["executed_ranges"] == [{"start_line": 3, "end_line": 4}, {"start_line": 6, "end_line": 6}]
    assert discount["missing_ranges"] == [{"start_line": 8, "end_line": 8}]
    assert discount["line_coverage_percent"] == 75
    tax = symbols["app.pricing.apply_tax"]
    assert tax["runtime_status"] == "STATIC_ONLY_UNCOVERED"
    assert tax["coverage_status"] == "UNCOVERED"
    assert tax["missing_ranges"] == [{"start_line": 16, "end_line": 17}]
    assert symbols["app.service.OrderService.create_order"]["coverage_status"] == "UNMEASURED"
    assert result["dynamic_only"] == [
        {"file_path": "app/phase3_policy.py", "runtime_status": "DYNAMIC_ONLY", "symbol_id": None, "start_line": 1, "end_line": 1},
    ]
    health = result["health"]
    assert health["coverage"] == {
        "measured_line_count": 8, "executed_line_count": 4, "line_coverage_percent": 50.0,
        "unmapped_files": [], "out_of_bounds_lines": 0,
    }
    assert health["cyclomatic_complexity"]["maximum"] == 6
    assert health["cyclomatic_complexity"]["hotspots"][0]["symbol_id"] == "app.pricing.compute_discount"
    assert {"module": "app/service.py", "fan_in": 2, "fan_out": 4} in health["coupling"]
    assert {"file_path": "app/pricing.py", "symbol_id": "app.pricing.apply_tax", "missing_line_count": 2,
            "missing_ranges": [{"start_line": 16, "end_line": 17}]} in health["test_coverage_gaps"]
    assert any(candidate["symbol_id"] == "app.service.configured_tax_rate" for candidate in health["dead_code_candidates"])
    assert all(candidate["symbol_id"] != "app.pricing.compute_discount" for candidate in health["dead_code_candidates"])
    url = f"/api/analytics/{demo_repository.id}"
    for _ in range(2):
        fetched = await api_client.get(url, params={"ref": "phase3-demo"})
        assert fetched.status_code == 200
        assert fetched.json() == result
    unmeasured = (await api_client.get(url, params={"ref": "phase3-base"})).json()
    assert unmeasured["report_id"] is None
    assert unmeasured["health"]["coverage"]["line_coverage_percent"] is None
    assert unmeasured["runtime_counts"]["RUNTIME_CONFIRMED"] == 0


@pytest.mark.asyncio
async def test_json_lines_ranges_missing_files_and_report_replacement(api_client, demo_repository):
    url = "/api/runtime/import"
    payload = {"repository_id": demo_repository.id, "ref": "phase3-demo", "artifact_format": "pytest_json"}
    raw = {
        "source_roots": ["C:/agent/workspace/temporary-project/app"],
        "files": {
            (DEMO / "app/pricing.py").as_posix(): {"executed_lines": [3, 999], "missing_lines": [3, 16]},
            "C:/agent/workspace/temporary-project/app/pricing.py": {"executed_lines": [3]},
            "not_here.py": {"executed_lines": [1]},
        },
        "traces": [{"file_path": "app/pricing.py", "start_line": 6, "end_line": 8}],
    }
    response = await api_client.post(url, json={**payload, "artifact": raw})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["health"]["coverage"] == {
        "measured_line_count": 5, "executed_line_count": 4, "line_coverage_percent": 80.0,
        "unmapped_files": ["not_here.py"], "out_of_bounds_lines": 1,
    }
    response = await api_client.post(
        url, params={"repository_id": demo_repository.id, "ref": "phase3-demo"},
        json={"files": {}},
    )
    assert response.status_code == 200, response.text
    empty = response.json()
    assert empty["report_id"] == result["report_id"]
    assert empty["runtime_counts"]["RUNTIME_CONFIRMED"] == 0
    assert empty["health"]["coverage"]["line_coverage_percent"] is None
    assert empty["health"]["test_coverage_gaps"] == []
    fetched = await api_client.get(f"/api/analytics/{demo_repository.id}", params={"ref": "phase3-demo"})
    assert fetched.json() == empty


@pytest.mark.asyncio
async def test_definition_hits_do_not_confirm_execution_and_nested_body_has_one_owner(api_client, db_session, tmp_path):
    directory = tmp_path / "nested"
    git = Repo.init(directory, mkdir=True)
    (directory / "nest.py").write_text(
        "def outer():\n"
        "    marker = 7\n"
        "    def inner():\n"
        "        return marker\n"
        "    return inner\n"
        "\n"
        "@decorate\n"
        "def inline(): return 1\n",
        encoding="utf-8",
    )
    git.index.add(["nest.py"])
    author = Actor("CodeAtlas Tests", "tests@example.invalid")
    git.index.commit("Nested execution sample", author=author, committer=author)
    repository = await IngestionService().ingest_local_repository(db_session, directory)
    imported = await api_client.post(
        "/api/runtime/import", params={"repository_id": repository.id},
        json={"files": {"nest.py": {"executed_lines": [1, 4, 7, 8], "missing_lines": [2, 5]}}},
    )
    assert imported.status_code == 200, imported.text
    result = imported.json()
    by_id = {entry["symbol_id"]: entry for entry in result["symbols"]}
    assert by_id["nest.outer.inner"]["executed_ranges"] == [{"start_line": 4, "end_line": 4}]
    assert by_id["nest.outer"]["runtime_status"] == "STATIC_ONLY_UNCOVERED"
    assert by_id["nest.inline"]["coverage_status"] == "UNMEASURED"
    assert [(entry["start_line"], entry["end_line"]) for entry in result["dynamic_only"]] == [(1, 1), (7, 8)]


@pytest.mark.asyncio
@pytest.mark.parametrize(("content", "media_type", "status"), [
    ('<!DOCTYPE coverage><coverage/>', "application/xml", 422),
    ('<coverage><packages></coverage>', "application/xml", 422),
    ('<testsuite/>', "application/xml", 422),
    ('<coverage><packages><package><classes><class filename="../outside.py"/></classes></package></packages></coverage>',
     "application/xml", 422),
    ('{"files":{"..\\\\outside.py":{"executed_lines":[1]}}}', "application/json", 422),
    ('{"files":', "application/json", 422),
    ('{"files":{},"files":{}}', "application/json", 422),
    ('{"tests":[]}', "application/json", 422),
    ('{"traces":[{"path":"app/pricing.py","start_line":1,"end_line":300000}]}', "application/json", 422),
    ('{"files":{"app/pricing.py":{"executed_lines":[true,0]}}}', "application/json", 422),
    ('anything', "application/octet-stream", 415),
])
async def test_rejects_malformed_and_unsafe_artifacts(api_client, content, media_type, status):
    response = await api_client.post(
        "/api/runtime/import", params={"repository_id": "unused"},
        content=content, headers={"content-type": media_type},
    )
    assert response.status_code == status, response.text


@pytest.mark.asyncio
async def test_rejects_oversized_fixed_and_streamed_artifacts(api_client):
    async def chunks():
        yield b" " * (MAX_ARTIFACT_BYTES // 2 + 1)
        yield b" " * (MAX_ARTIFACT_BYTES // 2 + 1)

    headers = {"content-type": "application/json"}
    fixed = await api_client.post("/api/runtime/import", content=b" " * (MAX_ARTIFACT_BYTES + 1), headers=headers)
    streamed = await api_client.post("/api/runtime/import", content=chunks(), headers=headers)
    assert fixed.status_code == streamed.status_code == 413
