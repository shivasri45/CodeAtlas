"""Correct a narrow, checkable contradiction in quoted length comparisons."""

import ast
import re

_QUOTED_CODE = re.compile(r"`([^`\r\n]{1,240})`")


def _is_length(expression: ast.expr) -> bool:
    return (
        isinstance(expression, ast.Call) and isinstance(expression.func, ast.Name)
        and expression.func.id == "len" and len(expression.args) == 1 and not expression.keywords
    )


def correct_quoted_length_boundaries(answer: str, evidence: str) -> str:
    """For integer lengths, a strict gap of n means the minimum gap is n + 1."""
    lines = answer.splitlines(keepends=True)
    for index, line in enumerate(lines):
        comparisons = _QUOTED_CODE.findall(line)
        if len(comparisons) != 1 or comparisons[0] not in evidence:
            continue
        try:
            condition = ast.parse(comparisons[0], mode="eval").body
        except SyntaxError:
            continue
        if not isinstance(condition, ast.Compare) or len(condition.ops) != 1 or not isinstance(condition.ops[0], ast.Lt):
            continue
        bound = condition.comparators[0]
        if not (_is_length(condition.left) and isinstance(bound, ast.BinOp)
                and isinstance(bound.op, ast.Sub) and _is_length(bound.left)
                and isinstance(bound.right, ast.Constant) and type(bound.right.value) is int
                and 0 <= bound.right.value < 1_000_000):
            continue
        offset = bound.right.value
        amount = rf"(?:{offset}|one)" if offset == 1 else str(offset)
        units = rf"\bat least\s+{amount}\s+(bytes?|characters?|items?|elements?)\s+shorter\b"
        # Only change wording that directly introduces the quoted predicate.
        quote = re.escape("`" + comparisons[0] + "`")
        claim = rf"{units}(?=[^.!?;`]{{0,100}}{quote})"
        lines[index] = re.sub(
            claim, lambda match: f"at least {offset + 1} {match[1].lower().rstrip('s')}s shorter",
            line, count=1, flags=re.IGNORECASE,
        )
    return "".join(lines)
