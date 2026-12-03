import hashlib
from pathlib import Path
import re
import tree_sitter
from tree_sitter import Node, Parser
import tree_sitter_python

from backend.parsers.python_fingerprints import fingerprint_python

from backend.parsers.base import (
    BaseLanguageParser,
    CallSiteInfo,
    ImportInfo,
    ParameterInfo,
    ParsedFileResult,
    ParsedSymbol,
)

HTTP_ROUTE_METHODS = frozenset({"get", "post", "put", "patch", "delete", "options", "head", "trace"})
COMPLEXITY_NODE_TYPES = frozenset({
    "if_statement",
    "elif_clause",
    "for_statement",
    "while_statement",
    "except_clause",
    "conditional_expression",
    "boolean_operator",
    "case_clause",
    "if_clause",
})


def _node_text(node: Node | None, source_bytes: bytes) -> str:
    if node is None:
        return ""
    return source_bytes[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _module_name_from_path(file_path: str) -> str:
    norm = file_path.replace("\\", "/")
    path_obj = Path(norm)
    parts = list(path_obj.parts)
    if parts and parts[-1] in {"__init__.py", "__init__.pyi"}:
        parts = parts[:-1]
    elif parts:
        parts[-1] = path_obj.stem
    cleaned = [p for p in parts if p and p != "."]
    return ".".join(cleaned) if cleaned else path_obj.stem


def _strip_string_literal(raw: str) -> str:
    s = raw.strip()
    for prefix in ("r", "u", "f", "b", "fr", "rf", "br", "rb"):
        if s.lower().startswith(prefix) and len(s) > len(prefix) and s[len(prefix)] in ("'", '"'):
            s = s[len(prefix):]
            break
    for quote in ('"""', "'''", '"', "'"):
        if s.startswith(quote) and s.endswith(quote) and len(s) >= 2 * len(quote):
            return s[len(quote):-len(quote)].strip()
    return s


def _extract_docstring(body_node: Node | None, source_bytes: bytes) -> str | None:
    if body_node is None:
        return None
    for child in body_node.children:
        if not child.is_named:
            continue
        if child.type == "expression_statement":
            for inner in child.children:
                if inner.type == "string":
                    return _strip_string_literal(_node_text(inner, source_bytes))
        break
    return None


def _compute_cyclomatic_complexity(body_node: Node | None) -> int:
    if body_node is None:
        return 1
    complexity = 1
    stack = list(body_node.children)
    while stack:
        node = stack.pop()
        if node.type in {"function_definition", "class_definition", "decorated_definition"}:
            continue
        if node.type in COMPLEXITY_NODE_TYPES:
            complexity += 1
        stack.extend(node.children)
    return complexity


def is_test_file(file_path: str) -> bool:
    p = Path(file_path.replace("\\", "/"))
    name = p.name
    return name.startswith("test_") or name.endswith("_test.py") or "tests" in p.parts


def rebase_cached_python(parsed: ParsedFileResult, file_path: str) -> ParsedFileResult:
    """Rebind a deserialized blob AST to its path without parsing the source again."""
    old_module = parsed.module_name
    new_module = _module_name_from_path(file_path)

    def rebase(symbol_id: str) -> str:
        if symbol_id.startswith("file:"):
            return f"file:{file_path}"
        return new_module + symbol_id[len(old_module):]

    parsed.file_path = file_path
    parsed.module_name = new_module
    for symbol in parsed.symbols:
        symbol.file_path = file_path
        symbol.symbol_id = rebase(symbol.symbol_id)
        if symbol.parent_symbol_id:
            symbol.parent_symbol_id = rebase(symbol.parent_symbol_id)
        symbol.qualified_name = file_path if symbol.symbol_type == "FILE" else symbol.symbol_id
        if symbol.symbol_type == "FILE":
            symbol.name = Path(file_path).name
        elif symbol.symbol_type == "MODULE":
            symbol.name = new_module.split(".")[-1]
        elif symbol.symbol_type in {"FUNCTION", "METHOD"}:
            symbol.is_test = symbol.name.startswith("test_") or (
                is_test_file(file_path) and symbol.name.startswith("test")
            )
    for call in parsed.calls:
        call.caller_symbol_id = rebase(call.caller_symbol_id)
    return parsed


class PythonTreeSitterParser(BaseLanguageParser):
    language = "python"
    file_extensions = (".py", ".pyi")

    def __init__(self) -> None:
        self._ts_language = tree_sitter.Language(tree_sitter_python.language())
        self._parser = Parser(self._ts_language)

    def parse_file(self, file_path: str, source_code: str) -> ParsedFileResult:
        norm_path = file_path.replace("\\", "/")
        source_bytes = source_code.encode("utf-8", errors="replace")
        tree = self._parser.parse(source_bytes)
        root = tree.root_node
        lines = source_code.removesuffix("\n").split("\n")
        total_lines = max(len(lines), 1)
        module_name = _module_name_from_path(norm_path)
        file_symbol_id = f"file:{norm_path}"

        symbols: list[ParsedSymbol] = [
            ParsedSymbol(
                symbol_id=file_symbol_id,
                name=Path(norm_path).name,
                qualified_name=norm_path,
                symbol_type="FILE",
                language=self.language,
                file_path=norm_path,
                start_line=1,
                end_line=total_lines,
                code_hash=hashlib.sha256(source_bytes).hexdigest(),
            ),
            ParsedSymbol(
                symbol_id=module_name,
                name=module_name.split(".")[-1],
                qualified_name=module_name,
                symbol_type="MODULE",
                language=self.language,
                file_path=norm_path,
                start_line=1,
                end_line=total_lines,
                docstring=_extract_docstring(root, source_bytes),
                parent_symbol_id=file_symbol_id,
                code_hash=hashlib.sha256(source_bytes).hexdigest(),
            ),
        ]

        imports: list[ImportInfo] = []
        calls: list[CallSiteInfo] = []
        router_prefixes: dict[str, str] = {}
        module_var_types: dict[str, str] = {}

        self._walk_block(
            block_node=root,
            source_bytes=source_bytes,
            file_path=norm_path,
            parent_qname=module_name,
            parent_symbol_id=module_name,
            in_class=False,
            in_test_file=is_test_file(norm_path),
            symbols=symbols,
            imports=imports,
            calls=calls,
            router_prefixes=router_prefixes,
            scope_var_types=module_var_types,
        )

        symbols[1].local_var_types = module_var_types
        return ParsedFileResult(
            file_path=norm_path,
            module_name=module_name,
            language=self.language,
            symbols=symbols,
            imports=imports,
            calls=calls,
            router_prefixes=router_prefixes,
            architecture_imports=fingerprint_python(source_code, symbols),
        )

    def _walk_block(
        self,
        block_node: Node,
        source_bytes: bytes,
        file_path: str,
        parent_qname: str,
        parent_symbol_id: str,
        in_class: bool,
        in_test_file: bool,
        symbols: list[ParsedSymbol],
        imports: list[ImportInfo],
        calls: list[CallSiteInfo],
        router_prefixes: dict[str, str],
        scope_var_types: dict[str, str],
    ) -> None:
        for child in block_node.children:
            if not child.is_named:
                continue
            if child.type == "import_statement":
                imports.extend(self._parse_import_statement(child, source_bytes))
            elif child.type == "import_from_statement":
                imports.extend(self._parse_import_from_statement(child, source_bytes))
            elif child.type == "decorated_definition":
                decorators = self._parse_decorators(child, source_bytes)
                definition = child.child_by_field_name("definition")
                if definition is None:
                    for sub in child.children:
                        if sub.type in {"function_definition", "class_definition"}:
                            definition = sub
                            break
                if definition is not None:
                    self._handle_definition(
                        def_node=definition,
                        outer_node=child,
                        decorators=decorators,
                        source_bytes=source_bytes,
                        file_path=file_path,
                        parent_qname=parent_qname,
                        parent_symbol_id=parent_symbol_id,
                        in_class=in_class,
                        in_test_file=in_test_file,
                        symbols=symbols,
                        imports=imports,
                        calls=calls,
                        router_prefixes=router_prefixes,
                        scope_var_types=scope_var_types,
                    )
            elif child.type in {"function_definition", "class_definition"}:
                self._handle_definition(
                    def_node=child,
                    outer_node=child,
                    decorators=[],
                    source_bytes=source_bytes,
                    file_path=file_path,
                    parent_qname=parent_qname,
                    parent_symbol_id=parent_symbol_id,
                    in_class=in_class,
                    in_test_file=in_test_file,
                    symbols=symbols,
                    imports=imports,
                    calls=calls,
                    router_prefixes=router_prefixes,
                    scope_var_types=scope_var_types,
                )
            elif child.type == "expression_statement":
                self._extract_assignment_metadata(child, source_bytes, router_prefixes, scope_var_types)
                self._collect_calls(child, parent_symbol_id, source_bytes, calls)
            else:
                self._collect_calls(child, parent_symbol_id, source_bytes, calls)

    def _handle_definition(
        self,
        def_node: Node,
        outer_node: Node,
        decorators: list[str],
        source_bytes: bytes,
        file_path: str,
        parent_qname: str,
        parent_symbol_id: str,
        in_class: bool,
        in_test_file: bool,
        symbols: list[ParsedSymbol],
        imports: list[ImportInfo],
        calls: list[CallSiteInfo],
        router_prefixes: dict[str, str],
        scope_var_types: dict[str, str],
    ) -> None:
        if def_node.type == "class_definition":
            name_node = def_node.child_by_field_name("name")
            class_name = _node_text(name_node, source_bytes)
            if not class_name:
                return
            qname = f"{parent_qname}.{class_name}"
            base_classes = self._parse_base_classes(def_node.child_by_field_name("superclasses"), source_bytes)
            body = def_node.child_by_field_name("body")
            start_line = outer_node.start_point[0] + 1
            end_line = outer_node.end_point[0] + 1
            raw_code = _node_text(outer_node, source_bytes)
            class_var_types: dict[str, str] = {}

            sym = ParsedSymbol(
                symbol_id=qname,
                name=class_name,
                qualified_name=qname,
                symbol_type="CLASS",
                language=self.language,
                file_path=file_path,
                start_line=start_line,
                end_line=end_line,
                signature=f"class {class_name}({', '.join(base_classes)})" if base_classes else f"class {class_name}",
                docstring=_extract_docstring(body, source_bytes),
                decorators=decorators,
                base_classes=base_classes,
                parent_symbol_id=parent_symbol_id,
                code_hash=hashlib.sha256(raw_code.encode("utf-8")).hexdigest(),
            )
            symbols.append(sym)
            if body is not None:
                self._walk_block(
                    block_node=body,
                    source_bytes=source_bytes,
                    file_path=file_path,
                    parent_qname=qname,
                    parent_symbol_id=qname,
                    in_class=True,
                    in_test_file=in_test_file,
                    symbols=symbols,
                    imports=imports,
                    calls=calls,
                    router_prefixes=router_prefixes,
                    scope_var_types=class_var_types,
                )
            sym.local_var_types = class_var_types
            return

        if def_node.type == "function_definition":
            name_node = def_node.child_by_field_name("name")
            func_name = _node_text(name_node, source_bytes)
            if not func_name:
                return
            qname = f"{parent_qname}.{func_name}"
            is_async = any(c.type == "async" for c in def_node.children)
            params_node = def_node.child_by_field_name("parameters")
            parameters = self._parse_parameters(params_node, source_bytes)
            return_node = def_node.child_by_field_name("return_type")
            return_type = _node_text(return_node, source_bytes) if return_node else None
            body = def_node.child_by_field_name("body")
            start_line = outer_node.start_point[0] + 1
            end_line = outer_node.end_point[0] + 1
            raw_code = _node_text(outer_node, source_bytes)
            params_text = _node_text(params_node, source_bytes) or "()"
            prefix = "async def " if is_async else "def "
            ret_suffix = f" -> {return_type}" if return_type else ""
            signature = f"{prefix}{func_name}{params_text}{ret_suffix}"

            route_metadata = self._extract_route_metadata(decorators, router_prefixes)
            is_test = func_name.startswith("test_") or (in_test_file and func_name.startswith("test"))
            symbol_type = "METHOD" if in_class else "FUNCTION"

            local_var_types: dict[str, str] = {}
            for p in parameters:
                if p.type_annotation and p.name not in {"self", "cls"}:
                    local_var_types[p.name] = p.type_annotation
            self._collect_local_var_types(body, source_bytes, local_var_types)

            if in_class and func_name == "__init__":
                for k, v in local_var_types.items():
                    if k.startswith("self."):
                        scope_var_types[k] = v

            symbols.append(
                ParsedSymbol(
                    symbol_id=qname,
                    name=func_name,
                    qualified_name=qname,
                    symbol_type=symbol_type,
                    language=self.language,
                    file_path=file_path,
                    start_line=start_line,
                    end_line=end_line,
                    signature=signature,
                    docstring=_extract_docstring(body, source_bytes),
                    parameters=parameters,
                    return_type=return_type,
                    decorators=decorators,
                    route_metadata=route_metadata,
                    cyclomatic_complexity=_compute_cyclomatic_complexity(body),
                    is_test=is_test,
                    is_async=is_async,
                    parent_symbol_id=parent_symbol_id,
                    local_var_types=local_var_types,
                    code_hash=hashlib.sha256(raw_code.encode("utf-8")).hexdigest(),
                    body_start_line=body.start_point[0] + 1 if body else None,
                    definition_line=def_node.start_point[0] + 1,
                )
            )
            if body is not None:
                self._collect_calls(body, qname, source_bytes, calls)
                self._walk_nested_defs(
                    body=body,
                    source_bytes=source_bytes,
                    file_path=file_path,
                    parent_qname=qname,
                    parent_symbol_id=qname,
                    in_test_file=in_test_file,
                    symbols=symbols,
                    imports=imports,
                    calls=calls,
                    router_prefixes=router_prefixes,
                )

    def _walk_nested_defs(
        self,
        body: Node,
        source_bytes: bytes,
        file_path: str,
        parent_qname: str,
        parent_symbol_id: str,
        in_test_file: bool,
        symbols: list[ParsedSymbol],
        imports: list[ImportInfo],
        calls: list[CallSiteInfo],
        router_prefixes: dict[str, str],
    ) -> None:
        for child in body.children:
            if child.type in {"function_definition", "class_definition", "decorated_definition"}:
                if child.type == "decorated_definition":
                    decorators = self._parse_decorators(child, source_bytes)
                    definition = child.child_by_field_name("definition")
                    if definition:
                        self._handle_definition(
                            def_node=definition,
                            outer_node=child,
                            decorators=decorators,
                            source_bytes=source_bytes,
                            file_path=file_path,
                            parent_qname=parent_qname,
                            parent_symbol_id=parent_symbol_id,
                            in_class=False,
                            in_test_file=in_test_file,
                            symbols=symbols,
                            imports=imports,
                            calls=calls,
                            router_prefixes=router_prefixes,
                            scope_var_types={},
                        )
                else:
                    self._handle_definition(
                        def_node=child,
                        outer_node=child,
                        decorators=[],
                        source_bytes=source_bytes,
                        file_path=file_path,
                        parent_qname=parent_qname,
                        parent_symbol_id=parent_symbol_id,
                        in_class=False,
                        in_test_file=in_test_file,
                        symbols=symbols,
                        imports=imports,
                        calls=calls,
                        router_prefixes=router_prefixes,
                        scope_var_types={},
                    )

    def _parse_decorators(self, decorated_node: Node, source_bytes: bytes) -> list[str]:
        result: list[str] = []
        for child in decorated_node.children:
            if child.type == "decorator":
                raw = _node_text(child, source_bytes).lstrip("@").strip()
                if raw:
                    result.append(raw)
        return result

    def _parse_base_classes(self, superclasses_node: Node | None, source_bytes: bytes) -> list[str]:
        if superclasses_node is None:
            return []
        bases: list[str] = []
        for child in superclasses_node.children:
            if not child.is_named or child.type == "keyword_argument":
                continue
            text = _node_text(child, source_bytes).strip()
            if text:
                bases.append(text)
        return bases

    def _parse_parameters(self, params_node: Node | None, source_bytes: bytes) -> list[ParameterInfo]:
        if params_node is None:
            return []
        params: list[ParameterInfo] = []
        for child in params_node.children:
            if not child.is_named:
                continue
            ctype = child.type
            if ctype == "identifier":
                params.append(ParameterInfo(name=_node_text(child, source_bytes)))
            elif ctype == "typed_parameter":
                name_n = child.child_by_field_name("name")
                if name_n is None:
                    for sub in child.children:
                        if sub.type == "identifier":
                            name_n = sub
                            break
                type_n = child.child_by_field_name("type")
                params.append(
                    ParameterInfo(
                        name=_node_text(name_n, source_bytes),
                        type_annotation=_node_text(type_n, source_bytes) or None,
                    )
                )
            elif ctype == "default_parameter":
                name_n = child.child_by_field_name("name")
                val_n = child.child_by_field_name("value")
                params.append(
                    ParameterInfo(
                        name=_node_text(name_n, source_bytes),
                        default_value=_node_text(val_n, source_bytes) or None,
                    )
                )
            elif ctype == "typed_default_parameter":
                name_n = child.child_by_field_name("name")
                type_n = child.child_by_field_name("type")
                val_n = child.child_by_field_name("value")
                params.append(
                    ParameterInfo(
                        name=_node_text(name_n, source_bytes),
                        type_annotation=_node_text(type_n, source_bytes) or None,
                        default_value=_node_text(val_n, source_bytes) or None,
                    )
                )
            elif ctype == "list_splat_pattern":
                params.append(ParameterInfo(name=f"*{_node_text(child, source_bytes).lstrip('*')}", kind="var_positional"))
            elif ctype == "dictionary_splat_pattern":
                params.append(ParameterInfo(name=f"**{_node_text(child, source_bytes).lstrip('*')}", kind="var_keyword"))
        return params

    def _parse_import_statement(self, node: Node, source_bytes: bytes) -> list[ImportInfo]:
        out: list[ImportInfo] = []
        line = node.start_point[0] + 1
        for child in node.children:
            if not child.is_named:
                continue
            if child.type == "dotted_name":
                mod = _node_text(child, source_bytes)
                out.append(ImportInfo(module=mod, name=None, alias=mod.split(".")[0], line=line))
            elif child.type == "aliased_import":
                name_n = child.child_by_field_name("name")
                alias_n = child.child_by_field_name("alias")
                mod = _node_text(name_n, source_bytes)
                alias = _node_text(alias_n, source_bytes)
                out.append(ImportInfo(module=mod, name=None, alias=alias, line=line))
        return out

    def _parse_import_from_statement(self, node: Node, source_bytes: bytes) -> list[ImportInfo]:
        out: list[ImportInfo] = []
        line = node.start_point[0] + 1
        mod_node = node.child_by_field_name("module_name")
        is_relative = False
        level = 0
        module_str = ""
        if mod_node is not None:
            raw_mod = _node_text(mod_node, source_bytes)
            if mod_node.type == "relative_import":
                is_relative = True
                stripped = raw_mod.lstrip(".")
                level = len(raw_mod) - len(stripped)
                module_str = stripped
            else:
                module_str = raw_mod

        for name_node in node.children_by_field_name("name"):
            if name_node.type == "dotted_name":
                sym = _node_text(name_node, source_bytes)
                out.append(
                    ImportInfo(
                        module=module_str,
                        name=sym,
                        alias=sym,
                        is_relative=is_relative,
                        level=level,
                        line=line,
                    )
                )
            elif name_node.type == "aliased_import":
                sym_n = name_node.child_by_field_name("name")
                alias_n = name_node.child_by_field_name("alias")
                sym = _node_text(sym_n, source_bytes)
                alias = _node_text(alias_n, source_bytes)
                out.append(
                    ImportInfo(
                        module=module_str,
                        name=sym,
                        alias=alias,
                        is_relative=is_relative,
                        level=level,
                        line=line,
                    )
                )
        return out

    def _extract_assignment_metadata(
        self,
        expr_stmt: Node,
        source_bytes: bytes,
        router_prefixes: dict[str, str],
        scope_var_types: dict[str, str],
    ) -> None:
        for child in expr_stmt.children:
            if child.type != "assignment":
                continue
            left = child.child_by_field_name("left")
            right = child.child_by_field_name("right")
            type_n = child.child_by_field_name("type")
            if left is None:
                continue
            left_text = _node_text(left, source_bytes).strip()
            if type_n is not None:
                scope_var_types[left_text] = _node_text(type_n, source_bytes).strip()
            if right is not None and right.type == "call":
                fn_node = right.child_by_field_name("function")
                fn_text = _node_text(fn_node, source_bytes).strip()
                base_fn = fn_text.split(".")[-1]
                if base_fn in {"APIRouter", "Blueprint"}:
                    args_text = _node_text(right.child_by_field_name("arguments"), source_bytes)
                    prefix_match = re.search(r'(?:prefix|url_prefix)\s*=\s*["\']([^"\']+)["\']', args_text)
                    if prefix_match:
                        router_prefixes[left_text] = prefix_match.group(1)
                elif base_fn and base_fn[0].isupper():
                    scope_var_types[left_text] = fn_text

    def _collect_local_var_types(
        self,
        body_node: Node | None,
        source_bytes: bytes,
        local_var_types: dict[str, str],
    ) -> None:
        if body_node is None:
            return
        stack = list(body_node.children)
        while stack:
            node = stack.pop()
            if node.type in {"function_definition", "class_definition", "decorated_definition"}:
                continue
            if node.type == "assignment":
                left = node.child_by_field_name("left")
                right = node.child_by_field_name("right")
                type_n = node.child_by_field_name("type")
                if left is not None:
                    left_text = _node_text(left, source_bytes).strip()
                    if type_n is not None:
                        local_var_types[left_text] = _node_text(type_n, source_bytes).strip()
                    elif right is not None:
                        inferred = self._infer_expr_type(right, source_bytes, local_var_types)
                        if inferred:
                            local_var_types[left_text] = inferred
            stack.extend(node.children)

    def _infer_expr_type(
        self,
        expr_node: Node,
        source_bytes: bytes,
        known_types: dict[str, str],
    ) -> str | None:
        if expr_node.type == "call":
            fn_text = _node_text(expr_node.child_by_field_name("function"), source_bytes).strip()
            base_fn = fn_text.split(".")[-1]
            if base_fn and base_fn[0].isupper():
                return fn_text
        elif expr_node.type == "identifier":
            ident = _node_text(expr_node, source_bytes).strip()
            return known_types.get(ident)
        elif expr_node.type == "boolean_operator":
            for child in expr_node.children:
                if child.is_named:
                    inferred = self._infer_expr_type(child, source_bytes, known_types)
                    if inferred:
                        return inferred
        return None

    def _extract_route_metadata(
        self,
        decorators: list[str],
        router_prefixes: dict[str, str],
    ) -> dict | None:
        for dec in decorators:
            m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\.(get|post|put|patch|delete|options|head|trace|route|api_route|websocket)\((.*)\)$", dec, re.DOTALL)
            if not m:
                continue
            obj_name, method_name, args = m.group(1), m.group(2).lower(), m.group(3)
            path_match = re.search(r'["\']([^"\']+)["\']', args)
            raw_path = path_match.group(1) if path_match else "/"
            prefix = router_prefixes.get(obj_name, "")
            full_path = f"{prefix.rstrip('/')}/{raw_path.lstrip('/')}" if prefix else raw_path
            if not full_path.startswith("/"):
                full_path = f"/{full_path}"

            if method_name in HTTP_ROUTE_METHODS:
                methods = [method_name.upper()]
                framework = "fastapi"
            elif method_name == "websocket":
                methods = ["WS"]
                framework = "fastapi"
            else:
                methods_match = re.search(r"methods\s*=\s*\[([^\]]+)\]", args)
                if methods_match:
                    methods = [
                        item.strip().strip("\"'").upper()
                        for item in methods_match.group(1).split(",")
                        if item.strip().strip("\"'")
                    ]
                else:
                    methods = ["GET"]
                framework = "flask" if method_name == "route" else "fastapi"

            return {
                "framework": framework,
                "methods": methods,
                "path": full_path,
                "router": obj_name,
            }
        return None

    def _collect_calls(
        self,
        node: Node,
        caller_symbol_id: str,
        source_bytes: bytes,
        calls: list[CallSiteInfo],
    ) -> None:
        stack = [node]
        while stack:
            curr = stack.pop()
            if curr is not node and curr.type in {"function_definition", "class_definition", "decorated_definition"}:
                continue
            if curr.type == "call":
                fn_node = curr.child_by_field_name("function")
                if fn_node is not None:
                    line = curr.start_point[0] + 1
                    raw = _node_text(fn_node, source_bytes).strip()
                    if fn_node.type == "identifier":
                        is_dyn = raw in {"getattr", "eval", "exec", "__import__"}
                        calls.append(
                            CallSiteInfo(
                                caller_symbol_id=caller_symbol_id,
                                raw_callee=raw,
                                callee_name=raw,
                                receiver=None,
                                line=line,
                                is_dynamic_syntax=is_dyn,
                            )
                        )
                    elif fn_node.type == "attribute":
                        obj_node = fn_node.child_by_field_name("object")
                        attr_node = fn_node.child_by_field_name("attribute")
                        attr_name = _node_text(attr_node, source_bytes).strip()
                        obj_text = _node_text(obj_node, source_bytes).strip()
                        is_super = obj_text.startswith("super(")
                        is_dyn = obj_node is not None and obj_node.type not in {"identifier", "attribute"} and not is_super
                        calls.append(
                            CallSiteInfo(
                                caller_symbol_id=caller_symbol_id,
                                raw_callee=raw,
                                callee_name=attr_name,
                                receiver=obj_text,
                                line=line,
                                is_super=is_super,
                                is_dynamic_syntax=is_dyn,
                            )
                        )
                    else:
                        calls.append(
                            CallSiteInfo(
                                caller_symbol_id=caller_symbol_id,
                                raw_callee=raw,
                                callee_name=raw,
                                receiver=None,
                                line=line,
                                is_dynamic_syntax=True,
                            )
                        )
            stack.extend(reversed(curr.children))
