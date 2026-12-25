"""Milestone 5 schema: job_requirements and job_matches (JSONB on PostgreSQL).

Revision ID: 0004_job_matching
Revises: 0003_job_discovery
Create Date: 2026-12-21 23:32:00.000000
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0004_job_matching"
down_revision: str | None = "0003_job_discovery"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    jsonb_type = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")

    op.create_table(
        "job_requirements",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("extraction_model", sa.String(length=120), nullable=True),
        sa.Column(
            "extraction_status", sa.String(length=32), nullable=False, server_default="completed"
        ),
        sa.Column("extraction_error", sa.Text(), nullable=True),
        sa.Column("requirements_data", jsonb_type, nullable=False),
        sa.Column("extracted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_id", name="uq_job_requirements_job_id"),
    )
    op.create_index("ix_job_requirements_job_id", "job_requirements", ["job_id"], unique=True)
    op.create_index("ix_job_requirements_content_hash", "job_requirements", ["content_hash"])

    op.create_table(
        "job_matches",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("resume_id", sa.Integer(), nullable=False),
        sa.Column("resume_extraction_id", sa.Integer(), nullable=True),
        sa.Column("algorithm_version", sa.String(length=32), nullable=False),
        sa.Column("input_hash", sa.String(length=64), nullable=False),
        sa.Column("overall_score", sa.Float(), nullable=False),
        sa.Column("score_breakdown", jsonb_type, nullable=False),
        sa.Column("eligibility_status", sa.String(length=40), nullable=False),
        sa.Column("eligibility_reasons", jsonb_type, nullable=False),
        sa.Column("matched_skills", jsonb_type, nullable=False),
        sa.Column("missing_skills", jsonb_type, nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("is_latest", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "overall_score >= 0 AND overall_score <= 100",
            name="ck_job_matches_score_range",
        ),
        sa.CheckConstraint(
            "eligibility_status IN ('meets_requirements', 'potentially_eligible', 'does_not_meet_mandatory', 'insufficient_information')",
            name="ck_job_matches_eligibility_allowed",
        ),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["resume_extraction_id"], ["resume_extractions.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["resume_id"], ["resumes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id",
            "job_id",
            "resume_id",
            "algorithm_version",
            "input_hash",
            name="uq_job_matches_eval_fingerprint",
        ),
    )
    op.create_index("ix_job_matches_user_id", "job_matches", ["user_id"])
    op.create_index("ix_job_matches_job_id", "job_matches", ["job_id"])
    op.create_index("ix_job_matches_resume_id", "job_matches", ["resume_id"])
    op.create_index("ix_job_matches_algorithm_version", "job_matches", ["algorithm_version"])
    op.create_index("ix_job_matches_input_hash", "job_matches", ["input_hash"])
    op.create_index("ix_job_matches_is_latest", "job_matches", ["is_latest"])
    op.create_index("ix_job_matches_evaluated_at", "job_matches", ["evaluated_at"])
    op.create_index(
        "ix_job_matches_user_latest_score", "job_matches", ["user_id", "is_latest", "overall_score"]
    )
    op.create_index(
        "ix_job_matches_user_job_latest", "job_matches", ["user_id", "job_id", "is_latest"]
    )


def downgrade() -> None:
    op.drop_index("ix_job_matches_user_job_latest", table_name="job_matches")
    op.drop_index("ix_job_matches_user_latest_score", table_name="job_matches")
    op.drop_index("ix_job_matches_evaluated_at", table_name="job_matches")
    op.drop_index("ix_job_matches_is_latest", table_name="job_matches")
    op.drop_index("ix_job_matches_input_hash", table_name="job_matches")
    op.drop_index("ix_job_matches_algorithm_version", table_name="job_matches")
    op.drop_index("ix_job_matches_resume_id", table_name="job_matches")
    op.drop_index("ix_job_matches_job_id", table_name="job_matches")
    op.drop_index("ix_job_matches_user_id", table_name="job_matches")
    op.drop_table("job_matches")

    op.drop_index("ix_job_requirements_content_hash", table_name="job_requirements")
    op.drop_index("ix_job_requirements_job_id", table_name="job_requirements")
    op.drop_table("job_requirements")
