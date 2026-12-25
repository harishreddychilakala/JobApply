"""Milestone 4 schema: jobs, discovery_runs, and agent_settings.discovery_schedule_enabled.

Revision ID: 0003_job_discovery
Revises: 0002_resume_intelligence
Create Date: 2026-12-21 22:55:00.000000
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0003_job_discovery"
down_revision: str | None = "0002_resume_intelligence"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    jsonb_type = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")

    op.add_column(
        "agent_settings",
        sa.Column(
            "discovery_schedule_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )

    op.create_table(
        "jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=50), nullable=False),
        sa.Column("source_job_id", sa.String(length=255), nullable=True),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("company_name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("location", sa.String(length=300), nullable=True),
        sa.Column("country", sa.String(length=100), nullable=True),
        sa.Column("employment_type", sa.String(length=60), nullable=True),
        sa.Column("experience_level", sa.String(length=60), nullable=True),
        sa.Column("salary_min", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("salary_max", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("salary_currency", sa.String(length=10), nullable=True),
        sa.Column(
            "workplace_type",
            sa.String(length=20),
            nullable=False,
            server_default="unknown",
        ),
        sa.Column("application_url", sa.String(length=1000), nullable=True),
        sa.Column("company_url", sa.String(length=500), nullable=True),
        sa.Column("dedup_key", sa.String(length=64), nullable=False),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("discovered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("raw_data", jsonb_type, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "workplace_type IN ('remote', 'hybrid', 'onsite', 'unknown')",
            name="ck_jobs_workplace_type_allowed",
        ),
        sa.CheckConstraint(
            "salary_min IS NULL OR salary_min >= 0",
            name="ck_jobs_salary_min_non_negative",
        ),
        sa.CheckConstraint(
            "salary_max IS NULL OR salary_max >= 0",
            name="ck_jobs_salary_max_non_negative",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "source", "source_job_id", name="uq_jobs_user_source_job_id"),
    )
    op.create_index("ix_jobs_user_id", "jobs", ["user_id"])
    op.create_index("ix_jobs_source", "jobs", ["source"])
    op.create_index("ix_jobs_dedup_key", "jobs", ["dedup_key"])
    op.create_index("ix_jobs_posted_at", "jobs", ["posted_at"])
    op.create_index("ix_jobs_is_active", "jobs", ["is_active"])
    op.create_index("ix_jobs_user_company_title", "jobs", ["user_id", "company_name", "title"])
    op.create_index(
        "ix_jobs_user_emp_workplace", "jobs", ["user_id", "employment_type", "workplace_type"]
    )
    op.create_index("ix_jobs_user_active_posted", "jobs", ["user_id", "is_active", "posted_at"])

    op.create_table(
        "discovery_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("trigger_type", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("total_discovered", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("new_jobs_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_jobs_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("provider_results", jsonb_type, nullable=False),
        sa.Column("search_params", jsonb_type, nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_discovery_runs_user_id", "discovery_runs", ["user_id"])
    op.create_index("ix_discovery_runs_started_at", "discovery_runs", ["started_at"])


def downgrade() -> None:
    op.drop_index("ix_discovery_runs_started_at", table_name="discovery_runs")
    op.drop_index("ix_discovery_runs_user_id", table_name="discovery_runs")
    op.drop_table("discovery_runs")

    op.drop_index("ix_jobs_user_active_posted", table_name="jobs")
    op.drop_index("ix_jobs_user_emp_workplace", table_name="jobs")
    op.drop_index("ix_jobs_user_company_title", table_name="jobs")
    op.drop_index("ix_jobs_is_active", table_name="jobs")
    op.drop_index("ix_jobs_posted_at", table_name="jobs")
    op.drop_index("ix_jobs_dedup_key", table_name="jobs")
    op.drop_index("ix_jobs_source", table_name="jobs")
    op.drop_index("ix_jobs_user_id", table_name="jobs")
    op.drop_table("jobs")

    op.drop_column("agent_settings", "discovery_schedule_enabled")
