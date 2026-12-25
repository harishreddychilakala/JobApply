"""Protected personal profile and skills routes."""

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.database.session import get_db
from app.models.user import User
from app.schemas.profile import (
    UserProfileResponse,
    UserProfileUpdate,
    UserSkillCreate,
    UserSkillResponse,
    UserSkillUpdate,
)
from app.services.profile_service import (
    create_skill,
    delete_skill,
    get_or_create_profile,
    list_skills,
    update_profile,
    update_skill,
)

router = APIRouter(prefix="/profile", tags=["Profile & Skills"])


@router.get(
    "",
    response_model=UserProfileResponse,
    summary="Get personal profile",
)
def read_profile(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserProfileResponse:
    profile = get_or_create_profile(db, current_user.id)
    return UserProfileResponse.model_validate(profile)


@router.put(
    "",
    response_model=UserProfileResponse,
    summary="Update personal profile",
)
def save_profile(
    payload: UserProfileUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserProfileResponse:
    profile = update_profile(db, current_user.id, payload)
    return UserProfileResponse.model_validate(profile)


@router.get(
    "/skills",
    response_model=list[UserSkillResponse],
    summary="List user skills",
)
def read_skills(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[UserSkillResponse]:
    skills = list_skills(db, current_user.id)
    return [UserSkillResponse.model_validate(skill) for skill in skills]


@router.post(
    "/skills",
    response_model=UserSkillResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a skill to profile",
)
def add_skill(
    payload: UserSkillCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserSkillResponse:
    skill = create_skill(db, current_user.id, payload)
    return UserSkillResponse.model_validate(skill)


@router.put(
    "/skills/{skill_id}",
    response_model=UserSkillResponse,
    summary="Update a profile skill",
)
def edit_skill(
    skill_id: int,
    payload: UserSkillUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserSkillResponse:
    skill = update_skill(db, current_user.id, skill_id, payload)
    return UserSkillResponse.model_validate(skill)


@router.delete(
    "/skills/{skill_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a profile skill",
)
def remove_skill(
    skill_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    delete_skill(db, current_user.id, skill_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
