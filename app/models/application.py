"""Application management and tracking ORM models for Milestone 7."""

from datetime import date, datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base

APPLICATION_STATUSES = (
    "Interested",
    "Preparing",
    "Applied",
    "Online Assessment",
    "Interview",
    "Offer",
    "Rejected",
    "Withdrawn",
)

_STATUS_CHECK_SQL = (
    "application_status IN ("
    + ", ".join(f"'{s}'" for s in APPLICATION_STATUSES)
    + ")"
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class JobApplication(Base):
    """Tracks a saved or externally submitted job application for the owner."""

    __tablename__ = "job_applications"
    __table_args__ = (
        CheckConstraint(_STATUS_CHECK_SQL, name="ck_job_applications_status_allowed"),
        Index("ix_job_applications_user_status", "user_id", "application_status"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    job_id: Mapped[UUID | None] = mapped_column(
        Uuid(),
        ForeignKey("jobs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    tailored_resume_id: Mapped[UUID | None] = mapped_column(
        Uuid(),
        ForeignKey("tailored_resumes.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    company_name: Mapped[str] = mapped_column(String(255), nullable=False)
    job_title: Mapped[str] = mapped_column(String(300), nullable=False)
    job_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    application_status: Mapped[str] = mapped_column(
        String(40), default="Interested", index=True, nullable=False
    )
    employment_type: Mapped[str | None] = mapped_column(String(60), nullable=True)
    location: Mapped[str | None] = mapped_column(String(300), nullable=True)
    application_date: Mapped[date | None] = mapped_column(Date, index=True, nullable=True)
    deadline: Mapped[date | None] = mapped_column(Date, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )

    status_history: Mapped[list["ApplicationStatusHistory"]] = relationship(
        back_populates="application",
        cascade="all, delete-orphan",
        order_by="desc(ApplicationStatusHistory.changed_at)",
    )
    follow_ups: Mapped[list["ApplicationFollowUp"]] = relationship(
        back_populates="application",
        cascade="all, delete-orphan",
        order_by="ApplicationFollowUp.due_date.asc().nullslast(), desc(ApplicationFollowUp.created_at)",
    )
    interviews: Mapped[list["Interview"]] = relationship(
        back_populates="application",
        cascade="all, delete-orphan",
        order_by="Interview.scheduled_at.asc().nullslast(), desc(Interview.created_at)",
    )


# Prevent duplicate application records for the same discovered job per user.
Index(
    "uq_job_applications_user_job",
    JobApplication.user_id,
    JobApplication.job_id,
    unique=True,
    postgresql_where=JobApplication.job_id.is_not(None),
    sqlite_where=JobApplication.job_id.is_not(None),
)


class ApplicationStatusHistory(Base):
    """Immutable audit log of every application status transition."""

    __tablename__ = "application_status_history"

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    application_id: Mapped[UUID] = mapped_column(
        Uuid(),
        ForeignKey("job_applications.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    previous_status: Mapped[str | None] = mapped_column(String(40), nullable=True)
    new_status: Mapped[str] = mapped_column(String(40), nullable=False)
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, index=True, nullable=False
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    application: Mapped["JobApplication"] = relationship(back_populates="status_history")


class ApplicationFollowUp(Base):
    """Action item or follow-up reminder tied to an application."""

    __tablename__ = "application_follow_ups"

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    application_id: Mapped[UUID] = mapped_column(
        Uuid(),
        ForeignKey("job_applications.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    due_date: Mapped[date | None] = mapped_column(Date, index=True, nullable=True)
    completed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )

    application: Mapped["JobApplication"] = relationship(back_populates="follow_ups")


class Interview(Base):
    """Interview round schedule, notes, feedback, and outcome."""

    __tablename__ = "interviews"

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    application_id: Mapped[UUID] = mapped_column(
        Uuid(),
        ForeignKey("job_applications.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    interview_round: Mapped[str] = mapped_column(String(120), nullable=False)
    interview_type: Mapped[str | None] = mapped_column(String(80), nullable=True)
    scheduled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), index=True, nullable=True
    )
    meeting_link: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    interviewer: Mapped[str | None] = mapped_column(String(200), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    feedback: Mapped[str | None] = mapped_column(Text, nullable=True)
    result: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )

    application: Mapped["JobApplication"] = relationship(back_populates="interviews")
