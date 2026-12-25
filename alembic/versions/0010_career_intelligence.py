"""Milestone 12 schema: Career Intelligence, Roadmaps, Skill Gaps, Demand, Company Research, Learning & Interviews.

Revision ID: 0010_career_intelligence
Revises: 0009_multimodel_ai_search
Create Date: 2026-12-23 16:45:00.000000
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0010_career_intelligence"
down_revision: str | None = "0009_multimodel_ai_search"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_COMPAT = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "career_profiles",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("long_term_goals", sa.Text(), nullable=True),
        sa.Column("preferred_industries", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("target_timeline_months", sa.Integer(), server_default="6", nullable=False),
        sa.Column("include_internships", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("include_fresher", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id"),
    )
    op.create_index("ix_career_profiles_user_id", "career_profiles", ["user_id"])

    op.create_table(
        "career_targets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("role_name", sa.String(length=200), nullable=False),
        sa.Column("category", sa.String(length=100), nullable=True),
        sa.Column("priority", sa.Integer(), server_default="1", nullable=False),
        sa.Column("target_timeline_months", sa.Integer(), server_default="6", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "role_name", name="uq_career_targets_user_role"),
    )
    op.create_index("ix_career_targets_user_id", "career_targets", ["user_id"])

    op.create_table(
        "career_roadmaps",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=True),
        sa.Column("target_role", sa.String(length=200), nullable=False),
        sa.Column("version_number", sa.Integer(), server_default="1", nullable=False),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column("current_assessment", sa.Text(), server_default="", nullable=False),
        sa.Column("required_skills", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("existing_strengths", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("skill_gaps", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("recommended_projects", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("suggested_certifications", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("progress_percent", sa.Float(), server_default="0.0", nullable=False),
        sa.Column("generation_model", sa.String(length=120), nullable=True),
        sa.Column("source_content_hash", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('active', 'paused', 'completed', 'archived')",
            name="ck_career_roadmaps_status",
        ),
        sa.ForeignKeyConstraint(["target_id"], ["career_targets.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_career_roadmaps_user_id", "career_roadmaps", ["user_id"])
    op.create_index("ix_career_roadmaps_user_role", "career_roadmaps", ["user_id", "target_role"])

    op.create_table(
        "career_roadmap_milestones",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("roadmap_id", sa.Uuid(), nullable=False),
        sa.Column("phase", sa.String(length=30), nullable=False),
        sa.Column("order_index", sa.Integer(), server_default="0", nullable=False),
        sa.Column("title", sa.String(length=250), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("skills_covered", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("exercises", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("estimated_period", sa.String(length=80), nullable=True),
        sa.Column("is_completed", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "phase IN ('foundation', 'intermediate', 'advanced', 'projects', 'interview_prep', 'job_readiness')",
            name="ck_roadmap_milestones_phase",
        ),
        sa.ForeignKeyConstraint(["roadmap_id"], ["career_roadmaps.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_career_roadmap_milestones_roadmap_id", "career_roadmap_milestones", ["roadmap_id"])

    op.create_table(
        "skill_gap_analyses",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=True),
        sa.Column("target_role", sa.String(length=200), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("demonstrated_skills", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("partially_demonstrated_skills", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("missing_skills", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("summary", sa.Text(), server_default="", nullable=False),
        sa.Column("generation_model", sa.String(length=120), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["target_id"], ["career_targets.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_skill_gap_analyses_user_id", "skill_gap_analyses", ["user_id"])
    op.create_index("ix_skill_gap_analyses_content_hash", "skill_gap_analyses", ["content_hash"])
    op.create_index("ix_skill_gap_user_hash", "skill_gap_analyses", ["user_id", "content_hash"])

    op.create_table(
        "skill_demand_snapshots",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("target_role", sa.String(length=200), nullable=True),
        sa.Column("sample_size", sa.Integer(), server_default="0", nullable=False),
        sa.Column("date_range_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("date_range_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("skills_data", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_skill_demand_snapshots_user_id", "skill_demand_snapshots", ["user_id"])

    op.create_table(
        "company_research",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("company_name", sa.String(length=255), nullable=False),
        sa.Column("overview", sa.Text(), server_default="", nullable=False),
        sa.Column("industry", sa.String(length=150), nullable=True),
        sa.Column("career_page_url", sa.String(length=1000), nullable=True),
        sa.Column("engineering_teams", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("technologies", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("internship_opportunities", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("entry_level_opportunities", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("hiring_locations", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("interview_notes", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("source_urls", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("research_provider", sa.String(length=40), server_default="groq", nullable=False),
        sa.Column("is_saved", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("is_target", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("researched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_company_research_user_id", "company_research", ["user_id"])
    op.create_index("ix_company_research_user_name", "company_research", ["user_id", "company_name"])

    op.create_table(
        "learning_goals",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("roadmap_id", sa.Uuid(), nullable=True),
        sa.Column("skill_name", sa.String(length=120), nullable=False),
        sa.Column("title", sa.String(length=250), nullable=False),
        sa.Column("status", sa.String(length=30), server_default="not_started", nullable=False),
        sa.Column("completion_percent", sa.Float(), server_default="0.0", nullable=False),
        sa.Column("resources", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("linked_project", sa.String(length=200), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "manual_proficiency_confirmed",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("target_date", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('not_started', 'learning', 'practicing', 'project_implementation', 'completed')",
            name="ck_learning_goals_status",
        ),
        sa.ForeignKeyConstraint(["roadmap_id"], ["career_roadmaps.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_learning_goals_user_id", "learning_goals", ["user_id"])

    op.create_table(
        "learning_activities",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("goal_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("activity_type", sa.String(length=50), server_default="exercise", nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["goal_id"], ["learning_goals.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_learning_activities_goal_id", "learning_activities", ["goal_id"])
    op.create_index("ix_learning_activities_user_id", "learning_activities", ["user_id"])

    op.create_table(
        "interview_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=True),
        sa.Column("target_role", sa.String(length=200), nullable=False),
        sa.Column("session_mode", sa.String(length=25), server_default="prep_pack", nullable=False),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column("current_question_index", sa.Integer(), server_default="0", nullable=False),
        sa.Column("overall_feedback", JSON_COMPAT, server_default="{}", nullable=False),
        sa.Column("generation_model", sa.String(length=120), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "session_mode IN ('prep_pack', 'mock_interview')",
            name="ck_interview_sessions_mode",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'completed')",
            name="ck_interview_sessions_status",
        ),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_interview_sessions_user_id", "interview_sessions", ["user_id"])

    op.create_table(
        "interview_questions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("category", sa.String(length=30), server_default="technical", nullable=False),
        sa.Column("difficulty", sa.String(length=20), server_default="medium", nullable=False),
        sa.Column("topic", sa.String(length=150), server_default="General", nullable=False),
        sa.Column("question_text", sa.Text(), nullable=False),
        sa.Column("suggested_structure", sa.Text(), server_default="", nullable=False),
        sa.Column("evaluation_criteria", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("follow_up_questions", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("order_index", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["interview_sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_interview_questions_session_id", "interview_questions", ["session_id"])

    op.create_table(
        "interview_answers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("question_id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("answer_text", sa.Text(), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["question_id"], ["interview_questions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["session_id"], ["interview_sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("question_id"),
    )
    op.create_index("ix_interview_answers_session_id", "interview_answers", ["session_id"])

    op.create_table(
        "interview_feedback",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("answer_id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("technical_score", sa.Float(), server_default="0.0", nullable=False),
        sa.Column("clarity_score", sa.Float(), server_default="0.0", nullable=False),
        sa.Column("structure_score", sa.Float(), server_default="0.0", nullable=False),
        sa.Column("relevance_score", sa.Float(), server_default="0.0", nullable=False),
        sa.Column("depth_score", sa.Float(), server_default="0.0", nullable=False),
        sa.Column("communication_score", sa.Float(), server_default="0.0", nullable=False),
        sa.Column("strengths", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("missing_points", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("improvement_suggestions", JSON_COMPAT, server_default="[]", nullable=False),
        sa.Column("suggested_answer_structure", sa.Text(), server_default="", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["answer_id"], ["interview_answers.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["session_id"], ["interview_sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("answer_id"),
    )
    op.create_index("ix_interview_feedback_session_id", "interview_feedback", ["session_id"])


def downgrade() -> None:
    op.drop_table("interview_feedback")
    op.drop_table("interview_answers")
    op.drop_table("interview_questions")
    op.drop_table("interview_sessions")
    op.drop_table("learning_activities")
    op.drop_table("learning_goals")
    op.drop_table("company_research")
    op.drop_table("skill_demand_snapshots")
    op.drop_table("skill_gap_analyses")
    op.drop_table("career_roadmap_milestones")
    op.drop_table("career_roadmaps")
    op.drop_table("career_targets")
    op.drop_table("career_profiles")
