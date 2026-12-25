"""Service layer for job preferences CRUD."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.preferences import JobPreferences
from app.schemas.preferences import JobPreferencesUpdate


def get_or_create_preferences(db: Session, user_id: int) -> JobPreferences:
    """Fetch the user's job preferences, creating defaults if absent."""
    prefs = db.scalar(select(JobPreferences).where(JobPreferences.user_id == user_id).limit(1))
    if prefs is None:
        prefs = JobPreferences(
            user_id=user_id,
            desired_roles=[],
            preferred_job_types=[],
            preferred_locations=[],
            preferred_work_modes=[],
            preferred_technologies=[],
            salary_currency="USD",
            minimum_match_score=70,
        )
        db.add(prefs)
        db.commit()
        db.refresh(prefs)
    return prefs


def update_preferences(
    db: Session,
    user_id: int,
    payload: JobPreferencesUpdate,
) -> JobPreferences:
    """Update the authenticated user's job preferences."""
    prefs = get_or_create_preferences(db, user_id)
    for field, value in payload.model_dump().items():
        setattr(prefs, field, value)

    db.commit()
    db.refresh(prefs)
    return prefs
