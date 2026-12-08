# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Inferred from the repository: the primary users are Python developers who need to understand unfamiliar code and assess the impact of a change. The workspace also supports architecture review, onboarding, and retrieval evaluation.

## Product Purpose

CodeAtlas helps developers explore and verify a Python codebase at a selected Git revision. A developer can trace dependencies, inspect the underlying source, compare revisions, and use those findings to plan a change or learn a subsystem.

## Positioning

CodeAtlas builds a symbol and dependency graph for each indexed commit. Developers can follow chat citations into the source at that revision, compare graph changes between revisions, and inspect runtime evidence when an artifact matches the selected commit.

## Operating Context

- **Overview** imports public GitHub repositories, streams indexing progress, and shows repository health and architecture summaries.
- **Intelligence** explores a revision's dependency graph and opens symbols and chat citations in a source editor.
- **Time Machine** compares branches, tags, or commit SHAs, including symbol changes, dependency changes, and layer-rule results.
- **Developer Lab** runs change simulations, imports coverage reports, generates onboarding paths, and runs retrieval benchmarks.

## Capabilities and Constraints

- Repository analysis targets Python. The browser workspace uses a FastAPI backend and PostgreSQL in the documented local setup.
- Git references select a commit. Source locations, graph data, and runtime evidence are tied to that commit.
- Chat and architecture summaries require a configured LLM provider. The benchmark can run in retrieval-only mode or with generation enabled.
- Benchmark results distinguish retrieval quality, citation evidence, impact scoring, latency, and provider token usage where reported.

## Brand Commitments

- Use the supplied folded green topographic map as the CodeAtlas website logo. The canonical asset is `frontend/public/codeatlas-logo.png`.

## Evidence on Hand

- `demo-repositories/sample-fastapi-app/` provides a test repository and synthetic coverage fixture for the `phase3-demo` branch.
- `benchmarks/` contains the runner and 35 reviewed questions pinned to commits of ItsDangerous and MarkupSafe.
- `README.md` records the retrieval-only benchmark, its conditions, and the separate coverage integration check.

## Product Principles

- Keep the selected repository and revision visible wherever they determine the result.
- Give developers a path from a graph node, change, or citation to its supporting source.
- Identify which results come from static analysis, runtime evidence, simulation, or model generation.
