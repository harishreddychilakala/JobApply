"""Agent configuration ORM model extended non-destructively for Milestone 9."""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, Float, ForeignKey, Integer, JSON, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base

if TYPE_CHECKING:
    from app.models.user import User

JSONB_COMPAT = JSON().with_variant(JSONB(), "postgresql")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class AgentSettings(Base):
    """Stores autonomous agent configuration and safety guardrails (disabled by default)."""

    __tablename__ = "agent_settings"
    __table_args__ = (
        CheckConstraint(
            "search_frequency_hours >= 1 AND search_frequency_hours <= 168",
            name="ck_agent_settings_frequency_range",
        ),
        CheckConstraint(
            "daily_application_limit >= 1 AND daily_application_limit <= 200",
            name="ck_agent_settings_daily_limit_range",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        unique=True,
        index=True,
        nullable=False,
    )

    search_frequency_hours: Mapped[int] = mapped_column(Integer, default=6, nullable=False)
    daily_application_limit: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    application_mode: Mapped[str] = mapped_column(String(30), default="autonomous", nullable=False)
    auto_tailor_resume: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    maintain_master_resume: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    save_resume_versions: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_agent_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    discovery_schedule_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )

    # Milestone 9 autonomous application policy fields (all safe defaults; agent stays disabled).
    is_agent_paused: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    autonomous_min_match_score: Mapped[float] = mapped_column(Float, default=70.0, nullable=False)
    allowed_employment_types: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    allowed_workplace_types: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    allowed_job_sources: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    excluded_companies: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    excluded_job_titles: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    preferred_locations_override: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    min_salary_override: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_salary_override: Mapped[int | None] = mapped_column(Integer, nullable=True)
    resume_selection_policy: Mapped[str] = mapped_column(String(40), default="tailor_master", nullable=False)
    max_submission_retries: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    active_window_start_hour: Mapped[int | None] = mapped_column(Integer, nullable=True)
    active_window_end_hour: Mapped[int | None] = mapped_column(Integer, nullable=True)
    verified_answer_policies: Mapped[dict[str, Any]] = mapped_column(JSONB_COMPAT, default=dict, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )

    user: Mapped["User"] = relationship(back_populates="agent_settings")
