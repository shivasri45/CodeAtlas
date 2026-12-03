from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from pathlib import Path

PARSE_CACHE_VERSION = 5


@dataclass(slots=True)
class ParameterInfo:
    name: str
    type_annotation: str | None = None
    default_value: str | None = None
    kind: str = "positional_or_keyword"


@dataclass(slots=True)
class ImportInfo:
    module: str
    name: str | None = None
    alias: str | None = None
    is_relative: bool = False
    level: int = 0
    line: int = 1


@dataclass(slots=True)
class CallSiteInfo:
    caller_symbol_id: str
    raw_callee: str
    callee_name: str
    receiver: str | None = None
    line: int = 1
    is_super: bool = False
    is_dynamic_syntax: bool = False


@dataclass(slots=True)
class ParsedSymbol:
    symbol_id: str
    name: str
    qualified_name: str
    symbol_type: str
    language: str
    file_path: str
    start_line: int
    end_line: int
    signature: str | None = None
    docstring: str | None = None
    parameters: list[ParameterInfo] = field(default_factory=list)
    return_type: str | None = None
    decorators: list[str] = field(default_factory=list)
    route_metadata: dict | None = None
    cyclomatic_complexity: int = 1
    is_test: bool = False
    is_async: bool = False
    code_hash: str | None = None
    base_classes: list[str] = field(default_factory=list)
    parent_symbol_id: str | None = None
    local_var_types: dict[str, str] = field(default_factory=dict)
    structural_hash: str | None = None
    comparison_source_hash: str | None = None
    rename_signature: str | None = None
    rename_body_hash: str | None = None
    rename_tokens: list[str] = field(default_factory=list)
    body_nodes: int = 0
    body_start_line: int | None = None
    definition_line: int | None = None


@dataclass(slots=True)
class ParsedFileResult:
    file_path: str
    module_name: str
    language: str
    symbols: list[ParsedSymbol] = field(default_factory=list)
    imports: list[ImportInfo] = field(default_factory=list)
    calls: list[CallSiteInfo] = field(default_factory=list)
    router_prefixes: dict[str, str] = field(default_factory=dict)
    architecture_imports: list[ImportInfo] | None = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "ParsedFileResult":
        symbols = [
            ParsedSymbol(
                **{
                    **s,
                    "parameters": [ParameterInfo(**p) for p in s.get("parameters", [])],
                }
            )
            for s in data.get("symbols", [])
        ]
        imports = [ImportInfo(**i) for i in data.get("imports", [])]
        calls = [CallSiteInfo(**c) for c in data.get("calls", [])]
        architecture_imports = data.get("architecture_imports")
        return cls(
            file_path=data["file_path"],
            module_name=data["module_name"],
            language=data["language"],
            symbols=symbols,
            imports=imports,
            calls=calls,
            router_prefixes=data.get("router_prefixes", {}),
            architecture_imports=(
                [ImportInfo(**entry) for entry in architecture_imports]
                if architecture_imports is not None else None
            ),
        )


class BaseLanguageParser(ABC):
    language: str = ""
    file_extensions: tuple[str, ...] = ()

    @abstractmethod
    def parse_file(self, file_path: str, source_code: str) -> ParsedFileResult:
        raise NotImplementedError


class ParserRegistry:
    def __init__(self) -> None:
        self._by_language: dict[str, BaseLanguageParser] = {}
        self._by_extension: dict[str, BaseLanguageParser] = {}

    def register(self, parser: BaseLanguageParser) -> None:
        self._by_language[parser.language] = parser
        for ext in parser.file_extensions:
            self._by_extension[ext.lower()] = parser

    def get_for_language(self, language: str) -> BaseLanguageParser | None:
        return self._by_language.get(language)

    def get_for_path(self, file_path: str) -> BaseLanguageParser | None:
        ext = Path(file_path).suffix.lower()
        return self._by_extension.get(ext)
