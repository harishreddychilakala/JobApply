"""JobRequirements and JobMatch ORM models for Milestone 5 AI Matching & Ranking Engine."""

from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base
from app.models.job import Job

JSONB_COMPAT = JSON().with_variant(JSONB(), "postgresql")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class JobRequirements(Base):
    """Cached structured requirements extracted from a job description via Gemini."""

    __tablename__ = "job_requirements"

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    job_id: Mapped[UUID] = mapped_column(
        Uuid(),
        ForeignKey("jobs.id", ondelete="CASCADE"),
        unique=True,
        index=True,
        nullable=False,
    )
    content_hash: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    extraction_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    extraction_status: Mapped[str] = mapped_column(String(32), default="completed", nullable=False)
    extraction_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    requirements_data: Mapped[dict[str, Any]] = mapped_column(
        JSONB_COMPAT, default=dict, nullable=False
    )

    extracted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )

    job: Mapped["Job"] = relationship()


class JobMatch(Base):
    """Versioned, explainable match evaluation comparing a job to a confirmed master resume."""

    __tablename__ = "job_matches"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "job_id",
            "resume_id",
            "algorithm_version",
            "input_hash",
            name="uq_job_matches_eval_fingerprint",
        ),
        CheckConstraint(
            "overall_score >= 0 AND overall_score <= 100",
            name="ck_job_matches_score_range",
        ),
        CheckConstraint(
            "eligibility_status IN ('meets_requirements', 'potentially_eligible', 'does_not_meet_mandatory', 'insufficient_information')",
            name="ck_job_matches_eligibility_allowed",
        ),
        Index("ix_job_matches_user_latest_score", "user_id", "is_latest", "overall_score"),
        Index("ix_job_matches_user_job_latest", "user_id", "job_id", "is_latest"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    job_id: Mapped[UUID] = mapped_column(
        Uuid(),
        ForeignKey("jobs.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    resume_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("resumes.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    resume_extraction_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("resume_extractions.id", ondelete="SET NULL"),
        nullable=True,
    )

    algorithm_version: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    input_hash: Mapped[str] = mapped_column(String(64), index=True, nullable=False)

    overall_score: Mapped[float] = mapped_column(Float, nullable=False)
    score_breakdown: Mapped[dict[str, Any]] = mapped_column(
        JSONB_COMPAT, default=dict, nullable=False
    )
    eligibility_status: Mapped[str] = mapped_column(String(40), nullable=False)
    eligibility_reasons: Mapped[list[str]] = mapped_column(
        JSONB_COMPAT, default=list, nullable=False
    )
    matched_skills: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    missing_skills: Mapped[dict[str, Any]] = mapped_column(
        JSONB_COMPAT, default=dict, nullable=False
    )
    explanation: Mapped[str] = mapped_column(Text, nullable=False)

    is_latest: Mapped[bool] = mapped_column(Boolean, default=True, index=True, nullable=False)
    evaluated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, index=True, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )

    job: Mapped["Job"] = relationship()
