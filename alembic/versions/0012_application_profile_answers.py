"""M14.1 schema: centralized application profile answers and genuine referral records.

Revision ID: 0012_application_profile_answers
Revises: 0011_unified_agent_orchestration
Create Date: 2026-12-24 18:15:00.000000
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0012_application_profile_answers"
down_revision: str | None = "0011_unified_agent_orchestration"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "application_profile_answers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("section", sa.String(length=50), nullable=False),
        sa.Column("field_name", sa.String(length=100), nullable=False),
        sa.Column("country_scope", sa.String(length=10), server_default="", nullable=False),
        sa.Column("value_text", sa.Text(), nullable=True),
        sa.Column("confirmation_status", sa.String(length=30), server_default="unconfirmed", nullable=False),
        sa.Column("is_sensitive", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("allow_autonomous_reuse", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("source", sa.String(length=120), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "section IN ('personal_information', 'employment_information', 'work_authorization', "
            "'military_background', 'referrals_references', 'education_certifications', "
            "'preferences_availability', 'voluntary_demographics')",
            name="ck_app_profile_answers_section",
        ),
        sa.CheckConstraint(
            "confirmation_status IN ('confirmed', 'unconfirmed', 'unknown', 'prefer_not_to_disclose', 'not_applicable')",
            name="ck_app_profile_answers_confirm_status",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id",
            "field_name",
            "country_scope",
            name="uq_app_profile_answers_user_field_country",
        ),
    )
    op.create_index("ix_application_profile_answers_user_id", "application_profile_answers", ["user_id"])
    op.create_index("ix_app_profile_answers_user_section", "application_profile_answers", ["user_id", "section"])

    op.create_table(
        "application_referral_records",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("company_name", sa.String(length=255), nullable=False),
        sa.Column("referrer_name", sa.String(length=255), nullable=False),
        sa.Column("referrer_relationship", sa.String(length=120), nullable=True),
        sa.Column("referrer_email", sa.String(length=255), nullable=True),
        sa.Column("confirmation_status", sa.String(length=20), server_default="unconfirmed", nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "confirmation_status IN ('confirmed', 'unconfirmed')",
            name="ck_app_referrals_confirm_status",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_application_referral_records_user_id", "application_referral_records", ["user_id"])
    op.create_index("ix_app_referrals_user_company", "application_referral_records", ["user_id", "company_name"])


def downgrade() -> None:
    op.drop_table("application_referral_records")
    op.drop_table("application_profile_answers")
