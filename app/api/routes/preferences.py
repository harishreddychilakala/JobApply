"""Protected job preferences routes."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.database.session import get_db
from app.models.user import User
from app.schemas.preferences import JobPreferencesResponse, JobPreferencesUpdate
from app.services.preferences_service import get_or_create_preferences, update_preferences

router = APIRouter(prefix="/preferences", tags=["Job Preferences"])


@router.get(
    "",
    response_model=JobPreferencesResponse,
    summary="Get job preferences",
)
def read_preferences(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JobPreferencesResponse:
    prefs = get_or_create_preferences(db, current_user.id)
    return JobPreferencesResponse.model_validate(prefs)


@router.put(
    "",
    response_model=JobPreferencesResponse,
    summary="Update job preferences",
)
def save_preferences(
    payload: JobPreferencesUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JobPreferencesResponse:
    prefs = update_preferences(db, current_user.id, payload)
    return JobPreferencesResponse.model_validate(prefs)
