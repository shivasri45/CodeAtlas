from pydantic import BaseModel, Field


class SearchRequest(BaseModel):
    repository_id: str
    query: str = Field(..., min_length=1, max_length=2000)
    commit_sha: str | None = None
    top_k: int = Field(default=10, ge=1, le=50)
    symbol_types: list[str] | None = None


class SearchResultItem(BaseModel):
    symbol_id: str
    name: str
    qualified_name: str
    symbol_type: str
    file_path: str
    start_line: int
    end_line: int
    signature: str | None = None
    docstring: str | None = None
    source_snippet: str
    callers: list[str] = Field(default_factory=list)
    callees: list[str] = Field(default_factory=list)
    rrf_score: float
    semantic_score: float | None = None
    semantic_rank: int | None = None
    bm25_score: float | None = None
    bm25_rank: int | None = None


class SearchResponse(BaseModel):
    repository_id: str
    commit_sha: str
    query: str
    total_results: int
    latency_ms: float
    results: list[SearchResultItem]
