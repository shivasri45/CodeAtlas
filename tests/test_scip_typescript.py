import json

from git import Actor, Repo
import pytest

from backend.api.chat import get_llm_provider_override
from backend.api.search import get_hybrid_search_service
from backend.core.config import Settings
from backend.ingestion.service import IngestionService
from backend.llm.base import BaseLLMProvider
from backend.retrieval.hybrid_index import HybridSearchService


class FixtureAnswer(BaseLLMProvider):
    provider_name = "fixture"
    default_model = "fixture"

    async def stream_chat(self, system_prompt, user_prompt, model=None, temperature=0):
        if "GET /products/chair" in user_prompt.split("Indexed Repository Context:")[0]:
            assert "Next.js app router, page" in user_prompt
            assert "return <ProductCard />" in user_prompt
            assert "export function ProductCard()" in user_prompt
            yield "The product page renders a card [src/app/(shop)/products/[slug]/page.tsx:2-4]."
            return
        if "What does run do?" in user_prompt:
            assert "return double(4)" in user_prompt
            yield "It calls double with 4 [app.js:2-2]."
            return
        assert "return amount * 2" in user_prompt
        yield "The helper doubles the amount [math.ts:1-3]."


@pytest.mark.asyncio
async def test_mixed_repository_graph_and_evidence_chat(api_client, db_session, offline_embedder, tmp_path):
    root = tmp_path / "mixed"
    git = Repo.init(root, mkdir=True)
    sources = {
        "math.ts": "export function double(amount: number) {\n  return amount * 2\n}\n",
        "app.js": "import { double } from './math.js';\nexport function run() { return double(4); }\n",
        "helpers.py": "def python_helper():\n    return 42\n",
        "package.json": '{"dependencies":{"next":"16","react":"19"}}',
        "src/ProductCard.tsx": "export function ProductCard() { return <article>Product</article> }\n",
        "src/app/(shop)/products/[slug]/page.tsx": (
            "import { ProductCard } from '../../../../ProductCard';\n"
            "export default function ProductPage() {\n  return <ProductCard />\n}\n"
        ),
        "src/app/api/products/route.ts": (
            "export function GET() { return Response.json([]) }\n"
            "export const POST = () => Response.json({saved: true})\n"
        ),
        "src/pages/docs/[[...parts]].tsx": "export default () => <main>Docs</main>\n",
        "src/pages/api/products/index.ts": "export default function handler() { return [] }\n",
        "src/app/forward/route.ts": "export { GET } from '../api/products/route'\n",
        "src/app/_private/page.tsx": "export default function Internal() { return <div /> }\n",
    }
    for name, source in sources.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(source, encoding="utf-8")
    git.index.add(list(sources))
    actor = Actor("CodeAtlas Tests", "tests@example.invalid")
    sha = git.index.commit("Mixed snapshot", author=actor, committer=actor).hexsha
    (root / "app.js").write_text(sources["app.js"].replace("double(4)", "double(5)"), encoding="utf-8")
    git.index.add(["app.js"])
    git.index.commit("Change the input", author=actor, committer=actor)
    settings = Settings(indexes_storage_dir=tmp_path / "indexes")
    repository = await IngestionService(settings).ingest_local_repository(db_session, root)
    path = f"/api/repositories/{repository.id}"
    response = await api_client.get(path + "/workspace", params={"ref": sha})
    assert response.status_code == 200, response.text
    graph = response.json()
    ids = {node["label"]: node["id"] for node in graph["nodes"]}
    assert {"double", "run", "python_helper"} <= ids.keys()
    assert any(edge["type"] == "CALLS" and edge["source"] == ids["run"] and edge["target"] == ids["double"]
               for edge in graph["edges"])
    assert any(edge["type"] == "IMPORTS" and edge["source"] == ids["app.js"] and edge["target"] == ids["math.ts"]
               for edge in graph["edges"])
    assert any(edge["type"] == "RENDERS" and edge["source"] == ids["ProductPage"] and edge["target"] == ids["ProductCard"]
               for edge in graph["edges"])
    route_entries = {(n["route_path"], tuple(n["route_methods"])) for n in graph["nodes"] if n["route_path"]}
    assert route_entries == {
        ("/products/[slug]", ("GET",)), ("/api/products", ("GET",)), ("/api/products", ("POST",)),
        ("/docs/[[...parts]]", ("GET",)), ("/api/products", ()),
        ("/forward", ("GET",)),
    }

    app = api_client._transport.app
    app.dependency_overrides[get_hybrid_search_service] = lambda: HybridSearchService(settings, offline_embedder)
    app.dependency_overrides[get_llm_provider_override] = FixtureAnswer
    response = await api_client.post("/api/chat", json={
        "repository_id": repository.id, "commit_sha": sha, "query": "What does `double` do?",
    })
    assert response.status_code == 200, response.text
    messages = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    citation = next(event["citations"][0] for event in messages if "citations" in event)
    assert (citation["file_path"], citation["status"]) == ("math.ts", "SOURCE_SUPPORTED")

    response = await api_client.post("/api/chat", json={
        "repository_id": repository.id, "commit_sha": sha, "query": "What does run do?",
    })
    assert response.status_code == 200, response.text
    messages = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    citation = next(event["citations"][0] for event in messages if "citations" in event)
    assert (citation["file_path"], citation["status"]) == ("app.js", "SOURCE_SUPPORTED")
    source = await api_client.get(path + "/source", params={"ref": sha, "path": "app.js"})
    assert source.status_code == 200 and "return double(4)" in source.json()["content"]

    response = await api_client.post("/api/chat", json={
        "repository_id": repository.id, "commit_sha": sha, "query": "What renders on GET /products/chair?", "top_k": 1,
    })
    assert response.status_code == 200, response.text
    messages = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    citation = next(event["citations"][0] for event in messages if "citations" in event)
    assert (citation["file_path"], citation["status"]) == (
        "src/app/(shop)/products/[slug]/page.tsx", "SOURCE_SUPPORTED",
    )
