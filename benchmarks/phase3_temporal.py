"""Measure cold and warm temporal comparisons through the FastAPI routes."""

import asyncio
import json
import statistics
from pathlib import Path
from time import perf_counter

from httpx import ASGITransport, AsyncClient
from backend.core.database import Base, create_engine_and_sessionmaker, get_db
from backend.ingestion.service import IngestionService
from backend.main import create_app

async def main():
    demo = Path("demo-repositories/sample-fastapi-app")
    cold, warm = [], []
    for _ in range(5):
        engine, factory = create_engine_and_sessionmaker("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with factory() as session:
            repository_id = (await IngestionService().ingest_local_repository(session, demo)).id

        async def session_override():
            async with factory() as session:
                yield session

        app = create_app()
        app.dependency_overrides[get_db] = session_override
        refs = {"repository_id": repository_id, "base_ref": "phase3-base", "target_ref": "phase3-demo"}
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://codeatlas") as client:
            for pass_index in range(3):
                start = perf_counter()
                response = await client.post("/api/history/compare", json=refs)
                latency = round((perf_counter() - start) * 1000, 2)
                response.raise_for_status()
                history = response.json()
                values = cold if pass_index == 0 else warm
                values.append({"elapsed_ms": latency, "server_ms": history["analysis_latency_ms"], **history["cache"]})
            architecture = (await client.post("/api/architecture/rules", json={
                **refs, "rules": [{"source_glob": "app/service.py", "forbid_import_glob": "app/phase3_policy.py"}],
            })).json()
            runtime_response = await client.post("/api/runtime/import",
                params={"repository_id": repository_id, "ref": "phase3-demo"},
                headers={"content-type": "application/xml"}, content=(demo / "coverage.xml").read_bytes(),
            )
            runtime_response.raise_for_status()
            runtime = runtime_response.json()
            report = await client.get(f"/api/analytics/{repository_id}", params={"ref": "phase3-demo"})
            assert report.json() == runtime
        await engine.dispose()
    print(json.dumps({
        "cold_runs": cold, "warm_runs": warm,
        "cold_median_ms": round(statistics.median(run["elapsed_ms"] for run in cold), 2),
        "warm_median_ms": round(statistics.median(run["elapsed_ms"] for run in warm), 2),
        "history": {"base_sha": history["base_sha"], "target_sha": history["target_sha"],
                    "counts": history["change_counts"], "hotspot": history["hotspot_modules"][0],
                    "rename": next(change for change in history["changes"] if change["category"] == "RENAMED")},
        "architecture": {"introduced": architecture["introduced"], "net_change": architecture["net_change"]},
        "runtime": {"counts": runtime["runtime_counts"], "coverage": runtime["health"]["coverage"],
                    "service_coupling": next(row for row in runtime["health"]["coupling"] if row["module"] == "app/service.py"),
                    "dynamic": runtime["dynamic_only"],
                    "discount": next(row for row in runtime["symbols"] if row["symbol_id"] == "app.pricing.compute_discount")},
    }, indent=2))

if __name__ == "__main__":
    asyncio.run(main())
