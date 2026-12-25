"""ORM models for M14.1 Centralized Application Profile & Answer Intelligence."""

from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base

PROFILE_SECTIONS = (
    "personal_information",
    "employment_information",
    "work_authorization",
    "military_background",
    "referrals_references",
    "education_certifications",
    "preferences_availability",
    "voluntary_demographics",
)

CONFIRMATION_STATUSES = (
    "confirmed",
    "unconfirmed",
    "unknown",
    "prefer_not_to_disclose",
    "not_applicable",
)

_SECTION_SQL = "section IN (" + ", ".join(f"'{s}'" for s in PROFILE_SECTIONS) + ")"
_CONFIRM_SQL = "confirmation_status IN (" + ", ".join(f"'{c}'" for c in CONFIRMATION_STATUSES) + ")"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ApplicationProfileAnswer(Base):
    """Structured, confirmation-tracked answer used by the Answer Intelligence Service."""

    __tablename__ = "application_profile_answers"
    __table_args__ = (
        CheckConstraint(_SECTION_SQL, name="ck_app_profile_answers_section"),
        CheckConstraint(_CONFIRM_SQL, name="ck_app_profile_answers_confirm_status"),
        UniqueConstraint(
            "user_id",
            "field_name",
            "country_scope",
            name="uq_app_profile_answers_user_field_country",
        ),
        Index("ix_app_profile_answers_user_section", "user_id", "section"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    section: Mapped[str] = mapped_column(String(50), nullable=False)
    field_name: Mapped[str] = mapped_column(String(100), nullable=False)
    # Empty string = global/non-country-specific; uppercase ISO code (e.g. "IN", "US") for country-specific answers.
    country_scope: Mapped[str] = mapped_column(String(10), default="", nullable=False)
    value_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    confirmation_status: Mapped[str] = mapped_column(String(30), default="unconfirmed", nullable=False)
    is_sensitive: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    allow_autonomous_reuse: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    source: Mapped[str | None] = mapped_column(String(120), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )


class ApplicationReferralRecord(Base):
    """Genuine employee referral record explicitly entered and confirmed by the owner."""

    __tablename__ = "application_referral_records"
    __table_args__ = (
        CheckConstraint(
            "confirmation_status IN ('confirmed', 'unconfirmed')",
            name="ck_app_referrals_confirm_status",
        ),
        Index("ix_app_referrals_user_company", "user_id", "company_name"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    company_name: Mapped[str] = mapped_column(String(255), nullable=False)
    referrer_name: Mapped[str] = mapped_column(String(255), nullable=False)
    referrer_relationship: Mapped[str | None] = mapped_column(String(120), nullable=True)
    referrer_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    confirmation_status: Mapped[str] = mapped_column(String(20), default="unconfirmed", nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )
