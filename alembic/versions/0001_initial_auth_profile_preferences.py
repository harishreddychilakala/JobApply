"""Initial Milestone 2 schema: auth, profile, skills, preferences, agent settings.

Revision ID: 0001_initial_m2_schema
Revises:
Create Date: 2026-12-21 22:32:00.000000
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0001_initial_m2_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    op.create_table(
        "revoked_tokens",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("jti", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_revoked_tokens_jti", "revoked_tokens", ["jti"], unique=True)
    op.create_index("ix_revoked_tokens_expires_at", "revoked_tokens", ["expires_at"], unique=False)

    op.create_table(
        "user_profiles",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("full_name", sa.String(length=150), nullable=True),
        sa.Column("phone_number", sa.String(length=40), nullable=True),
        sa.Column("country", sa.String(length=100), nullable=True),
        sa.Column("state", sa.String(length=100), nullable=True),
        sa.Column("city", sa.String(length=100), nullable=True),
        sa.Column("university", sa.String(length=200), nullable=True),
        sa.Column("degree", sa.String(length=150), nullable=True),
        sa.Column("specialization", sa.String(length=150), nullable=True),
        sa.Column("graduation_year", sa.Integer(), nullable=True),
        sa.Column("current_status", sa.String(length=100), nullable=True),
        sa.Column("experience_level", sa.String(length=100), nullable=True),
        sa.Column("linkedin_url", sa.String(length=500), nullable=True),
        sa.Column("github_url", sa.String(length=500), nullable=True),
        sa.Column("portfolio_url", sa.String(length=500), nullable=True),
        sa.Column("certifications", sa.JSON(), nullable=False),
        sa.Column("languages", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_user_profiles_user_id", "user_profiles", ["user_id"], unique=True)

    op.create_table(
        "user_skills",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("skill_name", sa.String(length=120), nullable=False),
        sa.Column("skill_category", sa.String(length=100), nullable=True),
        sa.Column("proficiency_level", sa.String(length=50), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_user_skills_user_id", "user_skills", ["user_id"], unique=False)
    op.create_index(
        "uq_user_skills_user_lower_name",
        "user_skills",
        ["user_id", sa.text("lower(skill_name)")],
        unique=True,
    )

    op.create_table(
        "job_preferences",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("desired_roles", sa.JSON(), nullable=False),
        sa.Column("preferred_job_types", sa.JSON(), nullable=False),
        sa.Column("preferred_locations", sa.JSON(), nullable=False),
        sa.Column("preferred_work_modes", sa.JSON(), nullable=False),
        sa.Column("preferred_technologies", sa.JSON(), nullable=False),
        sa.Column("minimum_salary", sa.Integer(), nullable=True),
        sa.Column("maximum_salary", sa.Integer(), nullable=True),
        sa.Column("salary_currency", sa.String(length=10), nullable=False, server_default="USD"),
        sa.Column("minimum_match_score", sa.Integer(), nullable=False, server_default="70"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "minimum_match_score >= 0 AND minimum_match_score <= 100",
            name="ck_job_preferences_match_score_range",
        ),
        sa.CheckConstraint(
            "minimum_salary IS NULL OR minimum_salary >= 0",
            name="ck_job_preferences_min_salary_non_negative",
        ),
        sa.CheckConstraint(
            "maximum_salary IS NULL OR maximum_salary >= 0",
            name="ck_job_preferences_max_salary_non_negative",
        ),
        sa.CheckConstraint(
            "minimum_salary IS NULL OR maximum_salary IS NULL OR maximum_salary >= minimum_salary",
            name="ck_job_preferences_salary_range",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_job_preferences_user_id", "job_preferences", ["user_id"], unique=True)

    op.create_table(
        "agent_settings",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("search_frequency_hours", sa.Integer(), nullable=False, server_default="6"),
        sa.Column("daily_application_limit", sa.Integer(), nullable=False, server_default="10"),
        sa.Column(
            "application_mode", sa.String(length=30), nullable=False, server_default="autonomous"
        ),
        sa.Column("auto_tailor_resume", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("maintain_master_resume", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("save_resume_versions", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("is_agent_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "search_frequency_hours >= 1 AND search_frequency_hours <= 168",
            name="ck_agent_settings_frequency_range",
        ),
        sa.CheckConstraint(
            "daily_application_limit >= 1 AND daily_application_limit <= 200",
            name="ck_agent_settings_daily_limit_range",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_agent_settings_user_id", "agent_settings", ["user_id"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_agent_settings_user_id", table_name="agent_settings")
    op.drop_table("agent_settings")

    op.drop_index("ix_job_preferences_user_id", table_name="job_preferences")
    op.drop_table("job_preferences")

    op.drop_index("uq_user_skills_user_lower_name", table_name="user_skills")
    op.drop_index("ix_user_skills_user_id", table_name="user_skills")
    op.drop_table("user_skills")

    op.drop_index("ix_user_profiles_user_id", table_name="user_profiles")
    op.drop_table("user_profiles")

    op.drop_index("ix_revoked_tokens_expires_at", table_name="revoked_tokens")
    op.drop_index("ix_revoked_tokens_jti", table_name="revoked_tokens")
    op.drop_table("revoked_tokens")

    op.drop_index("ix_users_email", table_name="users")
    op.drop_table("users")
