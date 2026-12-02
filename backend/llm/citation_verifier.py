from collections import Counter, defaultdict
from pathlib import Path
import re
from backend.ingestion.security import SecurityValidationError, assert_safe_path
from backend.models.repository import CodeSymbol
from backend.retrieval.context_builder import README_CANDIDATES
from backend.schemas.chat import CitationStatus, ClaimVerification, VerifiedCitation

CITATION_RE = re.compile(r"\[([A-Za-z0-9_.\-/\\]+):(\d+)(?:-(\d+))?\]")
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
    ) -> dict:
        file_line_bounds: dict[str, int] = {}
        symbols_by_file: dict[str, list[CodeSymbol]] = defaultdict(list)
        symbol_locations_by_name: dict[str, list[CodeSymbol]] = defaultdict(list)

        for sym in symbols:
            norm_path = _normalize_path(sym.file_path)
            prev_bound = file_line_bounds.get(norm_path, 0)
            if sym.end_line > prev_bound:
                file_line_bounds[norm_path] = sym.end_line
            if sym.symbol_type in {"CLASS", "FUNCTION", "METHOD", "MODULE"}:
                symbols_by_file[norm_path].append(sym)
            if sym.symbol_type in {"CLASS", "FUNCTION", "METHOD"}:
                symbol_locations_by_name[sym.name].append(sym)
                symbol_locations_by_name[sym.qualified_name].append(sym)

        if repo_local_path and repo_local_path.exists():
            resolved_root = repo_local_path.resolve()
            for readme_name in README_CANDIDATES:
                candidate = resolved_root / readme_name
                if not candidate.exists():
                    continue
                try:
                    safe_path = assert_safe_path(resolved_root, candidate)
                    if safe_path.is_file():
                        line_count = max(len(safe_path.read_text(encoding="utf-8", errors="replace").splitlines()), 1)
                        file_line_bounds[_normalize_path(readme_name)] = line_count
                except (OSError, SecurityValidationError):
                    continue

        all_citations: list[VerifiedCitation] = []
        claims: list[ClaimVerification] = []
        answer_lower = answer.lower()
        explicit_insufficient = INSUFFICIENT_PHRASE in answer_lower

        raw_segments = [seg.strip() for seg in re.split(r"(?:\r?\n)+", answer) if seg.strip()]
        for segment in raw_segments:
            if segment.startswith("#"):
                continue
            cleaned_seg = segment.lstrip("-* ").strip()
            if not cleaned_seg:
                continue

            if INSUFFICIENT_PHRASE in cleaned_seg.lower():
                claims.append(
                    ClaimVerification(
                        claim_text=cleaned_seg,
                        status="INSUFFICIENT_EVIDENCE",
                        citations=[],
                        reason="Model explicitly reported insufficient evidence in indexed repository",
                    )
                )
                continue

            matches = list(CITATION_RE.finditer(cleaned_seg))
            if matches:
                seg_citations: list[VerifiedCitation] = []
                for m in matches:
                    cit = self._verify_single_citation(
                        raw_citation=m.group(0),
                        raw_file=m.group(1),
                        start_line=int(m.group(2)),
                        end_line=int(m.group(3) or m.group(2)),
                        claim_text=cleaned_seg,
                        commit_sha=commit_sha,
                        file_line_bounds=file_line_bounds,
                        symbols_by_file=symbols_by_file,
                        symbol_locations_by_name=symbol_locations_by_name,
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
                backticks = BACKTICK_IDENT_RE.findall(cleaned_seg)
                has_code_ref = bool(backticks) or ".py" in cleaned_seg
                if has_code_ref or not all_citations:
                    claims.append(
                        ClaimVerification(
                            claim_text=cleaned_seg,
                            status="INSUFFICIENT_EVIDENCE",
                            citations=[],
                            reason="Factual claim lacks a [file_path:start_line-end_line] citation",
                        )
                    )
                else:
                    claims.append(
                        ClaimVerification(
                            claim_text=cleaned_seg,
                            status="INFERRED",
                            citations=[],
                            reason="Synthesized summary statement without direct line citation",
                        )
                    )

        counts = Counter[str]()
        for c in all_citations:
            counts[c.status] += 1
        if not all_citations:
            for cl in claims:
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
        raw_file: str,
        start_line: int,
        end_line: int,
        claim_text: str,
        commit_sha: str,
        file_line_bounds: dict[str, int],
        symbols_by_file: dict[str, list[CodeSymbol]],
        symbol_locations_by_name: dict[str, list[CodeSymbol]],
    ) -> VerifiedCitation:
        norm_file = _normalize_path(raw_file)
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

        # Detect if claim names a known repo symbol that is not present at the cited lines
        mentioned_idents = BACKTICK_IDENT_RE.findall(claim_text)
        for ident in mentioned_idents:
            known_locs = symbol_locations_by_name.get(ident)
            if not known_locs:
                continue
            matches_cited = any(
                _normalize_path(loc.file_path) == norm_file
                and not (loc.end_line < start_line or loc.start_line > end_line)
                for loc in known_locs
            )
            if not matches_cited:
                return VerifiedCitation(
                    raw_citation=raw_citation,
                    file_path=norm_file,
                    start_line=start_line,
                    end_line=end_line,
                    status="CONTRADICTED",
                    reason=f"Symbol '{ident}' does not match cited location {norm_file}:{start_line}-{end_line}",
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
