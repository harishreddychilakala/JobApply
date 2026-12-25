"""Milestone 3 schema: resumes and resume_extractions (JSONB on PostgreSQL).

Revision ID: 0002_resume_intelligence
Revises: 0001_initial_m2_schema
Create Date: 2026-12-21 22:45:00.000000
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0002_resume_intelligence"
down_revision: str | None = "0001_initial_m2_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    jsonb_type = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")

    op.create_table(
        "resumes",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("storage_key", sa.String(length=255), nullable=False),
        sa.Column("file_type", sa.String(length=16), nullable=False),
        sa.Column("file_size", sa.Integer(), nullable=False),
        sa.Column("file_hash", sa.String(length=64), nullable=False),
        sa.Column("parsing_status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column(
            "ai_analysis_status",
            sa.String(length=32),
            nullable=False,
            server_default="not_started",
        ),
        sa.Column("is_master_resume", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("file_size > 0", name="ck_resumes_file_size_positive"),
        sa.CheckConstraint("file_type IN ('pdf', 'docx')", name="ck_resumes_file_type_allowed"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("storage_key", name="uq_resumes_storage_key"),
        sa.UniqueConstraint("user_id", "file_hash", name="uq_resumes_user_file_hash"),
    )
    op.create_index("ix_resumes_user_id", "resumes", ["user_id"], unique=False)
    op.create_index("ix_resumes_file_hash", "resumes", ["file_hash"], unique=False)
    op.create_index(
        "uq_resumes_single_master_per_user",
        "resumes",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("is_master_resume = true"),
        sqlite_where=sa.text("is_master_resume = 1"),
    )

    op.create_table(
        "resume_extractions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("resume_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("extracted_profile", jsonb_type, nullable=False),
        sa.Column("extraction_model", sa.String(length=120), nullable=True),
        sa.Column(
            "extraction_status", sa.String(length=32), nullable=False, server_default="completed"
        ),
        sa.Column("extraction_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["resume_id"], ["resumes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_resume_extractions_resume_id", "resume_extractions", ["resume_id"])
    op.create_index("ix_resume_extractions_user_id", "resume_extractions", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_resume_extractions_user_id", table_name="resume_extractions")
    op.drop_index("ix_resume_extractions_resume_id", table_name="resume_extractions")
    op.drop_table("resume_extractions")

    op.drop_index("uq_resumes_single_master_per_user", table_name="resumes")
    op.drop_index("ix_resumes_file_hash", table_name="resumes")
    op.drop_index("ix_resumes_user_id", table_name="resumes")
    op.drop_table("resumes")
