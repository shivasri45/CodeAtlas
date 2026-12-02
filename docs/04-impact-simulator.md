# Part 4: What-If Change Impact Simulator

## API Endpoint
Implemented in [`backend/api/impact.py`](../backend/api/impact.py):
- `POST /api/impact/analyze`: Accepts `repository_id`, `target_symbol_id`, `action`, optional `commit_sha`, optional `dependency_target_id`, and `max_depth`.

## Supported Simulation Actions
Implemented in [`ImpactSimulator`](../backend/impact/simulator.py):
- `DELETE_SYMBOL`: Reverse-BFS over `CALLS`, `IMPORTS`, and `INHERITS` (including contained members when deleting a class, module, or file).
- `RENAME_SYMBOL`: Reverse-BFS over `CALLS`, `IMPORTS`, and `INHERITS`.
- `MODIFY_PARAMETERS`: Reverse-BFS over `CALLS` and `INHERITS`.
- `CHANGE_RETURN_TYPE`: Reverse-BFS over `CALLS`.
- `REMOVE_DEPENDENCY`: Evaluates removing `target_symbol_id -> dependency_target_id` (or removing `target_symbol_id` itself) and propagates impact to upstream callers.

## Deterministic Outputs
- `directly_affected`: Depth-1 dependents with symbol location, edge types, and resolution statuses.
- `transitively_affected`: Depth >= 2 dependents along dependency paths.
- `impacted_endpoints`: FastAPI/Flask endpoints exposed on affected handlers.
- `relevant_tests`: Tests linked via `TESTS` edges or discovered along the traversal.
- `dependency_paths`: Exact step-by-step edge paths from each affected symbol back to the target.
- `co_changed_files`: Historical `CO_CHANGED` file pairs with co-change counts, Jaccard scores, and sample commits.
- `risk_level` & `risk_factors`: Rule-based explainable factors backed by exact observed counts (no fabricated percentages).
