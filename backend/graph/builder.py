from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
import networkx as nx
from backend.parsers.base import ImportInfo, ParsedFileResult, ParsedSymbol

if TYPE_CHECKING:
    from backend.ingestion.git_extractor import CoChangeEdgeData

PYTHON_BUILTINS = frozenset({
    "abs", "all", "any", "ascii", "bin", "bool", "breakpoint", "bytearray", "bytes",
    "callable", "chr", "classmethod", "compile", "complex", "delattr", "dict", "dir",
    "divmod", "enumerate", "filter", "float", "format", "frozenset", "globals",
    "hasattr", "hash", "help", "hex", "id", "input", "int", "isinstance", "issubclass",
    "iter", "len", "list", "locals", "map", "max", "memoryview", "min", "next",
    "object", "oct", "open", "ord", "pow", "print", "property", "range", "repr",
    "reversed", "round", "set", "setattr", "slice", "sorted", "staticmethod", "str",
    "sum", "super", "tuple", "type", "vars", "zip",
    "Exception", "BaseException", "ValueError", "TypeError", "KeyError", "IndexError",
    "RuntimeError", "AttributeError", "NotImplementedError", "LookupError", "OSError",
    "FileNotFoundError", "ImportError", "StopIteration", "AssertionError",
})


@dataclass(slots=True)
class GraphEdgeRecord:
    source_symbol_id: str
    target_symbol_id: str
    edge_type: str
    resolution_status: str = "RESOLVED"
    weight: float = 1.0
    metadata_json: dict = field(default_factory=dict)


@dataclass(slots=True)
class BuiltCodeGraph:
    graph: nx.MultiDiGraph
    symbols: dict[str, ParsedSymbol]
    edges: list[GraphEdgeRecord]


def _resolve_relative_module(current_module: str, imp: ImportInfo, is_package_init: bool) -> str:
    if not imp.is_relative:
        return imp.module
    parts = current_module.split(".") if current_module else []
    if not is_package_init and parts:
        parts = parts[:-1]
    up = max(imp.level - 1, 0)
    if up > 0:
        parts = parts[:-up] if up <= len(parts) else []
    if imp.module:
        parts.extend(imp.module.split("."))
    return ".".join(p for p in parts if p)


def _strip_generic_type(type_expr: str) -> str:
    cleaned = type_expr.strip()
    if "[" in cleaned:
        cleaned = cleaned.split("[", 1)[0].strip()
    if "|" in cleaned:
        parts = [p.strip() for p in cleaned.split("|") if p.strip() != "None"]
        if parts:
            cleaned = parts[0]
    return cleaned


class TwoPassGraphBuilder:
    def build(
        self,
        parsed_files: list[ParsedFileResult],
        co_changes: list[CoChangeEdgeData] | None = None,
        resolved_links: list[tuple[str, str, str, int]] | None = None,
    ) -> BuiltCodeGraph:
        graph = nx.MultiDiGraph()
        symbol_table: dict[str, ParsedSymbol] = {}
        edges: list[GraphEdgeRecord] = []
        edge_dedup: set[tuple[str, str, str, str]] = set()

        file_to_module: dict[str, str] = {}
        module_to_file: dict[str, str] = {}
        module_symbols: dict[str, ParsedSymbol] = {}
        class_methods: dict[str, dict[str, str]] = {}
        class_bases: dict[str, list[str]] = {}
        imports_by_module: dict[str, dict[str, str]] = {}
        methods_by_name: dict[str, list[str]] = {}

        def add_edge(
            src: str,
            dst: str,
            edge_type: str,
            resolution_status: str = "RESOLVED",
            weight: float = 1.0,
            metadata: dict | None = None,
        ) -> None:
            key = (src, dst, edge_type, resolution_status)
            if key in edge_dedup:
                return
            edge_dedup.add(key)
            meta = metadata or {}
            edges.append(
                GraphEdgeRecord(
                    source_symbol_id=src,
                    target_symbol_id=dst,
                    edge_type=edge_type,
                    resolution_status=resolution_status,
                    weight=weight,
                    metadata_json=meta,
                )
            )
            if not graph.has_node(src):
                graph.add_node(src, symbol_type="EXTERNAL", name=src.split(".")[-1])
            if not graph.has_node(dst):
                graph.add_node(dst, symbol_type="EXTERNAL", name=dst.split(".")[-1])
            graph.add_edge(
                src,
                dst,
                edge_type=edge_type,
                resolution_status=resolution_status,
                weight=weight,
                metadata=meta,
            )

        # Pass 1: Index symbols, scopes, imports, containment, and inheritance
        for pf in parsed_files:
            file_to_module[pf.file_path] = pf.module_name
            module_to_file[pf.module_name] = pf.file_path
            for sym in pf.symbols:
                symbol_table[sym.symbol_id] = sym
                graph.add_node(
                    sym.symbol_id,
                    symbol_type=sym.symbol_type,
                    name=sym.name,
                    qualified_name=sym.qualified_name,
                    file_path=sym.file_path,
                    start_line=sym.start_line,
                    end_line=sym.end_line,
                    is_test=sym.is_test,
                    route_metadata=sym.route_metadata,
                    cyclomatic_complexity=sym.cyclomatic_complexity,
                )
                if sym.symbol_type == "MODULE":
                    module_symbols[sym.symbol_id] = sym
                elif sym.symbol_type == "CLASS":
                    class_methods.setdefault(sym.symbol_id, {})
                elif sym.symbol_type == "METHOD" and sym.parent_symbol_id:
                    class_methods.setdefault(sym.parent_symbol_id, {})[sym.name] = sym.symbol_id
                    methods_by_name.setdefault(sym.name, []).append(sym.symbol_id)
                elif sym.symbol_type == "FUNCTION":
                    methods_by_name.setdefault(sym.name, []).append(sym.symbol_id)

                if sym.parent_symbol_id:
                    add_edge(sym.parent_symbol_id, sym.symbol_id, "CONTAINS", "RESOLVED")
                    if sym.symbol_type in {"CLASS", "FUNCTION", "METHOD"}:
                        add_edge(sym.parent_symbol_id, sym.symbol_id, "DEFINES", "RESOLVED")

        for pf in parsed_files:
            is_pkg_init = pf.file_path.endswith("__init__.py") or pf.file_path.endswith("__init__.pyi")
            alias_map: dict[str, str] = {}
            for imp in pf.imports:
                base_mod = _resolve_relative_module(pf.module_name, imp, is_pkg_init)
                if imp.name:
                    target = f"{base_mod}.{imp.name}" if base_mod else imp.name
                    alias = imp.alias or imp.name
                else:
                    target = base_mod
                    alias = imp.alias or (base_mod.split(".")[0] if base_mod else "")
                if alias:
                    alias_map[alias] = target
                if target in symbol_table:
                    add_edge(pf.module_name, target, "IMPORTS", "RESOLVED", metadata={"line": imp.line})
                elif base_mod in symbol_table:
                    add_edge(pf.module_name, base_mod, "IMPORTS", "RESOLVED", metadata={"line": imp.line, "imported_name": imp.name})
                else:
                    ext_target = f"ext:{target}"
                    add_edge(pf.module_name, ext_target, "IMPORTS", "RESOLVED", metadata={"line": imp.line, "external": True})
            imports_by_module[pf.module_name] = alias_map

        for pf in parsed_files:
            alias_map = imports_by_module.get(pf.module_name, {})
            for sym in pf.symbols:
                if sym.symbol_type != "CLASS":
                    continue
                resolved_bases: list[str] = []
                for base_expr in sym.base_classes:
                    base_clean = _strip_generic_type(base_expr)
                    resolved = self._resolve_name(
                        name=base_clean,
                        module_name=pf.module_name,
                        alias_map=alias_map,
                        symbol_table=symbol_table,
                    )
                    if resolved and resolved in symbol_table:
                        resolved_bases.append(resolved)
                        add_edge(sym.symbol_id, resolved, "INHERITS", "RESOLVED")
                    else:
                        ext_id = f"ext:{resolved or base_clean}"
                        add_edge(sym.symbol_id, ext_id, "INHERITS", "RESOLVED", metadata={"external": True})
                class_bases[sym.symbol_id] = resolved_bases

        # Pass 2: Resolve calls via scope, imports, types, and inheritance MRO
        for pf in parsed_files:
            alias_map = imports_by_module.get(pf.module_name, {})
            mod_sym = module_symbols.get(pf.module_name)
            mod_var_types = mod_sym.local_var_types if mod_sym else {}

            for call in pf.calls:
                caller_sym = symbol_table.get(call.caller_symbol_id)
                if caller_sym is None:
                    continue

                if call.is_dynamic_syntax:
                    add_edge(
                        call.caller_symbol_id,
                        f"dynamic:{call.raw_callee}",
                        "CALLS",
                        "DYNAMIC_UNCERTAIN",
                        metadata={"line": call.line, "reason": "dynamic_syntax"},
                    )
                    continue

                if call.receiver is None and call.callee_name in PYTHON_BUILTINS:
                    continue

                enclosing_class_id = self._find_enclosing_class(caller_sym, symbol_table)
                target_id, status, meta = self._resolve_call(
                    call_raw=call.raw_callee,
                    callee_name=call.callee_name,
                    receiver=call.receiver,
                    is_super=call.is_super,
                    module_name=pf.module_name,
                    enclosing_class_id=enclosing_class_id,
                    caller_var_types=caller_sym.local_var_types,
                    mod_var_types=mod_var_types,
                    alias_map=alias_map,
                    symbol_table=symbol_table,
                    class_methods=class_methods,
                    class_bases=class_bases,
                    methods_by_name=methods_by_name,
                )
                if target_id is None:
                    continue
                meta["line"] = call.line
                add_edge(call.caller_symbol_id, target_id, "CALLS", status, metadata=meta)

                if caller_sym.is_test and status == "RESOLVED" and target_id in symbol_table:
                    target_sym = symbol_table[target_id]
                    if not target_sym.is_test and target_sym.symbol_type in {"CLASS", "FUNCTION", "METHOD"}:
                        add_edge(call.caller_symbol_id, target_id, "TESTS", "RESOLVED", metadata={"line": call.line})

        for source, target, kind, line in resolved_links or ():
            add_edge(source, target, kind, metadata={"line": line, "analysis": "scip-typescript"})

        if co_changes:
            for cc in co_changes:
                src = f"file:{cc.file_a}"
                dst = f"file:{cc.file_b}"
                meta = {
                    "co_change_count": cc.co_change_count,
                    "file_a_commits": cc.file_a_commits,
                    "file_b_commits": cc.file_b_commits,
                    "jaccard_score": cc.jaccard_score,
                    "sample_commits": cc.sample_commits,
                }
                add_edge(src, dst, "CO_CHANGED", "HISTORICAL", weight=float(cc.co_change_count), metadata=meta)
                add_edge(dst, src, "CO_CHANGED", "HISTORICAL", weight=float(cc.co_change_count), metadata=meta)

        return BuiltCodeGraph(graph=graph, symbols=symbol_table, edges=edges)

    def _find_enclosing_class(self, sym: ParsedSymbol, symbol_table: dict[str, ParsedSymbol]) -> str | None:
        curr = sym.parent_symbol_id
        while curr:
            parent = symbol_table.get(curr)
            if parent is None:
                return None
            if parent.symbol_type == "CLASS":
                return parent.symbol_id
            curr = parent.parent_symbol_id
        return None

    def _lookup_method_mro(
        self,
        class_id: str,
        method_name: str,
        class_methods: dict[str, dict[str, str]],
        class_bases: dict[str, list[str]],
        include_self: bool = True,
    ) -> str | None:
        queue = deque([class_id] if include_self else class_bases.get(class_id, []))
        visited: set[str] = set()
        while queue:
            cid = queue.popleft()
            if cid in visited:
                continue
            visited.add(cid)
            method_id = class_methods.get(cid, {}).get(method_name)
            if method_id:
                return method_id
            for base_id in class_bases.get(cid, []):
                if base_id not in visited:
                    queue.append(base_id)
        return None

    def _resolve_name(
        self,
        name: str,
        module_name: str,
        alias_map: dict[str, str],
        symbol_table: dict[str, ParsedSymbol],
    ) -> str | None:
        if not name:
            return None
        local_candidate = f"{module_name}.{name}"
        if local_candidate in symbol_table:
            return local_candidate
        if name in alias_map:
            return alias_map[name]
        if "." in name:
            head, tail = name.split(".", 1)
            if head in alias_map:
                return f"{alias_map[head]}.{tail}"
            dotted_local = f"{module_name}.{name}"
            if dotted_local in symbol_table:
                return dotted_local
        return None

    def _resolve_call(
        self,
        call_raw: str,
        callee_name: str,
        receiver: str | None,
        is_super: bool,
        module_name: str,
        enclosing_class_id: str | None,
        caller_var_types: dict[str, str],
        mod_var_types: dict[str, str],
        alias_map: dict[str, str],
        symbol_table: dict[str, ParsedSymbol],
        class_methods: dict[str, dict[str, str]],
        class_bases: dict[str, list[str]],
        methods_by_name: dict[str, list[str]],
    ) -> tuple[str | None, str, dict]:
        if is_super and enclosing_class_id:
            method_id = self._lookup_method_mro(
                enclosing_class_id, callee_name, class_methods, class_bases, include_self=False
            )
            if method_id:
                return method_id, "RESOLVED", {"resolution": "super_mro"}
            return f"unresolved:{call_raw}", "DYNAMIC_UNCERTAIN", {"reason": "unresolved_super_method"}

        if receiver is None:
            if enclosing_class_id:
                m_id = self._lookup_method_mro(enclosing_class_id, callee_name, class_methods, class_bases)
                if m_id:
                    return m_id, "RESOLVED", {"resolution": "enclosing_class"}

            mod_local = f"{module_name}.{callee_name}"
            if mod_local in symbol_table:
                return mod_local, "RESOLVED", {"resolution": "module_scope"}

            if callee_name in alias_map:
                imported = alias_map[callee_name]
                if imported in symbol_table:
                    return imported, "RESOLVED", {"resolution": "imported_symbol"}
                return None, "RESOLVED", {}

            return f"unresolved:{call_raw}", "DYNAMIC_UNCERTAIN", {"reason": "unresolved_identifier"}

        if receiver in {"self", "cls"} and enclosing_class_id:
            m_id = self._lookup_method_mro(enclosing_class_id, callee_name, class_methods, class_bases)
            if m_id:
                return m_id, "RESOLVED", {"resolution": "self_cls_mro"}
            return f"unresolved:{call_raw}", "DYNAMIC_UNCERTAIN", {"reason": "unresolved_self_method"}

        # Check typed receiver (parameter, local var, module var, or self.attr)
        var_type = caller_var_types.get(receiver) or mod_var_types.get(receiver)
        if not var_type and enclosing_class_id:
            class_sym = symbol_table.get(enclosing_class_id)
            if class_sym:
                var_type = class_sym.local_var_types.get(receiver)

        if var_type:
            clean_type = _strip_generic_type(var_type)
            resolved_type = self._resolve_name(clean_type, module_name, alias_map, symbol_table)
            if resolved_type and resolved_type in symbol_table:
                m_id = self._lookup_method_mro(resolved_type, callee_name, class_methods, class_bases)
                if m_id:
                    return m_id, "RESOLVED", {"resolution": "typed_receiver", "receiver_type": resolved_type}
            if resolved_type and resolved_type not in symbol_table:
                return None, "RESOLVED", {}

        # Check module / class import alias receiver (e.g., service.create_order or OrderService.validate)
        direct_alias = self._resolve_name(receiver, module_name, alias_map, symbol_table)
        if direct_alias:
            candidate = f"{direct_alias}.{callee_name}"
            if candidate in symbol_table:
                return candidate, "RESOLVED", {"resolution": "module_or_class_attr"}
            if direct_alias in class_methods:
                m_id = self._lookup_method_mro(direct_alias, callee_name, class_methods, class_bases)
                if m_id:
                    return m_id, "RESOLVED", {"resolution": "class_mro_attr"}
            if direct_alias not in symbol_table:
                # External module call (e.g. os.path.join, json.loads)
                return None, "RESOLVED", {}

        candidates = methods_by_name.get(callee_name, [])
        if len(candidates) == 1:
            return (
                candidates[0],
                "DYNAMIC_UNCERTAIN",
                {"reason": "untyped_receiver_single_candidate", "candidates": candidates},
            )
        if len(candidates) > 1:
            return (
                f"dynamic:{call_raw}",
                "DYNAMIC_UNCERTAIN",
                {"reason": "untyped_receiver_ambiguous", "candidates": candidates},
            )
        return (
            f"dynamic:{call_raw}",
            "DYNAMIC_UNCERTAIN",
            {"reason": "untyped_receiver_unknown_target"},
        )
