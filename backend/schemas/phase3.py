from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.schemas.chat import LLMProviderName


class CompareRefs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository_id: str = Field(min_length=1, max_length=36)
    base_ref: str = Field(min_length=1, max_length=255)
    target_ref: str = Field(min_length=1, max_length=255)


class HistoryRequest(CompareRefs):
    explain: bool = False
    provider: LLMProviderName | None = None


class LayerRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_glob: str = Field(min_length=1, max_length=240)
    forbid_import_glob: str = Field(min_length=1, max_length=240)

    @field_validator("source_glob", "forbid_import_glob")
    @classmethod
    def validate_glob(cls, pattern: str) -> str:
        if (
            "\\" in pattern or ":" in pattern or "\0" in pattern
            or any(part in {"", ".", ".."} for part in pattern.split("/"))
        ):
            raise ValueError("Use a repository-relative POSIX glob")
        return pattern


class ArchitectureRequest(CompareRefs):
    rules: list[LayerRule] = Field(default_factory=list, max_length=100)


ArtifactFormat = Literal["coverage_xml", "pytest_json"]


class RuntimeImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository_id: str = Field(min_length=1, max_length=36)
    ref: str = Field(default="HEAD", min_length=1, max_length=255)
    artifact_format: ArtifactFormat
    artifact: str | dict
