"""TailoredResume ORM model for Milestone 6 AI Resume Tailoring Engine."""

from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base
from app.models.job import Job
from app.models.resume import Resume

JSONB_COMPAT = JSON().with_variant(JSONB(), "postgresql")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class TailoredResume(Base):
    """Versioned tailored resume tied to a confirmed master resume and a target job."""

    __tablename__ = "tailored_resumes"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "master_resume_id",
            "job_id",
            "version_number",
            name="uq_tailored_resumes_version",
        ),
        CheckConstraint("version_number >= 1", name="ck_tailored_resumes_version_positive"),
        CheckConstraint(
            "tailoring_status IN ('draft', 'approved', 'failed')",
            name="ck_tailored_resumes_status_allowed",
        ),
        Index("ix_tailored_resumes_user_job_ver", "user_id", "job_id", "version_number"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    master_resume_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("resumes.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    job_id: Mapped[UUID] = mapped_column(
        Uuid(),
        ForeignKey("jobs.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    job_match_id: Mapped[UUID | None] = mapped_column(
        Uuid(),
        ForeignKey("job_matches.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    version_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    tailoring_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    tailoring_status: Mapped[str] = mapped_column(String(32), default="draft", nullable=False)

    tailored_content: Mapped[dict[str, Any]] = mapped_column(
        JSONB_COMPAT, default=dict, nullable=False
    )
    tailoring_analysis: Mapped[dict[str, Any]] = mapped_column(
        JSONB_COMPAT, default=dict, nullable=False
    )

    source_content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    job_content_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )

    master_resume: Mapped["Resume"] = relationship()
    job: Mapped["Job"] = relationship()
