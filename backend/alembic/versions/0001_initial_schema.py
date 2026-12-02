"""Initial CodeAtlas Phase 1 schema.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-02 00:00:00
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "0001_initial_schema"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "repositories",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("repo_url", sa.String(length=1024), nullable=False),
        sa.Column("default_branch", sa.String(length=255), nullable=True),
        sa.Column("requested_ref", sa.String(length=255), nullable=True),
        sa.Column("local_path", sa.String(length=1024), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("progress", sa.Integer(), nullable=False),
        sa.Column("status_message", sa.String(length=512), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("file_count", sa.Integer(), nullable=False),
        sa.Column("symbol_count", sa.Integer(), nullable=False),
        sa.Column("edge_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "commit_snapshots",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("repository_id", sa.String(length=36), sa.ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False),
        sa.Column("commit_sha", sa.String(length=64), nullable=False),
        sa.Column("branch_or_ref", sa.String(length=255), nullable=True),
        sa.Column("author_name", sa.String(length=255), nullable=True),
        sa.Column("author_email", sa.String(length=255), nullable=True),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("committed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("parent_shas", sa.JSON(), nullable=False),
        sa.Column("changed_files", sa.JSON(), nullable=False),
        sa.Column("is_indexed", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("repository_id", "commit_sha", name="uq_commit_repo_sha"),
    )
    op.create_index("ix_commit_repo_sha", "commit_snapshots", ["repository_id", "commit_sha"])

    op.create_table(
        "code_symbols",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("repository_id", sa.String(length=36), sa.ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False),
        sa.Column("commit_sha", sa.String(length=64), nullable=False),
        sa.Column("symbol_id", sa.String(length=512), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("qualified_name", sa.String(length=512), nullable=False),
        sa.Column("symbol_type", sa.String(length=32), nullable=False),
        sa.Column("language", sa.String(length=32), nullable=False),
        sa.Column("file_path", sa.String(length=1024), nullable=False),
        sa.Column("start_line", sa.Integer(), nullable=False),
        sa.Column("end_line", sa.Integer(), nullable=False),
        sa.Column("signature", sa.Text(), nullable=True),
        sa.Column("docstring", sa.Text(), nullable=True),
        sa.Column("parameters", sa.JSON(), nullable=False),
        sa.Column("return_type", sa.String(length=255), nullable=True),
        sa.Column("decorators", sa.JSON(), nullable=False),
        sa.Column("route_metadata", sa.JSON(), nullable=True),
        sa.Column("cyclomatic_complexity", sa.Integer(), nullable=False),
        sa.Column("is_test", sa.Boolean(), nullable=False),
        sa.Column("is_async", sa.Boolean(), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=True),
        sa.Column("blob_sha", sa.String(length=64), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.UniqueConstraint("repository_id", "commit_sha", "symbol_id", name="uq_symbol_repo_commit_id"),
    )
    op.create_index("ix_symbol_repo_commit", "code_symbols", ["repository_id", "commit_sha"])
    op.create_index("ix_symbol_file_path", "code_symbols", ["repository_id", "file_path"])

    op.create_table(
        "code_edges",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("repository_id", sa.String(length=36), sa.ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False),
        sa.Column("commit_sha", sa.String(length=64), nullable=False),
        sa.Column("source_symbol_id", sa.String(length=512), nullable=False),
        sa.Column("target_symbol_id", sa.String(length=512), nullable=False),
        sa.Column("edge_type", sa.String(length=32), nullable=False),
        sa.Column("resolution_status", sa.String(length=32), nullable=False),
        sa.Column("weight", sa.Float(), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
    )
    op.create_index("ix_edge_repo_commit", "code_edges", ["repository_id", "commit_sha"])
    op.create_index("ix_edge_source_target", "code_edges", ["repository_id", "source_symbol_id", "target_symbol_id"])

    op.create_table(
        "file_blob_cache",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("repository_id", sa.String(length=36), sa.ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False),
        sa.Column("blob_sha", sa.String(length=64), nullable=False),
        sa.Column("file_path", sa.String(length=1024), nullable=False),
        sa.Column("language", sa.String(length=32), nullable=False),
        sa.Column("parsed_payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("repository_id", "blob_sha", "file_path", name="uq_blob_repo_sha_path"),
    )
    op.create_index("ix_blob_repo_sha", "file_blob_cache", ["repository_id", "blob_sha"])


def downgrade() -> None:
    op.drop_index("ix_blob_repo_sha", table_name="file_blob_cache")
    op.drop_table("file_blob_cache")
    op.drop_index("ix_edge_source_target", table_name="code_edges")
    op.drop_index("ix_edge_repo_commit", table_name="code_edges")
    op.drop_table("code_edges")
    op.drop_index("ix_symbol_file_path", table_name="code_symbols")
    op.drop_index("ix_symbol_repo_commit", table_name="code_symbols")
    op.drop_table("code_symbols")
    op.drop_index("ix_commit_repo_sha", table_name="commit_snapshots")
    op.drop_table("commit_snapshots")
    op.drop_table("repositories")
