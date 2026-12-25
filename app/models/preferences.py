"""Job preferences ORM model."""

from datetime import datetime, timezone
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, JSON, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base

if TYPE_CHECKING:
    from app.models.user import User


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class JobPreferences(Base):
    """Target role, location, compensation, and match-threshold preferences."""

    __tablename__ = "job_preferences"
    __table_args__ = (
        CheckConstraint(
            "minimum_match_score >= 0 AND minimum_match_score <= 100",
            name="ck_job_preferences_match_score_range",
        ),
        CheckConstraint(
            "minimum_salary IS NULL OR minimum_salary >= 0",
            name="ck_job_preferences_min_salary_non_negative",
        ),
        CheckConstraint(
            "maximum_salary IS NULL OR maximum_salary >= 0",
            name="ck_job_preferences_max_salary_non_negative",
        ),
        CheckConstraint(
            "minimum_salary IS NULL OR maximum_salary IS NULL OR maximum_salary >= minimum_salary",
            name="ck_job_preferences_salary_range",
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

    desired_roles: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    preferred_job_types: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    preferred_locations: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    preferred_work_modes: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    preferred_technologies: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)

    minimum_salary: Mapped[int | None] = mapped_column(Integer, nullable=True)
    maximum_salary: Mapped[int | None] = mapped_column(Integer, nullable=True)
    salary_currency: Mapped[str] = mapped_column(String(10), default="USD", nullable=False)
    minimum_match_score: Mapped[int] = mapped_column(Integer, default=70, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )

    user: Mapped["User"] = relationship(back_populates="job_preferences")
