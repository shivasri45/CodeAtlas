# Phase 3 | Code Time Machine, Architecture Drift & Runtime Overlay

Apply Alembic revision `0002_runtime_reports` before importing coverage. The migration adds a table for the latest normalized runtime report for each repository and commit.

## Compare commits

Send a JSON request to `POST /api/history/compare`.

~~~json
{
  "repository_id": "<repository-id>",
  "base_ref": "phase3-base",
  "target_ref": "phase3-demo"
}
~~~

Both refs resolve against Git objects already present in the imported repository. Supported refs include `HEAD`, commit SHAs and unambiguous abbreviations, local branches, tags, and branches from `origin`. Use a fully qualified ref to resolve a branch/tag name collision. The API reads commit trees without switching the checkout.

The response includes both resolved SHAs, symbol changes with source spans, dependency additions and removals, structural churn by module, commit messages from each side of the comparison, cache statistics, and analysis latency. Module churn sums structural symbol changes and dependency changes. Formatting changes have their own count. The cache reuses parsed artifacts by blob SHA and rebinds path-dependent metadata when an identical blob moves.

The comparison uses a source hash and a location-independent Python AST hash. Comments and whitespace outside string values can produce `FORMATTING_ONLY`. Literal, signature, decorator, and executable AST changes can produce `MODIFIED`. A rename requires an unambiguous match based on type, signature, and body. When evidence is ambiguous, the comparison reports additions and deletions. If the Python AST cannot parse a recovered Tree-sitter definition, changes to that definition are classified conservatively.

Set `explain` to `true` to request a provider-generated interpretation. The response keeps commit messages under `commit_messages.kind = DOCUMENTED_COMMIT_MESSAGES` after secret redaction. Provider text appears under `explanation.kind = AI_INFERRED`. The provider receives selected structural deltas. An unavailable provider leaves the deterministic comparison available.

## Evaluate architecture rules

Send both commit refs and a list of layer rules to `POST /api/architecture/rules`.

~~~json
{
  "repository_id": "<repository-id>",
  "base_ref": "phase3-base",
  "target_ref": "phase3-demo",
  "rules": [
    {"source_glob": "app/service.py", "forbid_import_glob": "app/phase3_policy.py"}
  ]
}
~~~

Rules apply to this comparison. Globs use repository-relative POSIX paths and accept `**` across path segments. The detector checks statically declared imports, including imports inside functions and conditional blocks. It also reports cycles in the internal import graph, even with an empty rules list. The response reports introduced, resolved, and persisting violations. If either snapshot exceeds the 200-cycle output limit, the response marks the comparison incomplete and omits net drift and any cycle deltas that cannot be established.

## Import runtime evidence

Send raw Cobertura XML to `POST /api/runtime/import?repository_id=<repository-id>&ref=phase3-demo` with `Content-Type: application/xml`. The same endpoint accepts the JSON emitted by `pytest --cov-report=json` under `files`, or trace events under `traces`. For a JSON envelope, omit the query parameters.

~~~json
{
  "repository_id": "<repository-id>",
  "ref": "phase3-demo",
  "artifact_format": "pytest_json",
  "artifact": {
    "files": {
      "app/pricing.py": {"executed_lines": [3, 4, 6], "missing_lines": [8, 16, 17]}
    },
    "traces": [
      {"file_path": "app/pricing.py", "start_line": 10, "end_line": 11}
    ]
  }
}
~~~

JSON test-outcome reports require line-level coverage or trace data to be usable here. Artifacts are read as UTF-8 data with a 5 MiB request limit and a 250,000 line-record limit. XML DTDs and external entities are rejected. Files and line numbers are matched against the selected commit. Unmatched paths and out-of-bounds lines are reported in analytics.

`GET /api/analytics/{repository_id}?ref=phase3-demo` reads the report for that commit. Reimporting replaces the commit's report. The dashboard reports these fields.

- `RUNTIME_CONFIRMED` for observed function-body execution, with innermost ownership for nested functions.
- `STATIC_ONLY_UNCOVERED` for indexed functions without observed body execution. `coverage_status` distinguishes measured misses from unmeasured functions.
- `DYNAMIC_ONLY` for observed line ranges within known files that cannot be attributed to a function body. Line-only artifacts cannot distinguish declaration from execution for one-line function bodies.
- Cyclomatic complexity and production import coupling, observed test coverage gaps, and heuristic dead-code candidates. Unmeasured line coverage has a null percentage.

## Bundled verification fixture

The `phase3-base` and `phase3-formatting` tags and the `phase3-demo` branch illustrate formatting, a rename, a tax-rate change, and an introduced import cycle. The bundled `coverage.xml` is a synthetic line-level fixture for `phase3-demo`. The generator recreates the refs without switching the checkout.

~~~powershell
python demo-repositories/build_phase3_history.py
~~~

Run the targeted suite from the CodeAtlas root.

~~~powershell
python -m pytest -q tests/test_phase3_temporal.py tests/test_phase3_runtime.py
~~~

Measure the demo's cold and warm API comparisons.

~~~powershell
python -m benchmarks.phase3_temporal
~~~

## Implementation files

| Area | Files |
| --- | --- |
| Temporal analysis | [snapshots.py](../backend/temporal/snapshots.py), [diff.py](../backend/temporal/diff.py), [explain.py](../backend/temporal/explain.py), [history.py](../backend/api/history.py) |
| Static analysis and cache | [base.py](../backend/parsers/base.py), [python_parser.py](../backend/parsers/python_parser.py), [python_fingerprints.py](../backend/parsers/python_fingerprints.py), [service.py](../backend/ingestion/service.py) |
| Architecture | [drift.py](../backend/graph/drift.py), [architecture.py](../backend/api/architecture.py) |
| Runtime and persistence | [artifacts.py](../backend/runtime/artifacts.py), [analytics.py](../backend/runtime/analytics.py), [runtime API](../backend/api/runtime.py), [runtime model](../backend/models/runtime.py), [model registration](../backend/models/__init__.py), [migration 0002](../backend/alembic/versions/0002_runtime_reports.py) |
| API wiring | [phase3 schemas](../backend/schemas/phase3.py), [phase3 route helpers](../backend/api/phase3.py), [main.py](../backend/main.py) |
| Verification and docs | [temporal tests](../tests/test_phase3_temporal.py), [runtime tests](../tests/test_phase3_runtime.py), [test fixtures](../tests/conftest.py), [benchmark](../benchmarks/phase3_temporal.py), [demo history generator](../demo-repositories/build_phase3_history.py), [coverage.xml](../demo-repositories/sample-fastapi-app/coverage.xml), [docs index](./README.md) |

## Verification report

### Commands and environment

- The final full regression run finished in 88.96 seconds with **49 passed, 0 failed, 0 skipped** and three SWIG import deprecation warnings.
- `python -m pytest -q --tb=short tests/test_phase3_temporal.py tests/test_phase3_runtime.py` exercised the Phase 3 API, fixture, and edge cases.
- `python -m pytest -q --tb=short` ran the complete regression suite outside the Windows sandbox so the existing Git clone test could start its local shell helper.
- `python -m alembic upgrade 0001_initial_schema` and `python -m alembic upgrade head` verified migration from the existing schema on SQLite and PostgreSQL 16. SQLite also passed `python -m alembic downgrade 0001_initial_schema` followed by another upgrade. `python -m alembic upgrade head --sql` generated the PostgreSQL migration SQL.
- `docker pull postgres:16-alpine` supplied the image for a disposable PostgreSQL database. The final smoke test imported a repository on revision `0001_initial_schema`, applied revision `0002_runtime_reports`, and submitted real loopback HTTP requests to all four routes through Uvicorn. Reimporting the XML report reused its ID and returned the same analytics.
- The timing runs used the same HTTPX ASGI/SQLite protocol before and after refinement. The first run used an inline `python -` command. The reproducible final run used `python -m benchmarks.phase3_temporal`.

### Issues found and corrected

| Finding | Root cause and correction |
| --- | --- |
| Demo production fan-in was 3 instead of 2 | Runtime health was counting imports from the test suite. Production coupling now counts edges between production modules, while the architecture comparison can still inspect test imports. |
| Function declaration hits could look like confirmed calls | Line coverage can report a `def` as executed when the function object is created. Mapping now uses function body lines and assigns nested body hits to the innermost function. |
| Rename similarity could overvalue common syntax | Raw AST dump punctuation and field names inflated similarity for unrelated bodies. The comparison now weights semantic AST tokens and requires a unique match in both directions. Tests cover unrelated bodies, ambiguous matches, and a rename with a signature edit. |
| A directory glob could match a same-named Python file | The extensionless path convenience let `app/service/**` match `app/service.py`. The glob now respects the directory boundary. |
| Module formatting hashes shared the existing stored source hash field | The temporal layer now uses its own comparison hash, preserving the original full-file hash already stored for module symbols. |

### Sample API results

The formatting tag produced exactly one `FORMATTING_ONLY` change and zero structural hotspots. These excerpts come from comparing `phase3-base` with `phase3-demo`.

**`POST /api/history/compare`**

~~~json
{
  "change_counts": {"ADDED": 3, "MODIFIED": 4, "RENAMED": 1, "DELETED": 0, "FORMATTING_ONLY": 0},
  "hotspot_modules": [
    {"module": "app/service.py", "structural_churn": 5, "symbol_changes": 4, "dependency_changes": 1, "formatting_changes": 0}
  ]
}
~~~

The rename was `app.pricing.calculate_discount` to `app.pricing.compute_discount` with similarity `1.0` and `body_changed: false`. Both source spans covered lines 1–12.

**`POST /api/architecture/rules`**

~~~json
{
  "introduced": [
    {"kind": "CYCLE", "cycle": ["app/phase3_policy.py", "app/service.py", "app/phase3_policy.py"]},
    {
      "kind": "FORBIDDEN_IMPORT",
      "source_file": "app/service.py",
      "target_file": "app/phase3_policy.py",
      "rule": {"source_glob": "app/service.py", "forbid_import_glob": "app/phase3_policy.py"}
    }
  ],
  "net_change": 2
}
~~~

**`POST /api/runtime/import` and `GET /api/analytics/{id}`**

~~~json
{
  "runtime_counts": {"RUNTIME_CONFIRMED": 1, "STATIC_ONLY_UNCOVERED": 17, "DYNAMIC_ONLY": 1},
  "health": {
    "coverage": {
      "measured_line_count": 8,
      "executed_line_count": 4,
      "line_coverage_percent": 50.0,
      "unmapped_files": [],
      "out_of_bounds_lines": 0
    }
  }
}
~~~

The `compute_discount` overlay reported lines 3–4 and 6 executed and line 8 missed. The module-level import on line 1 of `app/phase3_policy.py` appeared as a dynamic-only range. The service module reported production fan-in of 2 and fan-out of 4.

### Performance

The Windows demo benchmark reports median elapsed HTTPX request time. Each run included five first comparisons after repository ingestion and ten repeated comparisons.

| Cache state | Initial implementation | Refined implementation | Final AST work |
| --- | ---: | ---: | --- |
| First comparison | 1,526.88 ms | 1,129.75 ms | 3 blob parses and 14 cache hits across 17 file versions |
| Repeated comparison | 1,562.40 ms | 935.62 ms | 0 blob parses and 17 cache hits across 17 file versions |

The refined loader enumerates Git refs once per request and opens a source reader only when a blob is missing from the AST cache. These measurements describe the local sample comparison and include Git and database round trips.

### Verification boundary

Commit message provenance and the separate inference field were verified with a test provider. The live API returned `UNAVAILABLE` for inference with missing provider credentials and still returned the documented commit messages. Live LLM generation remains unverified in this environment. The bundled XML is synthetic, and its line annotations were checked against committed source. Rename and dead-code results are heuristic, and a cycle list above the documented cap is marked incomplete.

### Acceptance checklist

- [x] All four endpoints exercised through real HTTP on PostgreSQL 16.
- [x] Formatting, structural edits, renames, additions, and deletions checked against known commits. Checkout and existing stored module hashes preserved.
- [x] Dependency changes, introduced and resolved rules, cycles, and directory-glob boundaries verified.
- [x] Coverage ranges and deterministic metrics checked against committed source. Empty reports, missing paths, malformed artifacts, traversal paths, DTDs, and oversized requests exercised.
- [x] Cold, warm, moved-blob, and concurrent cache behavior verified. Every warm benchmark comparison performed zero parses.
- [x] Commit messages and AI interpretations checked as distinct fields. The full Phase 1–3 regression suite passed.
