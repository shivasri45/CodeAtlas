from pathlib import Path
from backend.graph import TwoPassGraphBuilder
from backend.parsers import PythonTreeSitterParser


def test_python_treesitter_parser_extracts_symbols_routes_complexity_and_lines() -> None:
    sample_code = '''from flask import Blueprint

bp = Blueprint("items", __name__, url_prefix="/v2")

class ItemBase:
    pass

class ItemHandler(ItemBase):
    """Handles item requests."""

    @bp.route("/items", methods=["GET", "POST"])
    async def list_items(self, limit: int = 10, *args, **kwargs) -> list[str]:
        if limit <= 0:
            return []
        elif limit > 100:
            return ["capped"]
        for i in range(limit):
            if i % 2 == 0 and i > 0:
                continue
        return ["ok"]

def test_list_items() -> None:
    assert True
'''
    parser = PythonTreeSitterParser()
    parsed = parser.parse_file("pkg/handlers.py", sample_code)

    by_id = {s.symbol_id: s for s in parsed.symbols}
    assert "file:pkg/handlers.py" in by_id
    assert "pkg.handlers" in by_id
    assert "pkg.handlers.ItemHandler" in by_id
    assert "pkg.handlers.ItemHandler.list_items" in by_id
    assert "pkg.handlers.test_list_items" in by_id

    cls_sym = by_id["pkg.handlers.ItemHandler"]
    assert cls_sym.base_classes == ["ItemBase"]
    assert cls_sym.docstring == "Handles item requests."

    method_sym = by_id["pkg.handlers.ItemHandler.list_items"]
    assert method_sym.symbol_type == "METHOD"
    assert method_sym.is_async is True
    assert method_sym.return_type == "list[str]"
    assert [p.name for p in method_sym.parameters] == ["self", "limit", "*args", "**kwargs"]
    assert method_sym.start_line == 11
    assert method_sym.end_line == 20
    # 1 base + if + elif + for + if + and = 6
    assert method_sym.cyclomatic_complexity == 6
    assert method_sym.route_metadata == {
        "framework": "flask",
        "methods": ["GET", "POST"],
        "path": "/v2/items",
        "router": "bp",
    }

    test_sym = by_id["pkg.handlers.test_list_items"]
    assert test_sym.is_test is True


def test_two_pass_graph_resolution_resolved_vs_dynamic_uncertain() -> None:
    demo_dir = Path(__file__).resolve().parent.parent / "demo-repositories" / "sample-fastapi-app"
    parser = PythonTreeSitterParser()
    parsed_files = []
    for py_file in sorted(demo_dir.rglob("*.py")):
        rel = py_file.relative_to(demo_dir).as_posix()
        parsed_files.append(parser.parse_file(rel, py_file.read_text(encoding="utf-8")))

    built = TwoPassGraphBuilder().build(parsed_files)

    edge_tuples = {
        (e.source_symbol_id, e.target_symbol_id, e.edge_type, e.resolution_status)
        for e in built.edges
    }

    # CONTAINS, DEFINES, IMPORTS, INHERITS
    assert ("file:app/models.py", "app.models", "CONTAINS", "RESOLVED") in edge_tuples
    assert ("app.models", "app.models.Order", "DEFINES", "RESOLVED") in edge_tuples
    assert ("app.models.Order", "app.models.BaseEntity", "INHERITS", "RESOLVED") in edge_tuples
    assert ("app.service", "app.pricing.calculate_discount", "IMPORTS", "RESOLVED") in edge_tuples

    # RESOLVED CALLS
    assert (
        "app.routes.create_order_endpoint",
        "app.service.OrderService.create_order",
        "CALLS",
        "RESOLVED",
    ) in edge_tuples
    assert (
        "app.service.OrderService.create_order",
        "app.pricing.calculate_discount",
        "CALLS",
        "RESOLVED",
    ) in edge_tuples
    assert (
        "app.service.OrderService.create_order",
        "app.repository.OrderRepository.save_order",
        "CALLS",
        "RESOLVED",
    ) in edge_tuples

    # DYNAMIC_UNCERTAIN CALLS
    dynamic_calls = [
        e for e in built.edges
        if e.source_symbol_id == "app.service.dispatch_notification"
        and e.edge_type == "CALLS"
        and e.resolution_status == "DYNAMIC_UNCERTAIN"
    ]
    assert len(dynamic_calls) >= 2
    assert any("notifier.send" in e.target_symbol_id for e in dynamic_calls)
    assert any("getattr" in e.target_symbol_id for e in dynamic_calls)

    # TESTS edges
    assert (
        "tests.test_orders.test_discount_tiers",
        "app.pricing.calculate_discount",
        "TESTS",
        "RESOLVED",
    ) in edge_tuples
    assert (
        "tests.test_orders.test_create_order_flow",
        "app.service.OrderService.create_order",
        "TESTS",
        "RESOLVED",
    ) in edge_tuples
