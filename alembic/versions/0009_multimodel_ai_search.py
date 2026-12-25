"""Milestone 11 schema: AI search sessions, SSE events, provider usage, and resume classification cache.

Revision ID: 0009_multimodel_ai_search
Revises: 0008_notifications_monitoring
Create Date: 2026-12-22 17:50:00.000000
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0009_multimodel_ai_search"
down_revision: str | None = "0008_notifications_monitoring"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_COMPAT = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "ai_search_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=30), server_default="pending", nullable=False),
        sa.Column("search_provider", sa.String(length=40), server_default="none", nullable=False),
        sa.Column(
            "current_stage",
            sa.String(length=60),
            server_default="understanding_preferences",
            nullable=False,
        ),
        sa.Column("search_criteria", JSON_COMPAT, server_default="{}", nullable=False),
        sa.Column("stages", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("result_job_ids", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("result_summaries", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("discovered_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("new_jobs_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("duplicate_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("matched_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'partial_failure', 'failed', 'cancelled')",
            name="ck_ai_search_sessions_status_allowed",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ai_search_sessions_user_id", "ai_search_sessions", ["user_id"])
    op.create_index("ix_ai_search_sessions_status", "ai_search_sessions", ["status"])
    op.create_index(
        "ix_ai_search_sessions_user_created",
        "ai_search_sessions",
        ["user_id", "created_at"],
    )

    op.create_table(
        "ai_search_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("stage", sa.String(length=60), nullable=False),
        sa.Column("event_type", sa.String(length=50), nullable=False),
        sa.Column("status", sa.String(length=30), server_default="info", nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("payload", JSON_COMPAT, server_default="{}", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["ai_search_sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ai_search_events_session_id", "ai_search_events", ["session_id"])
    op.create_index(
        "ix_ai_search_events_session_seq",
        "ai_search_events",
        ["session_id", "sequence"],
    )

    op.create_table(
        "ai_provider_usage",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=True),
        sa.Column("provider", sa.String(length=40), nullable=False),
        sa.Column("model", sa.String(length=120), nullable=False),
        sa.Column("operation", sa.String(length=80), nullable=False),
        sa.Column("success", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("latency_ms", sa.Float(), server_default="0.0", nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("error_type", sa.String(length=100), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["ai_search_sessions.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ai_provider_usage_user_id", "ai_provider_usage", ["user_id"])
    op.create_index("ix_ai_provider_usage_provider", "ai_provider_usage", ["provider"])
    op.create_index(
        "ix_ai_provider_usage_user_created",
        "ai_provider_usage",
        ["user_id", "created_at"],
    )

    op.create_table(
        "resume_classification_cache",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("resume_id", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=120), nullable=False),
        sa.Column("classification_data", JSON_COMPAT, server_default="{}", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["resume_id"], ["resumes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id",
            "resume_id",
            "content_hash",
            "model",
            name="uq_resume_class_cache_key",
        ),
    )
    op.create_index(
        "ix_resume_classification_cache_user_id",
        "resume_classification_cache",
        ["user_id"],
    )
    op.create_index(
        "ix_resume_classification_cache_resume_id",
        "resume_classification_cache",
        ["resume_id"],
    )
    op.create_index(
        "ix_resume_classification_cache_content_hash",
        "resume_classification_cache",
        ["content_hash"],
    )


def downgrade() -> None:
    op.drop_table("resume_classification_cache")
    op.drop_table("ai_provider_usage")
    op.drop_table("ai_search_events")
    op.drop_table("ai_search_sessions")
