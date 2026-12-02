# Part 3: Tree-sitter Python AST Extractor & Two-Pass Graph Builder

## Language Parser Interface (`backend/parsers/`)
- [`BaseLanguageParser`](../backend/parsers/base.py) defines the extensible contract (`language`, `file_extensions`, `parse_file`) returning [`ParsedFileResult`](../backend/parsers/base.py).
- [`ParserRegistry`](../backend/parsers/base.py) dispatches files by language or file extension.
- [`PythonTreeSitterParser`](../backend/parsers/python_parser.py) uses `tree-sitter` and `tree-sitter-python` to extract:
  - `FILE` and `MODULE` symbols with exact `1`-based `start_line` / `end_line`.
  - `CLASS` symbols with base classes, decorators, docstrings, and `self.<attr>` types inferred from `__init__`.
  - `FUNCTION` and `METHOD` symbols with typed/default/splat parameters, return annotations, async flag, docstrings, and deterministic McCabe cyclomatic complexity.
  - FastAPI (`@app.get`, `@router.post`, `APIRouter(prefix=...)`) and Flask (`@app.route(..., methods=[...])`, `Blueprint(..., url_prefix=...)`) endpoint metadata.
  - Test detection (`test_*` functions/methods) and call sites (`CallSiteInfo`).

## Two-Pass Graph Resolution (`backend/graph/`)
Implemented in [`TwoPassGraphBuilder`](../backend/graph/builder.py):
1. **Pass 1 (Indexing & Structure):** Registers all fully qualified symbol IDs (`pkg.module.Class.method`), resolves relative and aliased imports, and builds `CONTAINS`, `DEFINES`, `IMPORTS`, and `INHERITS` edges.
2. **Pass 2 (Call & Test Resolution):** Resolves calls via enclosing class MRO (`self`, `cls`, `super()`), typed parameters/local variables, and imported aliases.
   - Resolved internal calls are labeled `RESOLVED`.
   - Dynamic constructs (`getattr`, subscripted calls) or untyped receivers are labeled `DYNAMIC_UNCERTAIN` with candidate metadata.
   - Test functions calling resolved code symbols produce `TESTS` edges.
   - Git co-change pairs produce `CO_CHANGED` edges (`HISTORICAL`).
