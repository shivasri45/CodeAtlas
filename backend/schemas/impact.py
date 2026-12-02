from typing import Literal
from pydantic import BaseModel, Field

ImpactAction = Literal[
    "DELETE_SYMBOL",
    "RENAME_SYMBOL",
    "MODIFY_PARAMETERS",
    "CHANGE_RETURN_TYPE",
    "REMOVE_DEPENDENCY",
]


class ImpactAnalyzeRequest(BaseModel):
    repository_id: str
    target_symbol_id: str
    action: ImpactAction
    commit_sha: str | None = None
    dependency_target_id: str | None = None
    max_depth: int = Field(default=6, ge=1, le=20)


class AffectedSymbolInfo(BaseModel):
    symbol_id: str
    name: str
    symbol_type: str
    file_path: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    depth: int
    edge_types: list[str] = Field(default_factory=list)
    resolution_statuses: list[str] = Field(default_factory=list)


class PathStep(BaseModel):
    from_symbol_id: str
    to_symbol_id: str
    edge_type: str
    resolution_status: str


class DependencyPath(BaseModel):
    affected_symbol_id: str
    target_symbol_id: str
    depth: int
    steps: list[PathStep]


class ImpactedEndpoint(BaseModel):
    symbol_id: str
    file_path: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    framework: str | None = None
    methods: list[str] = Field(default_factory=list)
    path: str
    depth: int


class RelevantTestInfo(BaseModel):
    symbol_id: str
    name: str
    file_path: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    link_type: str
    tested_symbol_id: str


class CoChangedFileInfo(BaseModel):
    file_path: str
    related_to_file: str
    co_change_count: int
    jaccard_score: float = 0.0
    sample_commits: list[str] = Field(default_factory=list)


class RiskFactor(BaseModel):
    code: str
    severity: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    description: str
    evidence_count: int = 0


class ImpactAnalyzeResponse(BaseModel):
    repository_id: str
    commit_sha: str
    target_symbol_id: str
    action: ImpactAction
    dependency_target_id: str | None = None
    risk_level: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    directly_affected: list[AffectedSymbolInfo]
    transitively_affected: list[AffectedSymbolInfo]
    impacted_endpoints: list[ImpactedEndpoint]
    relevant_tests: list[RelevantTestInfo]
    dependency_paths: list[DependencyPath]
    co_changed_files: list[CoChangedFileInfo]
    risk_factors: list[RiskFactor]
