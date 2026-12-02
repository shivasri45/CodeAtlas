# Part 5: Demo Repository & Verification Suite

## Sample Repository
Located in [`demo-repositories/sample-fastapi-app`](../demo-repositories/sample-fastapi-app):
- `app/models.py`: Class inheritance (`Order(BaseEntity)`).
- `app/pricing.py`: Multi-branch business functions (`calculate_discount`, `apply_tax`) for cyclomatic complexity and impact propagation.
- `app/repository.py`: Persistence abstraction (`OrderRepository`).
- `app/service.py`: Typed dependency resolution (`OrderService`) and dynamic/untyped calls (`dispatch_notification` using `notifier.send` and `getattr`).
- `app/routes.py` & `app/main.py`: FastAPI `APIRouter(prefix="/api/v1")` endpoints.
- `tests/test_orders.py`: Unit tests producing `TESTS` edges.
- Initialized with a 3-commit Git history including historical co-changes between `app/pricing.py` and `app/service.py`.

## Pytest Verification Suite
- [`tests/test_security_and_ingestion.py`](../tests/test_security_and_ingestion.py): URL/SSRF validation, Git ref injection checks, `.env`/secret/binary/ignored-dir filtering, secret redaction, size limits, Git commit & `CO_CHANGED` extraction, `FileBlobCache` hits, `POST /api/repositories/import`, and `GET /api/repositories/{id}/status` SSE stream.
- [`tests/test_ast_and_graph.py`](../tests/test_ast_and_graph.py): Tree-sitter symbol/line/complexity/route extraction and two-pass `RESOLVED` vs `DYNAMIC_UNCERTAIN` call resolution.
- [`tests/test_impact_simulator.py`](../tests/test_impact_simulator.py): End-to-end `POST /api/impact/analyze` tests covering all 5 simulated actions, exact reverse-BFS dependency paths, impacted endpoints, relevant tests, co-changed files, and explainable risk factors.
