"""Milestone 13 schema: unified agent workflows, events, checkpoints, feedback, and preference snapshots.

Revision ID: 0011_unified_agent_orchestration
Revises: 0010_career_intelligence
Create Date: 2026-12-23 17:00:00.000000
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0011_unified_agent_orchestration"
down_revision: str | None = "0010_career_intelligence"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_COMPAT = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "agent_workflows",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("workflow_type", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=30), server_default="pending", nullable=False),
        sa.Column("current_stage", sa.String(length=80), server_default="initialized", nullable=False),
        sa.Column("stages", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("input_params", JSON_COMPAT, server_default="{}", nullable=False),
        sa.Column("result_summary", JSON_COMPAT, server_default="{}", nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'waiting_for_input', 'completed', 'partially_completed', 'failed', 'cancelled')",
            name="ck_agent_workflows_status",
        ),
        sa.CheckConstraint(
            "workflow_type IN ('discover_jobs', 'evaluate_opportunities', 'prepare_application', 'research_company', 'prepare_interview', 'improve_roadmap', 'daily_summary', 'end_to_end')",
            name="ck_agent_workflows_type",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
    )
    op.create_index("ix_agent_workflows_user_id", "agent_workflows", ["user_id"])
    op.create_index("ix_agent_workflows_user_created", "agent_workflows", ["user_id", "created_at"])
    op.create_index("ix_agent_workflows_user_status", "agent_workflows", ["user_id", "status"])

    op.create_table(
        "agent_workflow_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=60), nullable=False),
        sa.Column("stage", sa.String(length=80), server_default="general", nullable=False),
        sa.Column("status", sa.String(length=30), server_default="info", nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("related_entity_id", sa.String(length=120), nullable=True),
        sa.Column("metadata_json", JSON_COMPAT, server_default="{}", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workflow_id"], ["agent_workflows.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_agent_workflow_events_workflow_id", "agent_workflow_events", ["workflow_id"])
    op.create_index("ix_agent_workflow_events_user_id", "agent_workflow_events", ["user_id"])
    op.create_index("ix_agent_wf_events_wf_seq", "agent_workflow_events", ["workflow_id", "sequence"])
    op.create_index("ix_agent_wf_events_user_created", "agent_workflow_events", ["user_id", "created_at"])

    op.create_table(
        "agent_workflow_checkpoints",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column("stage_key", sa.String(length=80), nullable=False),
        sa.Column("checkpoint_data", JSON_COMPAT, server_default="{}", nullable=False),
        sa.Column("is_safe_to_resume", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["workflow_id"], ["agent_workflows.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_agent_workflow_checkpoints_workflow_id", "agent_workflow_checkpoints", ["workflow_id"])

    op.create_table(
        "user_job_feedback",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(length=40), nullable=False),
        sa.Column("rejection_reason", sa.String(length=40), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "action IN ('shortlisted', 'rejected', 'saved', 'application_prepared', 'application_submitted', 'application_withdrawn', 'interview_received', 'offer_received')",
            name="ck_user_job_feedback_action",
        ),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_user_job_feedback_user_id", "user_job_feedback", ["user_id"])
    op.create_index("ix_user_job_feedback_job_id", "user_job_feedback", ["job_id"])
    op.create_index("ix_user_job_feedback_user_job", "user_job_feedback", ["user_id", "job_id"])

    op.create_table(
        "agent_preference_snapshots",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("daily_summary_enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("summary_frequency_hours", sa.Integer(), server_default="24", nullable=False),
        sa.Column("feedback_enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("learned_company_adjustments", JSON_COMPAT, server_default="{}", nullable=False),
        sa.Column("learned_role_adjustments", JSON_COMPAT, server_default="{}", nullable=False),
        sa.Column("last_summary_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id"),
    )
    op.create_index("ix_agent_preference_snapshots_user_id", "agent_preference_snapshots", ["user_id"])


def downgrade() -> None:
    op.drop_table("agent_preference_snapshots")
    op.drop_table("user_job_feedback")
    op.drop_table("agent_workflow_checkpoints")
    op.drop_table("agent_workflow_events")
    op.drop_table("agent_workflows")
