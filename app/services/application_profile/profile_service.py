"""Service layer for M14.1 Centralized Application Profile CRUD & completeness."""

from datetime import datetime, timezone
import logging
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.application_profile import (
    CONFIRMATION_STATUSES,
    PROFILE_SECTIONS,
    ApplicationProfileAnswer,
    ApplicationReferralRecord,
)
from app.services.application_profile.schema_catalog import (
    FIELD_BY_NAME,
    FIELDS_BY_SECTION,
    SECTION_DEFINITIONS,
    SUPPORTED_COUNTRIES,
    normalize_country_code,
)

logger = logging.getLogger(__name__)

_COMPLETE_STATUSES = frozenset({"confirmed", "prefer_not_to_disclose", "not_applicable"})


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _validate_status(confirmation_status: str) -> str:
    cleaned = (confirmation_status or "").strip()
    if cleaned not in CONFIRMATION_STATUSES:
        raise ValueError(f"Unsupported confirmation_status: {cleaned!r}")
    return cleaned


def _validate_section(section: str) -> str:
    cleaned = (section or "").strip()
    if cleaned not in PROFILE_SECTIONS:
        raise ValueError(f"Unsupported profile section: {cleaned!r}")
    return cleaned


def _serialize_answer(row: ApplicationProfileAnswer) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "section": row.section,
        "field_name": row.field_name,
        "country_scope": row.country_scope,
        "value_text": row.value_text,
        "confirmation_status": row.confirmation_status,
        "is_sensitive": row.is_sensitive,
        "allow_autonomous_reuse": row.allow_autonomous_reuse,
        "source": row.source,
        "notes": row.notes,
        "confirmed_at": row.confirmed_at.isoformat() if row.confirmed_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _serialize_referral(row: ApplicationReferralRecord) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "company_name": row.company_name,
        "referrer_name": row.referrer_name,
        "referrer_relationship": row.referrer_relationship,
        "referrer_email": row.referrer_email,
        "confirmation_status": row.confirmation_status,
        "notes": row.notes,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def upsert_answer(
    db: Session,
    user_id: int,
    *,
    section: str,
    field_name: str,
    value_text: str | None = None,
    country_scope: str = "",
    confirmation_status: str = "unconfirmed",
    is_sensitive: bool | None = None,
    allow_autonomous_reuse: bool = False,
    source: str | None = None,
    notes: str | None = None,
) -> ApplicationProfileAnswer:
    """Create or update a single structured answer without logging sensitive values."""
    valid_section = _validate_section(section)
    valid_status = _validate_status(confirmation_status)
    clean_field = (field_name or "").strip()
    if not clean_field:
        raise ValueError("field_name is required.")

    field_def = FIELD_BY_NAME.get(clean_field)
    if field_def and field_def.section != valid_section:
        raise ValueError(f"Field '{clean_field}' belongs to section '{field_def.section}', not '{valid_section}'.")

    scope = normalize_country_code(country_scope) if (field_def and field_def.is_country_scoped) else normalize_country_code(country_scope)
    if field_def and field_def.is_country_scoped and not scope:
        raise ValueError(f"Field '{clean_field}' requires an explicit country_scope (e.g. 'IN', 'US').")

    effective_sensitive = bool(is_sensitive) if is_sensitive is not None else bool(field_def.is_sensitive if field_def else False)

    cleaned_val = value_text.strip() if isinstance(value_text, str) else None
    if cleaned_val == "":
        cleaned_val = None

    # Never mark an empty text value as 'confirmed' (use prefer_not_to_disclose / not_applicable / unknown instead).
    if valid_status == "confirmed" and cleaned_val is None:
        raise ValueError("Cannot confirm an empty value. Provide a value or choose 'unknown', 'prefer_not_to_disclose', or 'not_applicable'.")

    # Autonomous reuse is only allowed when explicitly confirmed / PND / N/A.
    effective_reuse = bool(allow_autonomous_reuse) and valid_status in _COMPLETE_STATUSES

    row = db.scalar(
        select(ApplicationProfileAnswer)
        .where(
            ApplicationProfileAnswer.user_id == user_id,
            ApplicationProfileAnswer.field_name == clean_field,
            ApplicationProfileAnswer.country_scope == scope,
        )
        .limit(1)
    )

    now = _utc_now()
    if row is None:
        row = ApplicationProfileAnswer(
            user_id=user_id,
            section=valid_section,
            field_name=clean_field,
            country_scope=scope,
            value_text=cleaned_val,
            confirmation_status=valid_status,
            is_sensitive=effective_sensitive,
            allow_autonomous_reuse=effective_reuse,
            source=(source or "owner_input").strip()[:120],
            notes=notes.strip() if isinstance(notes, str) and notes.strip() else None,
            confirmed_at=now if valid_status in _COMPLETE_STATUSES else None,
            created_at=now,
            updated_at=now,
        )
        db.add(row)
    else:
        row.section = valid_section
        row.value_text = cleaned_val
        row.confirmation_status = valid_status
        row.is_sensitive = effective_sensitive or row.is_sensitive
        row.allow_autonomous_reuse = effective_reuse
        if source is not None:
            row.source = source.strip()[:120] or row.source
        if notes is not None:
            row.notes = notes.strip() or None
        row.confirmed_at = now if valid_status in _COMPLETE_STATUSES else None
        row.updated_at = now

    db.commit()
    db.refresh(row)

    logger.info(
        "app_profile.answer_saved user_id=%s section=%s field=%s country=%s status=%s sensitive=%s reuse=%s",
        user_id,
        row.section,
        row.field_name,
        row.country_scope,
        row.confirmation_status,
        row.is_sensitive,
        row.allow_autonomous_reuse,
    )
    return row


def upsert_section_answers(
    db: Session,
    user_id: int,
    section: str,
    items: list[dict[str, Any]],
) -> list[ApplicationProfileAnswer]:
    valid_section = _validate_section(section)
    saved: list[ApplicationProfileAnswer] = []
    for item in items:
        saved.append(
            upsert_answer(
                db,
                user_id,
                section=valid_section,
                field_name=item["field_name"],
                value_text=item.get("value_text"),
                country_scope=item.get("country_scope") or "",
                confirmation_status=item.get("confirmation_status") or "unconfirmed",
                is_sensitive=item.get("is_sensitive"),
                allow_autonomous_reuse=bool(item.get("allow_autonomous_reuse", False)),
                source=item.get("source"),
                notes=item.get("notes"),
            )
        )
    return saved


def confirm_answer(
    db: Session,
    user_id: int,
    answer_id: UUID,
    *,
    allow_autonomous_reuse: bool = False,
) -> ApplicationProfileAnswer | None:
    row = db.scalar(
        select(ApplicationProfileAnswer)
        .where(
            ApplicationProfileAnswer.id == answer_id,
            ApplicationProfileAnswer.user_id == user_id,
        )
        .limit(1)
    )
    if row is None:
        return None
    if row.confirmation_status not in ("prefer_not_to_disclose", "not_applicable"):
        if not (row.value_text and row.value_text.strip()):
            raise ValueError("Cannot confirm an empty answer.")
        row.confirmation_status = "confirmed"
    row.allow_autonomous_reuse = bool(allow_autonomous_reuse)
    row.confirmed_at = _utc_now()
    row.updated_at = _utc_now()
    db.commit()
    db.refresh(row)
    logger.info(
        "app_profile.answer_confirmed user_id=%s field=%s country=%s reuse=%s",
        user_id,
        row.field_name,
        row.country_scope,
        row.allow_autonomous_reuse,
    )
    return row


def revoke_answer(
    db: Session,
    user_id: int,
    answer_id: UUID,
) -> ApplicationProfileAnswer | None:
    row = db.scalar(
        select(ApplicationProfileAnswer)
        .where(
            ApplicationProfileAnswer.id == answer_id,
            ApplicationProfileAnswer.user_id == user_id,
        )
        .limit(1)
    )
    if row is None:
        return None
    row.confirmation_status = "unconfirmed"
    row.allow_autonomous_reuse = False
    row.confirmed_at = None
    row.updated_at = _utc_now()
    db.commit()
    db.refresh(row)
    logger.info(
        "app_profile.answer_revoked user_id=%s field=%s country=%s",
        user_id,
        row.field_name,
        row.country_scope,
    )
    return row


def compute_completeness(
    db: Session,
    user_id: int,
    *,
    answers: list[ApplicationProfileAnswer] | None = None,
) -> dict[str, Any]:
    rows = answers if answers is not None else list(
        db.scalars(
            select(ApplicationProfileAnswer).where(ApplicationProfileAnswer.user_id == user_id)
        ).all()
    )

    by_field: dict[str, list[ApplicationProfileAnswer]] = {}
    for row in rows:
        by_field.setdefault(row.field_name, []).append(row)

    total_required = 0
    total_confirmed = 0
    sections_summary: list[dict[str, Any]] = []

    for sec in SECTION_DEFINITIONS:
        fields = FIELDS_BY_SECTION[sec.key]
        req_fields = [f for f in fields if f.required_for_completeness]
        sec_confirmed = 0
        sec_unconfirmed = 0
        sec_missing = 0

        for f in req_fields:
            f_rows = by_field.get(f.field_name, [])
            has_confirmed = any(
                r.confirmation_status in _COMPLETE_STATUSES
                and (
                    r.confirmation_status in ("prefer_not_to_disclose", "not_applicable")
                    or bool(r.value_text and r.value_text.strip())
                )
                for r in f_rows
            )
            has_any = any(bool(r.value_text and r.value_text.strip()) or r.confirmation_status == "unknown" for r in f_rows)
            if has_confirmed:
                sec_confirmed += 1
            elif has_any:
                sec_unconfirmed += 1
            else:
                sec_missing += 1

        req_count = len(req_fields)
        total_required += req_count
        total_confirmed += sec_confirmed
        pct = round((sec_confirmed / req_count) * 100) if req_count > 0 else 100
        sections_summary.append(
            {
                "section": sec.key,
                "title": sec.title,
                "is_sensitive": sec.is_sensitive,
                "is_optional": sec.is_optional,
                "required_count": req_count,
                "confirmed_count": sec_confirmed,
                "unconfirmed_count": sec_unconfirmed,
                "missing_count": sec_missing,
                "percentage": pct,
                "total_saved_answers": sum(1 for r in rows if r.section == sec.key),
            }
        )

    overall_pct = round((total_confirmed / total_required) * 100) if total_required > 0 else 0
    return {
        "overall_percentage": overall_pct,
        "confirmed_required": total_confirmed,
        "total_required": total_required,
        "total_saved_answers": len(rows),
        "sections": sections_summary,
    }


def list_unanswered_questions(
    db: Session,
    user_id: int,
) -> list[dict[str, Any]]:
    rows = list(
        db.scalars(
            select(ApplicationProfileAnswer).where(ApplicationProfileAnswer.user_id == user_id)
        ).all()
    )
    by_field: dict[str, list[ApplicationProfileAnswer]] = {}
    for row in rows:
        by_field.setdefault(row.field_name, []).append(row)

    items: list[dict[str, Any]] = []
    for sec in SECTION_DEFINITIONS:
        for f in FIELDS_BY_SECTION[sec.key]:
            if not f.required_for_completeness:
                continue
            f_rows = by_field.get(f.field_name, [])
            if not f_rows:
                items.append(
                    {
                        "section": sec.key,
                        "section_title": sec.title,
                        "field_name": f.field_name,
                        "label": f.label,
                        "is_sensitive": f.is_sensitive,
                        "is_country_scoped": f.is_country_scoped,
                        "reason": "missing",
                    }
                )
                continue
            has_complete = any(
                r.confirmation_status in _COMPLETE_STATUSES
                and (
                    r.confirmation_status in ("prefer_not_to_disclose", "not_applicable")
                    or bool(r.value_text and r.value_text.strip())
                )
                for r in f_rows
            )
            if not has_complete:
                items.append(
                    {
                        "section": sec.key,
                        "section_title": sec.title,
                        "field_name": f.field_name,
                        "label": f.label,
                        "is_sensitive": f.is_sensitive,
                        "is_country_scoped": f.is_country_scoped,
                        "reason": f_rows[0].confirmation_status,
                    }
                )
            elif f.is_sensitive and not any(r.allow_autonomous_reuse for r in f_rows if r.confirmation_status in _COMPLETE_STATUSES):
                items.append(
                    {
                        "section": sec.key,
                        "section_title": sec.title,
                        "field_name": f.field_name,
                        "label": f.label,
                        "is_sensitive": True,
                        "is_country_scoped": f.is_country_scoped,
                        "reason": "confirmation_reuse_not_enabled",
                    }
                )
    return items


def get_full_application_profile(db: Session, user_id: int) -> dict[str, Any]:
    answers = list(
        db.scalars(
            select(ApplicationProfileAnswer)
            .where(ApplicationProfileAnswer.user_id == user_id)
            .order_by(ApplicationProfileAnswer.section, ApplicationProfileAnswer.field_name, ApplicationProfileAnswer.country_scope)
        ).all()
    )
    referrals = list(
        db.scalars(
            select(ApplicationReferralRecord)
            .where(ApplicationReferralRecord.user_id == user_id)
            .order_by(ApplicationReferralRecord.company_name)
        ).all()
    )

    answers_by_section: dict[str, list[dict[str, Any]]] = {s: [] for s in PROFILE_SECTIONS}
    for row in answers:
        answers_by_section.setdefault(row.section, []).append(_serialize_answer(row))

    sections_payload = []
    for sec in SECTION_DEFINITIONS:
        sections_payload.append(
            {
                "key": sec.key,
                "title": sec.title,
                "description": sec.description,
                "is_sensitive": sec.is_sensitive,
                "is_optional": sec.is_optional,
                "fields": [
                    {
                        "field_name": f.field_name,
                        "label": f.label,
                        "description": f.description,
                        "input_type": f.input_type,
                        "options": list(f.options),
                        "is_sensitive": f.is_sensitive,
                        "is_country_scoped": f.is_country_scoped,
                        "is_optional": f.is_optional,
                        "required_for_completeness": f.required_for_completeness,
                        "placeholder": f.placeholder,
                    }
                    for f in FIELDS_BY_SECTION[sec.key]
                ],
                "answers": answers_by_section.get(sec.key, []),
            }
        )

    return {
        "sections": sections_payload,
        "supported_countries": [
            {"code": code, "name": name} for code, name in SUPPORTED_COUNTRIES
        ],
        "referrals": [_serialize_referral(r) for r in referrals],
        "completeness": compute_completeness(db, user_id, answers=answers),
    }


def list_referrals(db: Session, user_id: int) -> list[dict[str, Any]]:
    rows = list(
        db.scalars(
            select(ApplicationReferralRecord)
            .where(ApplicationReferralRecord.user_id == user_id)
            .order_by(ApplicationReferralRecord.company_name)
        ).all()
    )
    return [_serialize_referral(r) for r in rows]


def create_referral(
    db: Session,
    user_id: int,
    *,
    company_name: str,
    referrer_name: str,
    referrer_relationship: str | None = None,
    referrer_email: str | None = None,
    confirmation_status: str = "unconfirmed",
    notes: str | None = None,
) -> ApplicationReferralRecord:
    comp = (company_name or "").strip()
    name = (referrer_name or "").strip()
    if not comp or not name:
        raise ValueError("company_name and referrer_name are required.")
    status = confirmation_status if confirmation_status in ("confirmed", "unconfirmed") else "unconfirmed"
    now = _utc_now()
    row = ApplicationReferralRecord(
        user_id=user_id,
        company_name=comp[:255],
        referrer_name=name[:255],
        referrer_relationship=referrer_relationship.strip()[:120] if referrer_relationship else None,
        referrer_email=referrer_email.strip()[:255] if referrer_email else None,
        confirmation_status=status,
        notes=notes.strip() if notes else None,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    logger.info("app_profile.referral_created user_id=%s status=%s", user_id, row.confirmation_status)
    return row


def delete_referral(db: Session, user_id: int, referral_id: UUID) -> bool:
    row = db.scalar(
        select(ApplicationReferralRecord)
        .where(
            ApplicationReferralRecord.id == referral_id,
            ApplicationReferralRecord.user_id == user_id,
        )
        .limit(1)
    )
    if row is None:
        return False
    db.delete(row)
    db.commit()
    logger.info("app_profile.referral_deleted user_id=%s", user_id)
    return True
