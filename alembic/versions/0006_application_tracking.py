"""Milestone 7 schema: job_applications, status_history, follow_ups, and interviews.

Revision ID: 0006_application_tracking
Revises: 0005_tailored_resumes
Create Date: 2026-12-22 14:05:00.000000
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0006_application_tracking"
down_revision: str | None = "0005_tailored_resumes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "job_applications",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=True),
        sa.Column("tailored_resume_id", sa.Uuid(), nullable=True),
        sa.Column("company_name", sa.String(length=255), nullable=False),
        sa.Column("job_title", sa.String(length=300), nullable=False),
        sa.Column("job_url", sa.String(length=1000), nullable=True),
        sa.Column(
            "application_status",
            sa.String(length=40),
            nullable=False,
            server_default="Interested",
        ),
        sa.Column("employment_type", sa.String(length=60), nullable=True),
        sa.Column("location", sa.String(length=300), nullable=True),
        sa.Column("application_date", sa.Date(), nullable=True),
        sa.Column("deadline", sa.Date(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "application_status IN ('Interested', 'Preparing', 'Applied', 'Online Assessment', 'Interview', 'Offer', 'Rejected', 'Withdrawn')",
            name="ck_job_applications_status_allowed",
        ),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tailored_resume_id"], ["tailored_resumes.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_job_applications_user_id", "job_applications", ["user_id"])
    op.create_index("ix_job_applications_job_id", "job_applications", ["job_id"])
    op.create_index("ix_job_applications_tailored_resume_id", "job_applications", ["tailored_resume_id"])
    op.create_index("ix_job_applications_application_status", "job_applications", ["application_status"])
    op.create_index("ix_job_applications_application_date", "job_applications", ["application_date"])
    op.create_index(
        "ix_job_applications_user_status",
        "job_applications",
        ["user_id", "application_status"],
    )
    op.create_index(
        "uq_job_applications_user_job",
        "job_applications",
        ["user_id", "job_id"],
        unique=True,
        postgresql_where=sa.text("job_id IS NOT NULL"),
        sqlite_where=sa.text("job_id IS NOT NULL"),
    )

    op.create_table(
        "application_status_history",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("previous_status", sa.String(length=40), nullable=True),
        sa.Column("new_status", sa.String(length=40), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["application_id"], ["job_applications.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_application_status_history_application_id", "application_status_history", ["application_id"])
    op.create_index("ix_application_status_history_changed_at", "application_status_history", ["changed_at"])

    op.create_table(
        "application_follow_ups",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("completed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["application_id"], ["job_applications.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_application_follow_ups_application_id", "application_follow_ups", ["application_id"])
    op.create_index("ix_application_follow_ups_due_date", "application_follow_ups", ["due_date"])

    op.create_table(
        "interviews",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("interview_round", sa.String(length=120), nullable=False),
        sa.Column("interview_type", sa.String(length=80), nullable=True),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("meeting_link", sa.String(length=1000), nullable=True),
        sa.Column("interviewer", sa.String(length=200), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("feedback", sa.Text(), nullable=True),
        sa.Column("result", sa.String(length=40), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["application_id"], ["job_applications.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_interviews_application_id", "interviews", ["application_id"])
    op.create_index("ix_interviews_scheduled_at", "interviews", ["scheduled_at"])


def downgrade() -> None:
    op.drop_index("ix_interviews_scheduled_at", table_name="interviews")
    op.drop_index("ix_interviews_application_id", table_name="interviews")
    op.drop_table("interviews")

    op.drop_index("ix_application_follow_ups_due_date", table_name="application_follow_ups")
    op.drop_index("ix_application_follow_ups_application_id", table_name="application_follow_ups")
    op.drop_table("application_follow_ups")

    op.drop_index("ix_application_status_history_changed_at", table_name="application_status_history")
    op.drop_index("ix_application_status_history_application_id", table_name="application_status_history")
    op.drop_table("application_status_history")

    op.drop_index("uq_job_applications_user_job", table_name="job_applications")
    op.drop_index("ix_job_applications_user_status", table_name="job_applications")
    op.drop_index("ix_job_applications_application_date", table_name="job_applications")
    op.drop_index("ix_job_applications_application_status", table_name="job_applications")
    op.drop_index("ix_job_applications_tailored_resume_id", table_name="job_applications")
    op.drop_index("ix_job_applications_job_id", table_name="job_applications")
    op.drop_index("ix_job_applications_user_id", table_name="job_applications")
    op.drop_table("job_applications")
