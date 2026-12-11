from typing import Annotated, Literal
from pydantic import BaseModel, Field

LLMProviderName = Literal["groq", "gemini", "openai", "ollama"]
CitationStatus = Literal[
    "SOURCE_SUPPORTED",
    "INFERRED",
    "CONTRADICTED",
    "INSUFFICIENT_EVIDENCE",
]


class ChatRequest(BaseModel):
    repository_id: str
    query: str = Field(..., min_length=1, max_length=4000)
    previous_questions: list[Annotated[str, Field(min_length=1, max_length=4000)]] = Field(default_factory=list, max_length=2)
    commit_sha: str | None = None
    provider: LLMProviderName | None = None
    model: str | None = None
    top_k: int = Field(default=8, ge=1, le=25)
    max_hops: int = Field(default=2, ge=1, le=3)
    max_context_tokens: int = Field(default=3500, ge=256, le=32000)
    temperature: float = Field(default=0.0, ge=0.0, le=1.0)


class VerifiedCitation(BaseModel):
    raw_citation: str
    file_path: str
    start_line: int
    end_line: int
    status: CitationStatus
    reason: str
    matched_symbol_ids: list[str] = Field(default_factory=list)


class ClaimVerification(BaseModel):
    claim_text: str
    status: CitationStatus
    citations: list[VerifiedCitation] = Field(default_factory=list)
    reason: str


class ContextNodeSummary(BaseModel):
    symbol_id: str
    file_path: str
    start_line: int
    end_line: int
    relation: str
    hop_distance: int
    score: float


class ChatVerificationPayload(BaseModel):
    repository_id: str
    commit_sha: str
    provider: str
    model: str
    answer: str
    insufficient_evidence: bool
    has_hallucinations: bool
    status_counts: dict[str, int]
    citations: list[VerifiedCitation]
    claims: list[ClaimVerification]
    context_nodes: list[ContextNodeSummary]
    context_tokens_used: int
    latency_ms: float
