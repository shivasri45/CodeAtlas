from collections import deque
import networkx as nx
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.repository import CodeEdge, CodeSymbol, CommitSnapshot
from backend.schemas.impact import (
    AffectedSymbolInfo,
    CoChangedFileInfo,
    DependencyPath,
    ImpactAction,
    ImpactAnalyzeResponse,
    ImpactedEndpoint,
    PathStep,
    RelevantTestInfo,
    RiskFactor,
)

ACTION_REVERSE_EDGE_TYPES: dict[str, set[str]] = {
    "DELETE_SYMBOL": {"CALLS", "IMPORTS", "INHERITS"},
    "RENAME_SYMBOL": {"CALLS", "IMPORTS", "INHERITS"},
    "MODIFY_PARAMETERS": {"CALLS", "INHERITS"},
    "CHANGE_RETURN_TYPE": {"CALLS"},
    "REMOVE_DEPENDENCY": {"CALLS", "IMPORTS", "INHERITS"},
}


class SymbolNotFoundError(ValueError):
    pass


def build_nx_graph_from_rows(
    symbols: list[CodeSymbol],
    edges: list[CodeEdge],
) -> tuple[nx.MultiDiGraph, dict[str, dict]]:
    graph = nx.MultiDiGraph()
    symbol_map: dict[str, dict] = {}
    for s in symbols:
        attrs = {
            "symbol_id": s.symbol_id,
            "name": s.name,
            "qualified_name": s.qualified_name,
            "symbol_type": s.symbol_type,
            "file_path": s.file_path,
            "start_line": s.start_line,
            "end_line": s.end_line,
            "route_metadata": s.route_metadata,
            "cyclomatic_complexity": s.cyclomatic_complexity,
            "is_test": s.is_test,
        }
        symbol_map[s.symbol_id] = attrs
        graph.add_node(s.symbol_id, **attrs)

    for e in edges:
        if not graph.has_node(e.source_symbol_id):
            graph.add_node(e.source_symbol_id, symbol_type="EXTERNAL", name=e.source_symbol_id.split(".")[-1])
        if not graph.has_node(e.target_symbol_id):
            graph.add_node(e.target_symbol_id, symbol_type="EXTERNAL", name=e.target_symbol_id.split(".")[-1])
        graph.add_edge(
            e.source_symbol_id,
            e.target_symbol_id,
            edge_type=e.edge_type,
            resolution_status=e.resolution_status,
            weight=e.weight,
            metadata=e.metadata_json or {},
        )
    return graph, symbol_map


class ImpactSimulator:
    async def analyze_from_db(
        self,
        session: AsyncSession,
        repository_id: str,
        target_symbol_id: str,
        action: ImpactAction,
        commit_sha: str | None = None,
        dependency_target_id: str | None = None,
        max_depth: int = 6,
    ) -> ImpactAnalyzeResponse:
        resolved_commit = commit_sha
        if not resolved_commit:
            commit_stmt = (
                select(CommitSnapshot.commit_sha)
                .where(CommitSnapshot.repository_id == repository_id, CommitSnapshot.is_indexed.is_(True))
                .order_by(desc(CommitSnapshot.committed_at), desc(CommitSnapshot.created_at))
                .limit(1)
            )
            resolved_commit = (await session.execute(commit_stmt)).scalar_one_or_none()
            if not resolved_commit:
                sym_commit_stmt = (
                    select(CodeSymbol.commit_sha)
                    .where(CodeSymbol.repository_id == repository_id)
                    .limit(1)
                )
                resolved_commit = (await session.execute(sym_commit_stmt)).scalar_one_or_none()

        if not resolved_commit:
            raise SymbolNotFoundError(f"No indexed commit found for repository {repository_id}")

        sym_rows = (
            await session.execute(
                select(CodeSymbol).where(
                    CodeSymbol.repository_id == repository_id,
                    CodeSymbol.commit_sha == resolved_commit,
                )
            )
        ).scalars().all()

        edge_rows = (
            await session.execute(
                select(CodeEdge).where(
                    CodeEdge.repository_id == repository_id,
                    CodeEdge.commit_sha == resolved_commit,
                )
            )
        ).scalars().all()

        graph, symbol_map = build_nx_graph_from_rows(list(sym_rows), list(edge_rows))
        return self.analyze_graph(
            graph=graph,
            symbol_map=symbol_map,
            repository_id=repository_id,
            commit_sha=resolved_commit,
            target_symbol_id=target_symbol_id,
            action=action,
            dependency_target_id=dependency_target_id,
            max_depth=max_depth,
        )

    def analyze_graph(
        self,
        graph: nx.MultiDiGraph,
        symbol_map: dict[str, dict],
        repository_id: str,
        commit_sha: str,
        target_symbol_id: str,
        action: ImpactAction,
        dependency_target_id: str | None = None,
        max_depth: int = 6,
    ) -> ImpactAnalyzeResponse:
        if not graph.has_node(target_symbol_id):
            raise SymbolNotFoundError(f"Symbol '{target_symbol_id}' not found in graph")

        allowed_edge_types = ACTION_REVERSE_EDGE_TYPES[action]
        seed_nodes: set[str] = {target_symbol_id}

        # For deleting/renaming/removing a container symbol (CLASS/MODULE/FILE), include contained definitions
        target_attrs = symbol_map.get(target_symbol_id) or dict(graph.nodes[target_symbol_id])
        if action in {"DELETE_SYMBOL", "RENAME_SYMBOL", "REMOVE_DEPENDENCY"} and target_attrs.get("symbol_type") in {
            "FILE",
            "MODULE",
            "CLASS",
        }:
            seed_nodes.update(self._collect_contained_symbols(graph, target_symbol_id))

        # When REMOVE_DEPENDENCY specifies dependency_target_id, target_symbol_id itself loses that dependency
        # and reverse-BFS propagates from target_symbol_id to callers of target_symbol_id.
        directly_affected_map: dict[str, AffectedSymbolInfo] = {}
        transitively_affected_map: dict[str, AffectedSymbolInfo] = {}
        dependency_paths: list[DependencyPath] = []
        dynamic_edge_count = 0

        if action == "REMOVE_DEPENDENCY" and dependency_target_id:
            matching_removed_edges = []
            if graph.has_edge(target_symbol_id, dependency_target_id):
                for edge_data in graph.get_edge_data(target_symbol_id, dependency_target_id).values():
                    if edge_data.get("edge_type") in allowed_edge_types:
                        matching_removed_edges.append(edge_data)
            edge_types_used = sorted({e.get("edge_type", "CALLS") for e in matching_removed_edges}) or ["CALLS"]
            res_statuses = sorted({e.get("resolution_status", "RESOLVED") for e in matching_removed_edges}) or ["RESOLVED"]
            directly_affected_map[target_symbol_id] = self._make_affected_info(
                target_symbol_id,
                symbol_map,
                graph,
                depth=1,
                edge_types=edge_types_used,
                resolution_statuses=res_statuses,
            )
            dependency_paths.append(
                DependencyPath(
                    affected_symbol_id=target_symbol_id,
                    target_symbol_id=dependency_target_id,
                    depth=1,
                    steps=[
                        PathStep(
                            from_symbol_id=target_symbol_id,
                            to_symbol_id=dependency_target_id,
                            edge_type=edge_types_used[0],
                            resolution_status=res_statuses[0],
                        )
                    ],
                )
            )
            if "DYNAMIC_UNCERTAIN" in res_statuses:
                dynamic_edge_count += 1
            bfs_seeds = {target_symbol_id}
            start_depth = 1
        else:
            bfs_seeds = seed_nodes
            start_depth = 0

        visited_depth: dict[str, int] = {s: start_depth for s in bfs_seeds}
        parent_step: dict[str, PathStep] = {}
        queue: deque[tuple[str, int]] = deque((s, start_depth) for s in sorted(bfs_seeds))

        while queue:
            current_node, depth = queue.popleft()
            if depth >= max_depth + start_depth:
                continue

            for pred in sorted(graph.predecessors(current_node)):
                edge_dict = graph.get_edge_data(pred, current_node) or {}
                relevant_edges = [
                    data for data in edge_dict.values() if data.get("edge_type") in allowed_edge_types
                ]
                if not relevant_edges:
                    continue

                pred_attrs = symbol_map.get(pred) or dict(graph.nodes[pred])
                if pred_attrs.get("symbol_type") == "FILE":
                    continue

                next_depth = depth + 1
                edge_types_used = sorted({d.get("edge_type", "CALLS") for d in relevant_edges})
                res_statuses = sorted({d.get("resolution_status", "RESOLVED") for d in relevant_edges})
                if "DYNAMIC_UNCERTAIN" in res_statuses:
                    dynamic_edge_count += 1

                if pred not in visited_depth:
                    visited_depth[pred] = next_depth
                    parent_step[pred] = PathStep(
                        from_symbol_id=pred,
                        to_symbol_id=current_node,
                        edge_type=edge_types_used[0],
                        resolution_status=res_statuses[0],
                    )
                    queue.append((pred, next_depth))

                    info = self._make_affected_info(
                        pred,
                        symbol_map,
                        graph,
                        depth=next_depth,
                        edge_types=edge_types_used,
                        resolution_statuses=res_statuses,
                    )
                    if next_depth == 1:
                        directly_affected_map[pred] = info
                    else:
                        transitively_affected_map[pred] = info

                    steps = self._reconstruct_path(pred, bfs_seeds, parent_step)
                    if action == "REMOVE_DEPENDENCY" and dependency_target_id:
                        steps.append(
                            PathStep(
                                from_symbol_id=target_symbol_id,
                                to_symbol_id=dependency_target_id,
                                edge_type="CALLS",
                                resolution_status="RESOLVED",
                            )
                        )
                    dependency_paths.append(
                        DependencyPath(
                            affected_symbol_id=pred,
                            target_symbol_id=dependency_target_id or target_symbol_id,
                            depth=len(steps),
                            steps=steps,
                        )
                    )

        impacted_endpoints = self._collect_impacted_endpoints(
            target_symbol_id=target_symbol_id,
            start_depth=start_depth,
            directly_affected=directly_affected_map,
            transitively_affected=transitively_affected_map,
            symbol_map=symbol_map,
            graph=graph,
        )

        affected_scope = set(seed_nodes) | set(directly_affected_map) | set(transitively_affected_map)
        relevant_tests = self._collect_relevant_tests(graph, symbol_map, affected_scope)
        co_changed_files = self._collect_co_changed_files(graph, symbol_map, affected_scope)

        directly_list = sorted(directly_affected_map.values(), key=lambda x: (x.depth, x.symbol_id))
        transitively_list = sorted(transitively_affected_map.values(), key=lambda x: (x.depth, x.symbol_id))
        paths_sorted = sorted(dependency_paths, key=lambda x: (x.depth, x.affected_symbol_id))

        risk_level, risk_factors = self._compute_risk_factors(
            target_attrs=target_attrs,
            directly_affected=directly_list,
            transitively_affected=transitively_list,
            impacted_endpoints=impacted_endpoints,
            relevant_tests=relevant_tests,
            co_changed_files=co_changed_files,
            dynamic_edge_count=dynamic_edge_count,
        )

        return ImpactAnalyzeResponse(
            repository_id=repository_id,
            commit_sha=commit_sha,
            target_symbol_id=target_symbol_id,
            action=action,
            dependency_target_id=dependency_target_id,
            risk_level=risk_level,
            directly_affected=directly_list,
            transitively_affected=transitively_list,
            impacted_endpoints=impacted_endpoints,
            relevant_tests=relevant_tests,
            dependency_paths=paths_sorted,
            co_changed_files=co_changed_files,
            risk_factors=risk_factors,
        )

    def _collect_contained_symbols(self, graph: nx.MultiDiGraph, root_id: str) -> set[str]:
        contained: set[str] = set()
        queue = deque([root_id])
        while queue:
            curr = queue.popleft()
            for succ in graph.successors(curr):
                edge_dict = graph.get_edge_data(curr, succ) or {}
                if any(d.get("edge_type") == "CONTAINS" for d in edge_dict.values()):
                    if succ not in contained:
                        contained.add(succ)
                        queue.append(succ)
        return contained

    def _reconstruct_path(
        self,
        start_node: str,
        seed_nodes: set[str],
        parent_step: dict[str, PathStep],
    ) -> list[PathStep]:
        steps: list[PathStep] = []
        curr = start_node
        guard = 0
        while curr not in seed_nodes and curr in parent_step and guard < 64:
            step = parent_step[curr]
            steps.append(step)
            curr = step.to_symbol_id
            guard += 1
        return steps

    def _make_affected_info(
        self,
        symbol_id: str,
        symbol_map: dict[str, dict],
        graph: nx.MultiDiGraph,
        depth: int,
        edge_types: list[str],
        resolution_statuses: list[str],
    ) -> AffectedSymbolInfo:
        attrs = symbol_map.get(symbol_id) or dict(graph.nodes[symbol_id])
        return AffectedSymbolInfo(
            symbol_id=symbol_id,
            name=attrs.get("name", symbol_id.split(".")[-1]),
            symbol_type=attrs.get("symbol_type", "UNKNOWN"),
            file_path=attrs.get("file_path"),
            start_line=attrs.get("start_line"),
            end_line=attrs.get("end_line"),
            depth=depth,
            edge_types=edge_types,
            resolution_statuses=resolution_statuses,
        )

    def _collect_impacted_endpoints(
        self,
        target_symbol_id: str,
        start_depth: int,
        directly_affected: dict[str, AffectedSymbolInfo],
        transitively_affected: dict[str, AffectedSymbolInfo],
        symbol_map: dict[str, dict],
        graph: nx.MultiDiGraph,
    ) -> list[ImpactedEndpoint]:
        endpoints: list[ImpactedEndpoint] = []
        candidates: list[tuple[str, int]] = []
        if start_depth == 0:
            candidates.append((target_symbol_id, 0))
        for sid, info in directly_affected.items():
            candidates.append((sid, info.depth))
        for sid, info in transitively_affected.items():
            candidates.append((sid, info.depth))

        seen: set[str] = set()
        for sid, depth in candidates:
            if sid in seen:
                continue
            attrs = symbol_map.get(sid) or dict(graph.nodes[sid])
            route = attrs.get("route_metadata")
            if not route:
                continue
            seen.add(sid)
            endpoints.append(
                ImpactedEndpoint(
                    symbol_id=sid,
                    file_path=attrs.get("file_path"),
                    start_line=attrs.get("start_line"),
                    end_line=attrs.get("end_line"),
                    framework=route.get("framework"),
                    methods=route.get("methods", []),
                    path=route.get("path", "/"),
                    depth=depth,
                )
            )
        endpoints.sort(key=lambda e: (e.depth, e.path, e.symbol_id))
        return endpoints

    def _collect_relevant_tests(
        self,
        graph: nx.MultiDiGraph,
        symbol_map: dict[str, dict],
        affected_scope: set[str],
    ) -> list[RelevantTestInfo]:
        tests_map: dict[tuple[str, str], RelevantTestInfo] = {}
        for sid in sorted(affected_scope):
            attrs = symbol_map.get(sid) or dict(graph.nodes[sid])
            if attrs.get("is_test"):
                tests_map[(sid, sid)] = RelevantTestInfo(
                    symbol_id=sid,
                    name=attrs.get("name", sid.split(".")[-1]),
                    file_path=attrs.get("file_path"),
                    start_line=attrs.get("start_line"),
                    end_line=attrs.get("end_line"),
                    link_type="DIRECT_CALL_TRAVERSAL",
                    tested_symbol_id=sid,
                )
            for pred in graph.predecessors(sid):
                edge_dict = graph.get_edge_data(pred, sid) or {}
                for data in edge_dict.values():
                    if data.get("edge_type") == "TESTS":
                        t_attrs = symbol_map.get(pred) or dict(graph.nodes[pred])
                        tests_map[(pred, sid)] = RelevantTestInfo(
                            symbol_id=pred,
                            name=t_attrs.get("name", pred.split(".")[-1]),
                            file_path=t_attrs.get("file_path"),
                            start_line=t_attrs.get("start_line"),
                            end_line=t_attrs.get("end_line"),
                            link_type="TESTS_EDGE",
                            tested_symbol_id=sid,
                        )
        return sorted(tests_map.values(), key=lambda t: (t.symbol_id, t.tested_symbol_id))

    def _collect_co_changed_files(
        self,
        graph: nx.MultiDiGraph,
        symbol_map: dict[str, dict],
        affected_scope: set[str],
    ) -> list[CoChangedFileInfo]:
        affected_files: set[str] = set()
        for sid in affected_scope:
            attrs = symbol_map.get(sid) or dict(graph.nodes[sid])
            fpath = attrs.get("file_path")
            if fpath:
                affected_files.add(fpath)

        co_changed_map: dict[tuple[str, str], CoChangedFileInfo] = {}
        for fpath in sorted(affected_files):
            file_node = f"file:{fpath}"
            if not graph.has_node(file_node):
                continue
            for succ in graph.successors(file_node):
                edge_dict = graph.get_edge_data(file_node, succ) or {}
                for data in edge_dict.values():
                    if data.get("edge_type") != "CO_CHANGED":
                        continue
                    other_file = succ.removeprefix("file:")
                    if other_file == fpath:
                        continue
                    meta = data.get("metadata") or {}
                    co_changed_map[(other_file, fpath)] = CoChangedFileInfo(
                        file_path=other_file,
                        related_to_file=fpath,
                        co_change_count=int(meta.get("co_change_count", data.get("weight", 1))),
                        jaccard_score=float(meta.get("jaccard_score", 0.0)),
                        sample_commits=list(meta.get("sample_commits", [])),
                    )
        return sorted(
            co_changed_map.values(),
            key=lambda c: (-c.co_change_count, -c.jaccard_score, c.file_path),
        )

    def _compute_risk_factors(
        self,
        target_attrs: dict,
        directly_affected: list[AffectedSymbolInfo],
        transitively_affected: list[AffectedSymbolInfo],
        impacted_endpoints: list[ImpactedEndpoint],
        relevant_tests: list[RelevantTestInfo],
        co_changed_files: list[CoChangedFileInfo],
        dynamic_edge_count: int,
    ) -> tuple[str, list[RiskFactor]]:
        factors: list[RiskFactor] = []

        if impacted_endpoints:
            endpoint_paths = ", ".join(
                f"{'/'.join(ep.methods)} {ep.path}" for ep in impacted_endpoints[:5]
            )
            factors.append(
                RiskFactor(
                    code="PUBLIC_API_IMPACT",
                    severity="HIGH",
                    description=f"Impacts {len(impacted_endpoints)} API endpoint(s): {endpoint_paths}",
                    evidence_count=len(impacted_endpoints),
                )
            )

        if directly_affected:
            direct_files = {a.file_path for a in directly_affected if a.file_path}
            sev = "HIGH" if len(directly_affected) >= 5 else "MEDIUM"
            factors.append(
                RiskFactor(
                    code="DIRECT_DEPENDENTS",
                    severity=sev,
                    description=(
                        f"{len(directly_affected)} directly affected symbol(s) across "
                        f"{len(direct_files)} file(s)"
                    ),
                    evidence_count=len(directly_affected),
                )
            )

        if transitively_affected:
            max_depth = max(a.depth for a in transitively_affected)
            sev = "HIGH" if len(transitively_affected) >= 8 else "MEDIUM"
            factors.append(
                RiskFactor(
                    code="TRANSITIVE_BLAST_RADIUS",
                    severity=sev,
                    description=(
                        f"{len(transitively_affected)} transitively affected symbol(s) "
                        f"reaching depth {max_depth}"
                    ),
                    evidence_count=len(transitively_affected),
                )
            )

        if not relevant_tests:
            factors.append(
                RiskFactor(
                    code="NO_TESTS_DETECTED",
                    severity="MEDIUM",
                    description="No TESTS edges or test_* callers found covering affected symbols",
                    evidence_count=0,
                )
            )

        complexity = int(target_attrs.get("cyclomatic_complexity") or 1)
        if complexity >= 5:
            factors.append(
                RiskFactor(
                    code="HIGH_CYCLOMATIC_COMPLEXITY",
                    severity="MEDIUM" if complexity < 10 else "HIGH",
                    description=f"Target symbol has cyclomatic complexity of {complexity}",
                    evidence_count=complexity,
                )
            )

        if dynamic_edge_count > 0:
            factors.append(
                RiskFactor(
                    code="DYNAMIC_UNCERTAIN_CALLS",
                    severity="MEDIUM",
                    description=(
                        f"Encountered {dynamic_edge_count} DYNAMIC_UNCERTAIN edge(s) along dependency paths"
                    ),
                    evidence_count=dynamic_edge_count,
                )
            )

        if co_changed_files:
            max_co = max(c.co_change_count for c in co_changed_files)
            factors.append(
                RiskFactor(
                    code="HISTORICAL_CO_CHANGE",
                    severity="MEDIUM" if max_co >= 3 else "LOW",
                    description=(
                        f"{len(co_changed_files)} co-changed file relationship(s) in Git history "
                        f"(max co-change count: {max_co})"
                    ),
                    evidence_count=max_co,
                )
            )

        if impacted_endpoints and not relevant_tests:
            risk_level = "CRITICAL"
        elif impacted_endpoints or len(directly_affected) >= 5 or len(transitively_affected) >= 8:
            risk_level = "HIGH"
        elif directly_affected or transitively_affected or co_changed_files:
            risk_level = "MEDIUM"
        else:
            risk_level = "LOW"

        return risk_level, factors
