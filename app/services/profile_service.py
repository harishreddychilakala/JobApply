"""Service layer for personal profile and skills CRUD."""

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.profile import UserProfile, UserSkill
from app.schemas.profile import UserProfileUpdate, UserSkillCreate, UserSkillUpdate


def get_or_create_profile(db: Session, user_id: int) -> UserProfile:
    """Fetch the user's profile, creating a blank one if absent."""
    profile = db.scalar(select(UserProfile).where(UserProfile.user_id == user_id).limit(1))
    if profile is None:
        profile = UserProfile(user_id=user_id, certifications=[], languages=[])
        db.add(profile)
        db.commit()
        db.refresh(profile)
    return profile


def update_profile(db: Session, user_id: int, payload: UserProfileUpdate) -> UserProfile:
    """Update editable fields of the authenticated user's profile."""
    profile = get_or_create_profile(db, user_id)
    data = payload.model_dump()
    for field, value in data.items():
        setattr(profile, field, value)

    db.commit()
    db.refresh(profile)
    return profile


def list_skills(db: Session, user_id: int) -> list[UserSkill]:
    """Return all skills for the authenticated user ordered alphabetically."""
    stmt = (
        select(UserSkill)
        .where(UserSkill.user_id == user_id)
        .order_by(func.lower(UserSkill.skill_name), UserSkill.id)
    )
    return list(db.scalars(stmt).all())


def create_skill(db: Session, user_id: int, payload: UserSkillCreate) -> UserSkill:
    """Create a skill while preventing case-insensitive duplicates."""
    duplicate = db.scalar(
        select(UserSkill.id)
        .where(
            UserSkill.user_id == user_id,
            func.lower(UserSkill.skill_name) == payload.skill_name.lower(),
        )
        .limit(1)
    )
    if duplicate is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Skill '{payload.skill_name}' already exists in your profile.",
        )

    skill = UserSkill(
        user_id=user_id,
        skill_name=payload.skill_name,
        skill_category=payload.skill_category,
        proficiency_level=payload.proficiency_level,
    )
    db.add(skill)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Skill '{payload.skill_name}' already exists in your profile.",
        ) from exc

    db.refresh(skill)
    return skill


def update_skill(
    db: Session,
    user_id: int,
    skill_id: int,
    payload: UserSkillUpdate,
) -> UserSkill:
    """Update an existing skill owned by the authenticated user."""
    skill = db.scalar(
        select(UserSkill)
        .where(UserSkill.id == skill_id, UserSkill.user_id == user_id)
        .limit(1)
    )
    if skill is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Skill not found.",
        )

    duplicate = db.scalar(
        select(UserSkill.id)
        .where(
            UserSkill.user_id == user_id,
            UserSkill.id != skill_id,
            func.lower(UserSkill.skill_name) == payload.skill_name.lower(),
        )
        .limit(1)
    )
    if duplicate is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Another skill named '{payload.skill_name}' already exists.",
        )

    skill.skill_name = payload.skill_name
    skill.skill_category = payload.skill_category
    skill.proficiency_level = payload.proficiency_level

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Another skill named '{payload.skill_name}' already exists.",
        ) from exc

    db.refresh(skill)
    return skill


def delete_skill(db: Session, user_id: int, skill_id: int) -> None:
    """Delete a skill owned by the authenticated user."""
    skill = db.scalar(
        select(UserSkill)
        .where(UserSkill.id == skill_id, UserSkill.user_id == user_id)
        .limit(1)
    )
    if skill is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Skill not found.",
        )
    db.delete(skill)
    db.commit()
