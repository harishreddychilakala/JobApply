"""Service layer for agent settings CRUD."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.agent_settings import AgentSettings
from app.schemas.agent_settings import AgentSettingsUpdate


def get_or_create_agent_settings(db: Session, user_id: int) -> AgentSettings:
    """Fetch the user's agent settings, creating safe defaults if absent."""
    record = db.scalar(select(AgentSettings).where(AgentSettings.user_id == user_id).limit(1))
    if record is None:
        record = AgentSettings(
            user_id=user_id,
            search_frequency_hours=6,
            daily_application_limit=10,
            application_mode="autonomous",
            auto_tailor_resume=True,
            maintain_master_resume=True,
            save_resume_versions=True,
            is_agent_enabled=False,
            discovery_schedule_enabled=False,
        )
        db.add(record)
        db.commit()
        db.refresh(record)
    return record


def update_agent_settings(
    db: Session,
    user_id: int,
    payload: AgentSettingsUpdate,
) -> AgentSettings:
    """Persist agent configuration preferences (no agent execution occurs in M2)."""
    record = get_or_create_agent_settings(db, user_id)
    for field, value in payload.model_dump().items():
        setattr(record, field, value)

    db.commit()
    db.refresh(record)
    return record
