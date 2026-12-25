"""Protected agent settings routes."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.database.session import get_db
from app.models.user import User
from app.schemas.agent_settings import AgentSettingsResponse, AgentSettingsUpdate
from app.services.agent_settings_service import (
    get_or_create_agent_settings,
    update_agent_settings,
)

router = APIRouter(prefix="/agent-settings", tags=["Agent Settings"])


@router.get(
    "",
    response_model=AgentSettingsResponse,
    summary="Get agent settings",
)
def read_agent_settings(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AgentSettingsResponse:
    record = get_or_create_agent_settings(db, current_user.id)
    return AgentSettingsResponse.model_validate(record)


@router.put(
    "",
    response_model=AgentSettingsResponse,
    summary="Update agent settings",
)
def save_agent_settings(
    payload: AgentSettingsUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AgentSettingsResponse:
    record = update_agent_settings(db, current_user.id, payload)
    return AgentSettingsResponse.model_validate(record)
