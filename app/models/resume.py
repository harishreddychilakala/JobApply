"""Resume and AI resume extraction ORM models."""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base

if TYPE_CHECKING:
    from app.models.user import User

# Use PostgreSQL JSONB on Neon/Postgres and standard JSON on SQLite (unit tests).
JSONB_COMPAT = JSON().with_variant(JSONB(), "postgresql")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Resume(Base):
    """Metadata record for an uploaded original resume stored privately."""

    __tablename__ = "resumes"
    __table_args__ = (
        UniqueConstraint("user_id", "file_hash", name="uq_resumes_user_file_hash"),
        CheckConstraint("file_size > 0", name="ck_resumes_file_size_positive"),
        CheckConstraint("file_type IN ('pdf', 'docx')", name="ck_resumes_file_type_allowed"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    file_type: Mapped[str] = mapped_column(String(16), nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False)
    file_hash: Mapped[str] = mapped_column(String(64), index=True, nullable=False)

    parsing_status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    ai_analysis_status: Mapped[str] = mapped_column(
        String(32), default="not_started", nullable=False
    )
    is_master_resume: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )

    user: Mapped["User"] = relationship(back_populates="resumes")
    extractions: Mapped[list["ResumeExtraction"]] = relationship(
        back_populates="resume",
        cascade="all, delete-orphan",
        order_by="desc(ResumeExtraction.created_at), desc(ResumeExtraction.id)",
    )


# Enforce at most one active master resume per user on both PostgreSQL and SQLite.
Index(
    "uq_resumes_single_master_per_user",
    Resume.user_id,
    unique=True,
    postgresql_where=Resume.is_master_resume.is_(True),
    sqlite_where=Resume.is_master_resume.is_(True),
)


class ResumeExtraction(Base):
    """Structured AI extraction snapshot produced from an uploaded resume."""

    __tablename__ = "resume_extractions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    resume_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("resumes.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    extracted_profile: Mapped[dict[str, Any]] = mapped_column(
        JSONB_COMPAT, default=dict, nullable=False
    )
    extraction_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    extraction_status: Mapped[str] = mapped_column(String(32), default="completed", nullable=False)
    extraction_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )

    resume: Mapped["Resume"] = relationship(back_populates="extractions")
