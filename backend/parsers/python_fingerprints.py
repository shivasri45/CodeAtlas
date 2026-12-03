import ast
import hashlib
from itertools import islice

from backend.parsers.base import ImportInfo, ParsedSymbol

DEFINITIONS = (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _dump(node: ast.AST) -> str:
    return ast.dump(node, include_attributes=False)


def _comparison_tokens(body: ast.Module):
    for node in ast.walk(body):
        if isinstance(node, (ast.Module, ast.expr_context)):
            continue
        label = type(node).__name__
        if isinstance(node, ast.Name):
            label = f"Name:{node.id}"
        elif isinstance(node, ast.Attribute):
            label = f"Attribute:{node.attr}"
        elif isinstance(node, ast.Constant):
            label = f"Constant:{node.value!r}"
        elif isinstance(node, ast.keyword):
            label = f"Keyword:{node.arg}"
        yield _digest(label)[:12]


def fingerprint_python(source: str, symbols: list[ParsedSymbol]) -> list[ImportInfo] | None:
    """Populate location-independent fingerprints while the file is already being parsed."""
    try:
        tree = ast.parse(source, type_comments=True)
    except (SyntaxError, ValueError, RecursionError):
        # Tree-sitter still recovers useful symbols from unsupported or incomplete Python.
        return None

    module = next(symbol for symbol in symbols if symbol.symbol_type == "MODULE")
    top_level_definitions = [node for node in tree.body if isinstance(node, DEFINITIONS)]
    module_body = [node for node in tree.body if not isinstance(node, DEFINITIONS)]
    try:
        module.structural_hash = _digest(_dump(ast.Module(body=module_body, type_ignores=[])))
    except RecursionError:
        return None
    module_lines = source.split("\n")
    for node in top_level_definitions:
        start = min([node.lineno, *(decorator.lineno for decorator in node.decorator_list)])
        module_lines[start - 1:node.end_lineno] = [""] * (node.end_lineno - start + 1)
    module.comparison_source_hash = _digest("\n".join(line for line in module_lines if line.strip()))

    symbols_by_location = {
        (symbol.name, symbol.start_line): symbol
        for symbol in symbols if symbol.symbol_type in {"FUNCTION", "METHOD", "CLASS"}
    }
    imports: list[ImportInfo] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(ImportInfo(alias.name, alias=alias.asname, line=node.lineno) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imports.extend(
                ImportInfo(
                    node.module or "", name=alias.name, alias=alias.asname,
                    is_relative=node.level > 0, level=node.level, line=node.lineno,
                )
                for alias in node.names
            )
        elif isinstance(node, DEFINITIONS):
            start = min([node.lineno, *(decorator.lineno for decorator in node.decorator_list)])
            symbol = symbols_by_location.get((node.name, start))
            if symbol is None:
                continue
            try:
                symbol.structural_hash = _digest(_dump(node))
            except RecursionError:
                continue
            symbol.body_start_line = node.body[0].lineno if node.body else None
            signature = " ".join(
                f"{field}={_dump(value) if isinstance(value, ast.AST) else value!r}"
                if not isinstance(value, list) else
                f"{field}={[(_dump(item) if isinstance(item, ast.AST) else item) for item in value]!r}"
                for field, value in ast.iter_fields(node) if field not in {"name", "body"}
            )
            body = ast.Module(body=node.body, type_ignores=[])
            symbol.rename_signature = _digest(f"{type(node).__name__} {signature}")
            symbol.rename_body_hash = _digest(_dump(body))
            symbol.body_nodes = sum(1 for _ in ast.walk(body)) - 1
            # Hash tokens so the similarity cache never needs to retain source literals.
            symbol.rename_tokens = list(islice(_comparison_tokens(body), 192))
    return sorted(imports, key=lambda entry: (entry.line, entry.module, entry.name or ""))
