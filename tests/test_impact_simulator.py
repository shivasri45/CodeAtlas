from pathlib import Path
import pytest

from backend.ingestion.service import IngestionService


@pytest.mark.asyncio
async def test_what_if_impact_simulator_all_actions_via_api(api_client, db_session) -> None:
    demo_path = Path(__file__).resolve().parent.parent / "demo-repositories" / "sample-fastapi-app"
    repo = await IngestionService().ingest_local_repository(
        session=db_session,
        local_path=demo_path,
        name="sample-fastapi-app",
    )

    # 1. DELETE_SYMBOL on calculate_discount
    resp = await api_client.post(
        "/api/impact/analyze",
        json={
            "repository_id": repo.id,
            "target_symbol_id": "app.pricing.calculate_discount",
            "action": "DELETE_SYMBOL",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    direct_ids = {s["symbol_id"] for s in data["directly_affected"]}
    transitive_ids = {s["symbol_id"] for s in data["transitively_affected"]}

    assert "app.service.OrderService.create_order" in direct_ids
    assert "tests.test_orders.test_discount_tiers" in direct_ids
    assert "app.routes.create_order_endpoint" in transitive_ids

    endpoint_paths = {ep["path"] for ep in data["impacted_endpoints"]}
    assert "/api/v1/orders" in endpoint_paths

    test_names = {t["name"] for t in data["relevant_tests"]}
    assert "test_discount_tiers" in test_names
    assert "test_create_order_flow" in test_names

    # Verify exact dependency path from endpoint -> OrderService.create_order -> calculate_discount
    endpoint_paths_list = [
        p for p in data["dependency_paths"]
        if p["affected_symbol_id"] == "app.routes.create_order_endpoint"
    ]
    assert len(endpoint_paths_list) == 1
    steps = endpoint_paths_list[0]["steps"]
    assert [(s["from_symbol_id"], s["to_symbol_id"]) for s in steps] == [
        ("app.routes.create_order_endpoint", "app.service.OrderService.create_order"),
        ("app.service.OrderService.create_order", "app.pricing.calculate_discount"),
    ]

    co_files = {c["file_path"] for c in data["co_changed_files"]}
    assert "app/service.py" in co_files
    assert data["risk_level"] in {"HIGH", "CRITICAL"}
    assert any(rf["code"] == "PUBLIC_API_IMPACT" for rf in data["risk_factors"])

    # 2. RENAME_SYMBOL on BaseEntity (inheritance edge)
    rename_resp = await api_client.post(
        "/api/impact/analyze",
        json={
            "repository_id": repo.id,
            "target_symbol_id": "app.models.BaseEntity",
            "action": "RENAME_SYMBOL",
        },
    )
    assert rename_resp.status_code == 200
    rename_direct = {s["symbol_id"] for s in rename_resp.json()["directly_affected"]}
    assert "app.models.Order" in rename_direct

    # 3. MODIFY_PARAMETERS on calculate_discount
    params_resp = await api_client.post(
        "/api/impact/analyze",
        json={
            "repository_id": repo.id,
            "target_symbol_id": "app.pricing.calculate_discount",
            "action": "MODIFY_PARAMETERS",
        },
    )
    assert params_resp.status_code == 200
    assert any(
        s["symbol_id"] == "app.service.OrderService.create_order"
        for s in params_resp.json()["directly_affected"]
    )

    # 4. CHANGE_RETURN_TYPE on apply_tax
    ret_resp = await api_client.post(
        "/api/impact/analyze",
        json={
            "repository_id": repo.id,
            "target_symbol_id": "app.pricing.apply_tax",
            "action": "CHANGE_RETURN_TYPE",
        },
    )
    assert ret_resp.status_code == 200
    ret_data = ret_resp.json()
    assert any(
        s["symbol_id"] == "app.service.OrderService.create_order"
        for s in ret_data["directly_affected"]
    )
    assert any(ep["path"] == "/api/v1/orders" for ep in ret_data["impacted_endpoints"])

    # 5. REMOVE_DEPENDENCY from OrderService.create_order -> calculate_discount
    rem_resp = await api_client.post(
        "/api/impact/analyze",
        json={
            "repository_id": repo.id,
            "target_symbol_id": "app.service.OrderService.create_order",
            "action": "REMOVE_DEPENDENCY",
            "dependency_target_id": "app.pricing.calculate_discount",
        },
    )
    assert rem_resp.status_code == 200
    rem_data = rem_resp.json()
    assert {s["symbol_id"] for s in rem_data["directly_affected"]} == {
        "app.service.OrderService.create_order"
    }
    assert "app.routes.create_order_endpoint" in {
        s["symbol_id"] for s in rem_data["transitively_affected"]
    }

    # 6. Unknown symbol returns 404
    missing_resp = await api_client.post(
        "/api/impact/analyze",
        json={
            "repository_id": repo.id,
            "target_symbol_id": "app.nonexistent.symbol",
            "action": "DELETE_SYMBOL",
        },
    )
    assert missing_resp.status_code == 404
