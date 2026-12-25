"""Authenticated API routes for M14.1 Centralized Application Profile & Answer Intelligence."""

from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.database.session import get_db
from app.models.user import User
from app.services.application_profile.answer_intelligence import resolve_application_answer
from app.services.application_profile.profile_service import (
    _serialize_answer,
    _serialize_referral,
    compute_completeness,
    confirm_answer,
    create_referral,
    delete_referral,
    get_full_application_profile,
    list_referrals,
    list_unanswered_questions,
    revoke_answer,
    upsert_answer,
    upsert_section_answers,
)

router = APIRouter(prefix="/application-profile", tags=["Application Profile"])

ConfirmationStatusLiteral = Literal[
    "confirmed",
    "unconfirmed",
    "unknown",
    "prefer_not_to_disclose",
    "not_applicable",
]


class AnswerUpsertRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    section: str = Field(..., min_length=1, max_length=50)
    field_name: str = Field(..., min_length=1, max_length=100)
    country_scope: str = Field(default="", max_length=10)
    value_text: str | None = Field(default=None, max_length=4000)
    confirmation_status: ConfirmationStatusLiteral = "unconfirmed"
    is_sensitive: bool | None = None
    allow_autonomous_reuse: bool = False
    source: str | None = Field(default=None, max_length=120)
    notes: str | None = Field(default=None, max_length=2000)


class SectionAnswerItem(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    field_name: str = Field(..., min_length=1, max_length=100)
    country_scope: str = Field(default="", max_length=10)
    value_text: str | None = Field(default=None, max_length=4000)
    confirmation_status: ConfirmationStatusLiteral = "unconfirmed"
    is_sensitive: bool | None = None
    allow_autonomous_reuse: bool = False
    source: str | None = Field(default=None, max_length=120)
    notes: str | None = Field(default=None, max_length=2000)


class SectionUpdateRequest(BaseModel):
    answers: list[SectionAnswerItem] = Field(default_factory=list, max_length=50)


class ConfirmAnswerRequest(BaseModel):
    allow_autonomous_reuse: bool = False


class ResolveQuestionRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    question_text: str = Field(..., min_length=1, max_length=1000)
    country_code: str | None = Field(default=None, max_length=100)
    company_name: str | None = Field(default=None, max_length=255)


class ReferralCreateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    company_name: str = Field(..., min_length=1, max_length=255)
    referrer_name: str = Field(..., min_length=1, max_length=255)
    referrer_relationship: str | None = Field(default=None, max_length=120)
    referrer_email: str | None = Field(default=None, max_length=255)
    confirmation_status: Literal["confirmed", "unconfirmed"] = "unconfirmed"
    notes: str | None = Field(default=None, max_length=2000)


@router.get("")
def read_application_profile(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return get_full_application_profile(db, current_user.id)


@router.get("/completeness")
def read_completeness(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return compute_completeness(db, current_user.id)


@router.get("/unanswered")
def read_unanswered_questions(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    items = list_unanswered_questions(db, current_user.id)
    return {"count": len(items), "items": items}


@router.put("/sections/{section}")
def update_profile_section(
    section: str,
    payload: SectionUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        rows = upsert_section_answers(
            db,
            current_user.id,
            section,
            [item.model_dump() for item in payload.answers],
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    return {
        "section": section,
        "saved_count": len(rows),
        "answers": [_serialize_answer(r) for r in rows],
        "completeness": compute_completeness(db, current_user.id),
    }


@router.put("/answers")
def save_single_answer(
    payload: AnswerUpsertRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        row = upsert_answer(
            db,
            current_user.id,
            section=payload.section,
            field_name=payload.field_name,
            value_text=payload.value_text,
            country_scope=payload.country_scope,
            confirmation_status=payload.confirmation_status,
            is_sensitive=payload.is_sensitive,
            allow_autonomous_reuse=payload.allow_autonomous_reuse,
            source=payload.source,
            notes=payload.notes,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    return _serialize_answer(row)


@router.post("/answers/{answer_id}/confirm")
def confirm_single_answer(
    answer_id: UUID,
    payload: ConfirmAnswerRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    req = payload or ConfirmAnswerRequest()
    try:
        row = confirm_answer(
            db,
            current_user.id,
            answer_id,
            allow_autonomous_reuse=req.allow_autonomous_reuse,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Application profile answer not found.",
        )
    return _serialize_answer(row)


@router.post("/answers/{answer_id}/revoke")
def revoke_single_answer(
    answer_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    row = revoke_answer(db, current_user.id, answer_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Application profile answer not found.",
        )
    return _serialize_answer(row)


@router.post("/resolve")
def resolve_question(
    payload: ResolveQuestionRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    res = resolve_application_answer(
        db,
        current_user.id,
        payload.question_text,
        country_code=payload.country_code,
        company_name=payload.company_name,
    )
    return {
        "status": res.status,
        "answer_text": res.answer_text,
        "confirmation_status": res.confirmation_status,
        "source": res.source,
        "section": res.section,
        "field_name": res.field_name,
        "country_scope": res.country_scope,
        "is_sensitive": res.is_sensitive,
        "allow_autonomous_reuse": res.allow_autonomous_reuse,
        "reason": res.reason,
    }


@router.get("/referrals")
def get_referrals(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    return list_referrals(db, current_user.id)


@router.post("/referrals", status_code=status.HTTP_201_CREATED)
def add_referral(
    payload: ReferralCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        row = create_referral(
            db,
            current_user.id,
            company_name=payload.company_name,
            referrer_name=payload.referrer_name,
            referrer_relationship=payload.referrer_relationship,
            referrer_email=payload.referrer_email,
            confirmation_status=payload.confirmation_status,
            notes=payload.notes,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    return _serialize_referral(row)


@router.delete("/referrals/{referral_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_referral(
    referral_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    deleted = delete_referral(db, current_user.id, referral_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Referral record not found.",
        )
