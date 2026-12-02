from datetime import datetime, timezone
import uuid
from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from backend.core.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> str:
    return str(uuid.uuid4())


class Repository(Base):
    __tablename__ = "repositories"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    repo_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    default_branch: Mapped[str | None] = mapped_column(String(255), nullable=True)
    requested_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    local_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status_message: Mapped[str | None] = mapped_column(String(512), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    file_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    symbol_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    edge_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    commits: Mapped[list["CommitSnapshot"]] = relationship(
        back_populates="repository", cascade="all, delete-orphan"
    )
    symbols: Mapped[list["CodeSymbol"]] = relationship(
        back_populates="repository", cascade="all, delete-orphan"
    )
    edges: Mapped[list["CodeEdge"]] = relationship(
        back_populates="repository", cascade="all, delete-orphan"
    )
    blob_caches: Mapped[list["FileBlobCache"]] = relationship(
        back_populates="repository", cascade="all, delete-orphan"
    )


class CommitSnapshot(Base):
    __tablename__ = "commit_snapshots"
    __table_args__ = (
        UniqueConstraint("repository_id", "commit_sha", name="uq_commit_repo_sha"),
        Index("ix_commit_repo_sha", "repository_id", "commit_sha"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    repository_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False
    )
    commit_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    branch_or_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    author_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    author_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    committed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    parent_shas: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    changed_files: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    is_indexed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    repository: Mapped["Repository"] = relationship(back_populates="commits")


class CodeSymbol(Base):
    __tablename__ = "code_symbols"
    __table_args__ = (
        UniqueConstraint("repository_id", "commit_sha", "symbol_id", name="uq_symbol_repo_commit_id"),
        Index("ix_symbol_repo_commit", "repository_id", "commit_sha"),
        Index("ix_symbol_file_path", "repository_id", "file_path"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    repository_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False
    )
    commit_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    symbol_id: Mapped[str] = mapped_column(String(512), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    qualified_name: Mapped[str] = mapped_column(String(512), nullable=False)
    symbol_type: Mapped[str] = mapped_column(String(32), nullable=False)
    language: Mapped[str] = mapped_column(String(32), nullable=False, default="python")
    file_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    start_line: Mapped[int] = mapped_column(Integer, nullable=False)
    end_line: Mapped[int] = mapped_column(Integer, nullable=False)
    signature: Mapped[str | None] = mapped_column(Text, nullable=True)
    docstring: Mapped[str | None] = mapped_column(Text, nullable=True)
    parameters: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    return_type: Mapped[str | None] = mapped_column(String(255), nullable=True)
    decorators: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    route_metadata: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    cyclomatic_complexity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_test: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_async: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    code_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    blob_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    metadata_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    repository: Mapped["Repository"] = relationship(back_populates="symbols")


class CodeEdge(Base):
    __tablename__ = "code_edges"
    __table_args__ = (
        Index("ix_edge_repo_commit", "repository_id", "commit_sha"),
        Index("ix_edge_source_target", "repository_id", "source_symbol_id", "target_symbol_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    repository_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False
    )
    commit_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    source_symbol_id: Mapped[str] = mapped_column(String(512), nullable=False)
    target_symbol_id: Mapped[str] = mapped_column(String(512), nullable=False)
    edge_type: Mapped[str] = mapped_column(String(32), nullable=False)
    resolution_status: Mapped[str] = mapped_column(String(32), nullable=False, default="RESOLVED")
    weight: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    metadata_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    repository: Mapped["Repository"] = relationship(back_populates="edges")


class FileBlobCache(Base):
    __tablename__ = "file_blob_cache"
    __table_args__ = (
        UniqueConstraint("repository_id", "blob_sha", "file_path", name="uq_blob_repo_sha_path"),
        Index("ix_blob_repo_sha", "repository_id", "blob_sha"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    repository_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False
    )
    blob_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    file_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    language: Mapped[str] = mapped_column(String(32), nullable=False, default="python")
    parsed_payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    repository: Mapped["Repository"] = relationship(back_populates="blob_caches")
