"""Milestone 6 schema: tailored_resumes (JSONB on PostgreSQL).

Revision ID: 0005_tailored_resumes
Revises: 0004_job_matching
Create Date: 2026-12-22 13:50:00.000000
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0005_tailored_resumes"
down_revision: str | None = "0004_job_matching"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    jsonb_type = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")

    op.create_table(
        "tailored_resumes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("master_resume_id", sa.Integer(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("job_match_id", sa.Uuid(), nullable=True),
        sa.Column("version_number", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("tailoring_model", sa.String(length=120), nullable=True),
        sa.Column("tailoring_status", sa.String(length=32), nullable=False, server_default="draft"),
        sa.Column("tailored_content", jsonb_type, nullable=False),
        sa.Column("tailoring_analysis", jsonb_type, nullable=False),
        sa.Column("source_content_hash", sa.String(length=64), nullable=False),
        sa.Column("job_content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("version_number >= 1", name="ck_tailored_resumes_version_positive"),
        sa.CheckConstraint(
            "tailoring_status IN ('draft', 'approved', 'failed')",
            name="ck_tailored_resumes_status_allowed",
        ),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["job_match_id"], ["job_matches.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["master_resume_id"], ["resumes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id",
            "master_resume_id",
            "job_id",
            "version_number",
            name="uq_tailored_resumes_version",
        ),
    )
    op.create_index("ix_tailored_resumes_user_id", "tailored_resumes", ["user_id"])
    op.create_index("ix_tailored_resumes_master_resume_id", "tailored_resumes", ["master_resume_id"])
    op.create_index("ix_tailored_resumes_job_id", "tailored_resumes", ["job_id"])
    op.create_index("ix_tailored_resumes_job_match_id", "tailored_resumes", ["job_match_id"])
    op.create_index(
        "ix_tailored_resumes_user_job_ver",
        "tailored_resumes",
        ["user_id", "job_id", "version_number"],
    )


def downgrade() -> None:
    op.drop_index("ix_tailored_resumes_user_job_ver", table_name="tailored_resumes")
    op.drop_index("ix_tailored_resumes_job_match_id", table_name="tailored_resumes")
    op.drop_index("ix_tailored_resumes_job_id", table_name="tailored_resumes")
    op.drop_index("ix_tailored_resumes_master_resume_id", table_name="tailored_resumes")
    op.drop_index("ix_tailored_resumes_user_id", table_name="tailored_resumes")
    op.drop_table("tailored_resumes")
