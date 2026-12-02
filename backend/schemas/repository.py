from datetime import datetime
from typing import Literal
from pydantic import BaseModel, Field, model_validator


class RepositoryImportRequest(BaseModel):
    repo_url: str = Field(..., min_length=1, max_length=1024)
    branch: str | None = Field(default=None, max_length=255)
    tag: str | None = Field(default=None, max_length=255)
    commit: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def validate_single_ref(self) -> "RepositoryImportRequest":
        refs = [r for r in (self.branch, self.tag, self.commit) if r]
        if len(refs) > 1:
            raise ValueError("Specify at most one of branch, tag, or commit")
        return self


class RepositoryImportResponse(BaseModel):
    id: str
    name: str
    repo_url: str
    requested_ref: str | None = None
    status: str
    progress: int
    status_message: str | None = None


class RepositoryStatusEvent(BaseModel):
    repository_id: str
    status: Literal[
        "pending",
        "cloning",
        "extracting_git",
        "parsing",
        "building_graph",
        "ready",
        "failed",
    ]
    progress: int = Field(ge=0, le=100)
    message: str | None = None
    error_message: str | None = None
    file_count: int = 0
    symbol_count: int = 0
    edge_count: int = 0
    commit_sha: str | None = None
    timestamp: datetime
