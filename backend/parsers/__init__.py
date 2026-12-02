from backend.parsers.base import (
    BaseLanguageParser,
    CallSiteInfo,
    ImportInfo,
    ParameterInfo,
    ParsedFileResult,
    ParsedSymbol,
    ParserRegistry,
)
from backend.parsers.python_parser import PythonTreeSitterParser


def create_default_registry() -> ParserRegistry:
    registry = ParserRegistry()
    registry.register(PythonTreeSitterParser())
    return registry


__all__ = [
    "BaseLanguageParser",
    "CallSiteInfo",
    "ImportInfo",
    "ParameterInfo",
    "ParsedFileResult",
    "ParsedSymbol",
    "ParserRegistry",
    "PythonTreeSitterParser",
    "create_default_registry",
]
