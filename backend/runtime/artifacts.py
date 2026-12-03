from dataclasses import dataclass, field
import json
from pathlib import PurePosixPath
import re
from xml.parsers import expat

MAX_ARTIFACT_BYTES = 5 * 1024 * 1024
MAX_LINE_RECORDS = 250_000
MAX_LINE_NUMBER = 2_000_000
DRIVE = re.compile(r"^[A-Za-z]:/")


class ArtifactError(ValueError):
    pass


def _artifact_path(raw: str) -> str:
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 1024:
        raise ArtifactError("Runtime file paths must be nonempty strings")
    path = raw.strip().replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    parts = path.split("/")
    if (
        ".." in parts or path.startswith("//")
        or any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in path)
        or ":" in (path[2:] if DRIVE.match(path) else path)
    ):
        raise ArtifactError("Runtime artifact contains an unsafe path")
    return PurePosixPath(path).as_posix()


def _line_number(raw: object) -> int:
    if isinstance(raw, str) and raw.isascii() and raw.isdecimal() and len(raw) <= 7:
        raw = int(raw)
    if type(raw) is not int or not 1 <= raw <= MAX_LINE_NUMBER:
        raise ArtifactError("Line numbers must be positive integers within the supported range")
    return raw


@dataclass(slots=True)
class RawCoverage:
    files: dict[str, dict[int, bool]] = field(default_factory=dict)
    source_roots: list[str] = field(default_factory=list)
    record_count: int = 0

    def add(self, path: str, first: object, last: object, hit: bool) -> None:
        start, end = _line_number(first), _line_number(last)
        if end < start:
            raise ArtifactError("Executed range end precedes its start")
        self.record_count += end - start + 1
        if self.record_count > MAX_LINE_RECORDS:
            raise ArtifactError("Runtime artifact contains too many line records")
        lines = self.files.setdefault(path, {})
        for line in range(start, end + 1):
            lines[line] = lines.get(line, False) or hit


def _parse_coverage_xml(content: str) -> RawCoverage:
    coverage = RawCoverage()
    parser = expat.ParserCreate(encoding="UTF-8")
    stack: list[str] = []
    file_path: str | None = None
    source_parts: list[str] = []

    def reject_xml_feature(*args):
        raise ArtifactError("XML DTDs and external entities are forbidden")

    def start_element(name: str, attrs: dict[str, str]) -> None:
        nonlocal file_path
        if not stack and name != "coverage":
            raise ArtifactError("Expected a coverage.xml document")
        if len(stack) >= 64:
            raise ArtifactError("Coverage XML nesting exceeds the limit")
        if name == "class" and stack[-1:] == ["classes"]:
            file_path = _artifact_path(attrs.get("filename", ""))
            coverage.files.setdefault(file_path, {})
        elif name == "line" and file_path and stack[-2:] == ["class", "lines"]:
            hits = attrs.get("hits", "")
            if not hits.isascii() or not hits.isdecimal() or len(hits) > 18:
                raise ArtifactError("Coverage XML hit counts must be nonnegative integers")
            coverage.add(file_path, attrs.get("number"), attrs.get("number"), int(hits) > 0)
        stack.append(name)

    def end_element(name: str) -> None:
        nonlocal file_path
        if name == "class" and stack[-2:] == ["classes", "class"]:
            file_path = None
        elif name == "source" and stack[-2:] == ["sources", "source"]:
            raw = "".join(source_parts).strip()
            if raw:
                coverage.source_roots.append(_artifact_path(raw))
            source_parts.clear()
        stack.pop()

    def character_data(chunk: str) -> None:
        if stack[-2:] == ["sources", "source"]:
            source_parts.append(chunk)

    parser.StartDoctypeDeclHandler = reject_xml_feature
    parser.ExternalEntityRefHandler = reject_xml_feature
    parser.StartElementHandler = start_element
    parser.EndElementHandler = end_element
    parser.CharacterDataHandler = character_data
    try:
        parser.Parse(content, True)
    except (expat.ExpatError, UnicodeError) as exc:
        raise ArtifactError("Malformed coverage XML") from exc
    return coverage


def _expect_list(mapping: dict, key: str) -> list:
    values = mapping.get(key, [])
    if not isinstance(values, list):
        raise ArtifactError(f"'{key}' must be a JSON array")
    return values


def _parse_trace(content: dict) -> RawCoverage:
    if not isinstance(content, dict):
        raise ArtifactError("Expected a JSON coverage or trace object")
    coverage = RawCoverage(source_roots=[_artifact_path(root) for root in _expect_list(content, "source_roots")])

    def collect(path: str, entry: object) -> None:
        if not isinstance(entry, dict):
            raise ArtifactError("Each trace file must contain an object")
        path = _artifact_path(path)
        coverage.files.setdefault(path, {})
        for key, hit in (("executed_lines", True), ("missing_lines", False)):
            for line in _expect_list(entry, key):
                coverage.add(path, line, line, hit)
        for span in _expect_list(entry, "executed_ranges"):
            if not isinstance(span, dict) or "start_line" not in span or "end_line" not in span:
                raise ArtifactError("Executed ranges require 'start_line' and 'end_line'")
            coverage.add(path, span["start_line"], span["end_line"], True)

    if "files" in content:
        if not isinstance(content["files"], dict):
            raise ArtifactError("'files' must map paths to coverage entries")
        for path, entry in content["files"].items():
            if not isinstance(entry, dict) or not any(
                key in entry for key in ("executed_lines", "missing_lines", "executed_ranges")
            ):
                raise ArtifactError("Trace file entries require executed or missing lines")
            collect(path, entry)
    if "traces" in content:
        for event in _expect_list(content, "traces"):
            if not isinstance(event, dict):
                raise ArtifactError("Trace events must be JSON objects")
            path = event.get("file_path", event.get("file", event.get("path")))
            if "line" in event or "lineno" in event:
                event = {"executed_lines": [event.get("line", event.get("lineno"))]}
            elif "start_line" in event or "end_line" in event:
                event = {"executed_ranges": [event]}
            elif not any(key in event for key in ("executed_lines", "missing_lines", "executed_ranges")):
                raise ArtifactError("Trace events must contain executed or missing lines")
            collect(path, event)
    if "files" not in content and "traces" not in content:
        raise ArtifactError("JSON artifact has no line-level coverage or trace data")
    return coverage


def parse_json(content: str) -> dict:
    def reject_constant(raw: str):
        raise ArtifactError(f"Invalid JSON constant '{raw}'")

    def unique_object(pairs):
        result = {}
        for name, value in pairs:
            if name in result:
                raise ArtifactError(f"Duplicate JSON key '{name}'")
            result[name] = value
        return result

    try:
        return json.loads(content, parse_constant=reject_constant, object_pairs_hook=unique_object)
    except (ValueError, RecursionError) as exc:
        raise ArtifactError("Malformed JSON artifact") from exc


def parse_artifact(artifact_format: str, content: str | dict) -> RawCoverage:
    if artifact_format == "coverage_xml" and isinstance(content, str):
        return _parse_coverage_xml(content)
    if artifact_format == "pytest_json":
        return _parse_trace(parse_json(content) if isinstance(content, str) else content)
    raise ArtifactError("Unsupported runtime artifact format or content")
