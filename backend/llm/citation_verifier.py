from collections import Counter, defaultdict
from pathlib import Path
import re
from backend.ingestion.snapshot import SnapshotSource
from backend.models.repository import CodeSymbol
from backend.retrieval.context_builder import README_CANDIDATES
from backend.schemas.chat import CitationStatus, ClaimVerification, VerifiedCitation

CITATION_PATH = r"(?:[^\[\]【】:\r\n]|\[[^\[\]:\r\n]+\]|\[\[[^\[\]:\r\n]+\]\])+"
CITATION_RE = re.compile(rf"\[({CITATION_PATH}):([0-9]{{1,18}})(?:-([0-9]{{1,18}}))?\]")
BACKTICK_IDENT_RE = re.compile(r"`([A-Za-z_][A-Za-z0-9_.]*)`")
INSUFFICIENT_PHRASE = "insufficient evidence in indexed repository"
STATUS_SEVERITY_ORDER = {
    "CONTRADICTED": 4,
    "INSUFFICIENT_EVIDENCE": 3,
    "INFERRED": 2,
    "SOURCE_SUPPORTED": 1,
}


def _normalize_path(raw: str) -> str:
    cleaned = raw.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


class CitationVerifier:
    def verify_response(
        self,
        answer: str,
        symbols: list[CodeSymbol],
        commit_sha: str,
        repo_local_path: Path | None = None,
        *,
        evidence_spans: list[tuple[str, int, int]] | None = None,
        readme_span: tuple[str, int, int] | None = None,
    ) -> dict:
        file_line_bounds: dict[str, int] = {}
        symbols_by_file: dict[str, list[CodeSymbol]] = defaultdict(list)
        symbol_locations_by_name: dict[str, list[CodeSymbol]] = defaultdict(list)

        for sym in symbols:
            if sym.commit_sha != commit_sha:
                continue
            norm_path = _normalize_path(sym.file_path)
            prev_bound = file_line_bounds.get(norm_path, 0)
            if sym.end_line > prev_bound:
                file_line_bounds[norm_path] = sym.end_line
            if sym.symbol_type in {"CLASS", "FUNCTION", "METHOD", "MODULE"}:
                symbols_by_file[norm_path].append(sym)
            if sym.symbol_type in {"CLASS", "FUNCTION", "METHOD"}:
                symbol_locations_by_name[sym.name].append(sym)
                symbol_locations_by_name[sym.qualified_name].append(sym)

        if readme_span:
            file_line_bounds[readme_span[0]] = readme_span[2]
        elif repo_local_path is not None:
            source = SnapshotSource(repo_local_path, commit_sha, 1_048_576)
            for readme_name in README_CANDIDATES:
                raw = source.read_text(readme_name)
                if raw:
                    file_line_bounds[readme_name] = len(raw.removesuffix("\n").split("\n"))

        visible_spans: dict[str, list[tuple[int, int]]] | None = None
        if evidence_spans is not None:
            visible_spans = defaultdict(list)
            for path, start, end in evidence_spans:
                visible_spans[_normalize_path(path)].append((start, end))
            if readme_span:
                path, start, end = readme_span
                visible_spans[path].append((start, end))

        all_citations: list[VerifiedCitation] = []
        claims: list[ClaimVerification] = []
        answer_lower = answer.lower()
        explicit_insufficient = INSUFFICIENT_PHRASE in answer_lower

        # Some providers emit full-width citation delimiters even with the ASCII template.
        answer = re.sub(rf"【({CITATION_PATH}:[0-9]{{1,18}}(?:-[0-9]{{1,18}})?)】", r"[\1]", answer)
        raw_segments = [seg.strip() for seg in re.split(r"(?:\r?\n)+", answer) if seg.strip()]
        for segment in raw_segments:
            cleaned_seg = segment.lstrip("-* ").strip()
            if not cleaned_seg:
                continue

            matches = list(CITATION_RE.finditer(cleaned_seg))
            if not matches and cleaned_seg.startswith("#"):
                continue
            if not matches and INSUFFICIENT_PHRASE in cleaned_seg.lower():
                claims.append(
                    ClaimVerification(
                        claim_text=cleaned_seg,
                        status="INSUFFICIENT_EVIDENCE",
                        citations=[],
                        reason="Model explicitly reported insufficient evidence in indexed repository",
                    )
                )
                continue

            if matches:
                locations = [
                    (_normalize_path(m.group(1)), int(m.group(2)), int(m.group(3) or m.group(2)))
                    for m in matches
                ]
                misplaced_symbol = None
                for name in BACKTICK_IDENT_RE.findall(cleaned_seg):
                    known = symbol_locations_by_name.get(name)
                    if known and not any(
                        path == _normalize_path(sym.file_path) and start <= sym.end_line and end >= sym.start_line
                        for path, start, end in locations
                        for sym in known
                    ):
                        misplaced_symbol = name
                        break
                seg_citations: list[VerifiedCitation] = []
                for m, (path, start, end) in zip(matches, locations):
                    cit = self._verify_single_citation(
                        raw_citation=m.group(0),
                        norm_file=path,
                        start_line=start,
                        end_line=end,
                        misplaced_symbol=misplaced_symbol,
                        commit_sha=commit_sha,
                        file_line_bounds=file_line_bounds,
                        symbols_by_file=symbols_by_file,
                        visible_spans=visible_spans,
                    )
                    seg_citations.append(cit)
                    all_citations.append(cit)

                worst_status = max(
                    (c.status for c in seg_citations),
                    key=lambda st: STATUS_SEVERITY_ORDER[st],
                )
                claims.append(
                    ClaimVerification(
                        claim_text=cleaned_seg,
                        status=worst_status,
                        citations=seg_citations,
                        reason="; ".join(c.reason for c in seg_citations),
                    )
                )
            else:
                claims.append(
                    ClaimVerification(
                        claim_text=cleaned_seg,
                        status="INSUFFICIENT_EVIDENCE",
                        citations=[],
                        reason="Claim lacks a [file_path:start_line-end_line] citation",
                    )
                )

        if not claims:
            claims.append(ClaimVerification(
                claim_text=answer,
                status="INSUFFICIENT_EVIDENCE",
                reason="Response contains no verifiable claims",
            ))

        counts = Counter[str]()
        for c in all_citations:
            counts[c.status] += 1
        for cl in claims:
            if not cl.citations:
                counts[cl.status] += 1

        status_counts: dict[str, int] = {
            "SOURCE_SUPPORTED": counts.get("SOURCE_SUPPORTED", 0),
            "INFERRED": counts.get("INFERRED", 0),
            "CONTRADICTED": counts.get("CONTRADICTED", 0),
            "INSUFFICIENT_EVIDENCE": counts.get("INSUFFICIENT_EVIDENCE", 0),
        }

        has_hallucinations = status_counts["CONTRADICTED"] > 0 or any(
            cl.status == "CONTRADICTED" for cl in claims
        )
        insufficient_flag = explicit_insufficient or (
            status_counts["INSUFFICIENT_EVIDENCE"] > 0
            and status_counts["SOURCE_SUPPORTED"] == 0
        )

        return {
            "insufficient_evidence": insufficient_flag,
            "has_hallucinations": has_hallucinations,
            "status_counts": status_counts,
            "citations": all_citations,
            "claims": claims,
        }

    def _verify_single_citation(
        self,
        raw_citation: str,
        norm_file: str,
        start_line: int,
        end_line: int,
        misplaced_symbol: str | None,
        commit_sha: str,
        file_line_bounds: dict[str, int],
        symbols_by_file: dict[str, list[CodeSymbol]],
        visible_spans: dict[str, list[tuple[int, int]]] | None,
    ) -> VerifiedCitation:
        max_lines = file_line_bounds.get(norm_file)
        if max_lines is None:
            return VerifiedCitation(
                raw_citation=raw_citation,
                file_path=norm_file,
                start_line=start_line,
                end_line=end_line,
                status="CONTRADICTED",
                reason=f"Cited file '{norm_file}' does not exist in commit {commit_sha[:8]}",
            )

        if start_line < 1 or end_line < start_line or end_line > max_lines:
            return VerifiedCitation(
                raw_citation=raw_citation,
                file_path=norm_file,
                start_line=start_line,
                end_line=end_line,
                status="CONTRADICTED",
                reason=f"Line range {start_line}-{end_line} is out of bounds for '{norm_file}' (1-{max_lines})",
            )

        file_syms = symbols_by_file.get(norm_file, [])
        overlapping = [
            s for s in file_syms
            if not (s.end_line < start_line or s.start_line > end_line)
        ]
        specific_overlapping = [
            s for s in overlapping if s.symbol_type in {"CLASS", "FUNCTION", "METHOD"}
        ]

        if visible_spans is not None and not any(
            start <= start_line <= end_line <= end for start, end in visible_spans.get(norm_file, [])
        ):
            return VerifiedCitation(
                raw_citation=raw_citation,
                file_path=norm_file,
                start_line=start_line,
                end_line=end_line,
                status="INSUFFICIENT_EVIDENCE",
                reason="Cited range was outside the evidence sent to the model",
            )

        if misplaced_symbol:
            return VerifiedCitation(
                raw_citation=raw_citation,
                file_path=norm_file,
                start_line=start_line,
                end_line=end_line,
                status="CONTRADICTED",
                reason=f"Symbol '{misplaced_symbol}' does not match any cited location",
                matched_symbol_ids=[s.symbol_id for s in specific_overlapping],
            )

        if specific_overlapping:
            return VerifiedCitation(
                raw_citation=raw_citation,
                file_path=norm_file,
                start_line=start_line,
                end_line=end_line,
                status="SOURCE_SUPPORTED",
                reason=f"Verified against AST symbol(s) in {norm_file}",
                matched_symbol_ids=[s.symbol_id for s in specific_overlapping],
            )

        return VerifiedCitation(
            raw_citation=raw_citation,
            file_path=norm_file,
            start_line=start_line,
            end_line=end_line,
            status="INFERRED",
            reason=f"Line range {start_line}-{end_line} is valid in '{norm_file}' outside specific function/class symbol bounds",
            matched_symbol_ids=[s.symbol_id for s in overlapping],
        )
