"""Persist normalized runtime coverage by repository and commit."""

from alembic import op
import sqlalchemy as sa

revision = "0002_runtime_reports"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "runtime_reports",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("repository_id", sa.String(36), sa.ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False),
        sa.Column("commit_sha", sa.String(64), nullable=False),
        sa.Column("artifact_format", sa.String(24), nullable=False),
        sa.Column("coverage_payload", sa.JSON(), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("repository_id", "commit_sha", name="uq_runtime_repo_commit"),
    )


def downgrade() -> None:
    op.drop_table("runtime_reports")
