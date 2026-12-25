"""Milestone 9 schema: autonomous application engine tables and agent policy columns.

Revision ID: 0007_autonomous_applications
Revises: 0006_application_tracking
Create Date: 2026-12-22 14:35:00.000000
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0007_autonomous_applications"
down_revision: str | None = "0006_application_tracking"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_COMPAT = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")

_ATTEMPT_STATE_SQL = (
    "state IN ('queued', 'eligibility_check', 'resume_preparation', 'question_extraction', "
    "'awaiting_user_input', 'ready_to_submit', 'submitting', 'submitted', 'failed', "
    "'manual_action_required', 'cancelled')"
)
_RUN_STATUS_SQL = "status IN ('running', 'completed', 'paused', 'stopped', 'failed')"


def upgrade() -> None:
    # Non-destructive policy columns on agent_settings (agent remains disabled by default).
    op.add_column(
        "agent_settings",
        sa.Column("is_agent_paused", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column(
        "agent_settings",
        sa.Column("autonomous_min_match_score", sa.Float(), server_default="70.0", nullable=False),
    )
    op.add_column(
        "agent_settings",
        sa.Column("allowed_employment_types", JSON_COMPAT, server_default="[]", nullable=False),
    )
    op.add_column(
        "agent_settings",
        sa.Column("allowed_workplace_types", JSON_COMPAT, server_default="[]", nullable=False),
    )
    op.add_column(
        "agent_settings",
        sa.Column("allowed_job_sources", JSON_COMPAT, server_default="[]", nullable=False),
    )
    op.add_column(
        "agent_settings",
        sa.Column("excluded_companies", JSON_COMPAT, server_default="[]", nullable=False),
    )
    op.add_column(
        "agent_settings",
        sa.Column("excluded_job_titles", JSON_COMPAT, server_default="[]", nullable=False),
    )
    op.add_column(
        "agent_settings",
        sa.Column("preferred_locations_override", JSON_COMPAT, server_default="[]", nullable=False),
    )
    op.add_column("agent_settings", sa.Column("min_salary_override", sa.Integer(), nullable=True))
    op.add_column("agent_settings", sa.Column("max_salary_override", sa.Integer(), nullable=True))
    op.add_column(
        "agent_settings",
        sa.Column(
            "resume_selection_policy",
            sa.String(length=40),
            server_default="tailor_master",
            nullable=False,
        ),
    )
    op.add_column(
        "agent_settings",
        sa.Column("max_submission_retries", sa.Integer(), server_default="1", nullable=False),
    )
    op.add_column("agent_settings", sa.Column("active_window_start_hour", sa.Integer(), nullable=True))
    op.add_column("agent_settings", sa.Column("active_window_end_hour", sa.Integer(), nullable=True))
    op.add_column(
        "agent_settings",
        sa.Column("verified_answer_policies", JSON_COMPAT, server_default="{}", nullable=False),
    )

    op.create_table(
        "application_agent_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("trigger_type", sa.String(length=20), server_default="manual", nullable=False),
        sa.Column("status", sa.String(length=30), server_default="running", nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("evaluated_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("queued_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("submitted_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("manual_action_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("awaiting_input_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("skipped_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("failed_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("summary", JSON_COMPAT, server_default="{}", nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.CheckConstraint(_RUN_STATUS_SQL, name="ck_app_agent_runs_status_allowed"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_application_agent_runs_user_id", "application_agent_runs", ["user_id"])
    op.create_index(
        "ix_app_agent_runs_user_started", "application_agent_runs", ["user_id", "started_at"]
    )

    op.create_table(
        "application_attempts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("agent_run_id", sa.Uuid(), nullable=True),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("job_match_id", sa.Uuid(), nullable=True),
        sa.Column("tailored_resume_id", sa.Uuid(), nullable=True),
        sa.Column("job_application_id", sa.Uuid(), nullable=True),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("state", sa.String(length=40), server_default="queued", nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("adapter_authorized", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("eligibility_passed", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("eligibility_reasons", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("external_confirmation_id", sa.String(length=255), nullable=True),
        sa.Column("submission_result", JSON_COMPAT, server_default="{}", nullable=False),
        sa.Column(
            "requires_status_verification",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("retry_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(_ATTEMPT_STATE_SQL, name="ck_app_attempts_state_allowed"),
        sa.CheckConstraint("retry_count >= 0", name="ck_app_attempts_retry_non_negative"),
        sa.ForeignKeyConstraint(["agent_run_id"], ["application_agent_runs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["job_application_id"], ["job_applications.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["job_match_id"], ["job_matches.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tailored_resume_id"], ["tailored_resumes.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
    )
    op.create_index("ix_application_attempts_user_id", "application_attempts", ["user_id"])
    op.create_index("ix_application_attempts_agent_run_id", "application_attempts", ["agent_run_id"])
    op.create_index("ix_application_attempts_job_id", "application_attempts", ["job_id"])
    op.create_index("ix_application_attempts_provider", "application_attempts", ["provider"])
    op.create_index("ix_application_attempts_state", "application_attempts", ["state"])
    op.create_index("ix_application_attempts_idempotency_key", "application_attempts", ["idempotency_key"])
    op.create_index("ix_app_attempts_user_state", "application_attempts", ["user_id", "state"])
    op.create_index("ix_app_attempts_user_submitted", "application_attempts", ["user_id", "submitted_at"])
    op.create_index("ix_app_attempts_user_job", "application_attempts", ["user_id", "job_id"])

    op.create_table(
        "application_questions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("attempt_id", sa.Uuid(), nullable=False),
        sa.Column("question_key", sa.String(length=120), nullable=False),
        sa.Column("question_text", sa.Text(), nullable=False),
        sa.Column("category", sa.String(length=50), server_default="other", nullable=False),
        sa.Column("is_required", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("is_sensitive", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("options", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["attempt_id"], ["application_attempts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_application_questions_attempt_id", "application_questions", ["attempt_id"])

    op.create_table(
        "application_answers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("question_id", sa.Uuid(), nullable=False),
        sa.Column("attempt_id", sa.Uuid(), nullable=False),
        sa.Column("answer_text", sa.Text(), nullable=True),
        sa.Column("answer_source", sa.String(length=40), server_default="unresolved", nullable=False),
        sa.Column("confidence", sa.String(length=30), server_default="missing", nullable=False),
        sa.Column("needs_user_review", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("user_confirmed", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["attempt_id"], ["application_attempts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["question_id"], ["application_questions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("question_id"),
    )
    op.create_index("ix_application_answers_attempt_id", "application_answers", ["attempt_id"])
    op.create_index("ix_application_answers_question_id", "application_answers", ["question_id"])

    op.create_table(
        "application_execution_logs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("attempt_id", sa.Uuid(), nullable=False),
        sa.Column("agent_run_id", sa.Uuid(), nullable=True),
        sa.Column("from_state", sa.String(length=40), nullable=True),
        sa.Column("to_state", sa.String(length=40), nullable=False),
        sa.Column("event_type", sa.String(length=60), server_default="state_transition", nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("metadata_json", JSON_COMPAT, server_default="{}", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["agent_run_id"], ["application_agent_runs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["attempt_id"], ["application_attempts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_application_execution_logs_attempt_id", "application_execution_logs", ["attempt_id"])
    op.create_index("ix_application_execution_logs_created_at", "application_execution_logs", ["created_at"])


def downgrade() -> None:
    op.drop_table("application_execution_logs")
    op.drop_table("application_answers")
    op.drop_table("application_questions")
    op.drop_table("application_attempts")
    op.drop_table("application_agent_runs")

    for col in (
        "verified_answer_policies",
        "active_window_end_hour",
        "active_window_start_hour",
        "max_submission_retries",
        "resume_selection_policy",
        "max_salary_override",
        "min_salary_override",
        "preferred_locations_override",
        "excluded_job_titles",
        "excluded_companies",
        "allowed_job_sources",
        "allowed_workplace_types",
        "allowed_employment_types",
        "autonomous_min_match_score",
        "is_agent_paused",
    ):
        op.drop_column("agent_settings", col)
