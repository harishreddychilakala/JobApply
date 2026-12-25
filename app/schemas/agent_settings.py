"""Pydantic schemas for agent settings endpoints."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ApplicationMode = Literal["autonomous", "assisted", "manual"]


class AgentSettingsUpdate(BaseModel):
    """Editable fields for PUT /api/v1/agent-settings."""

    search_frequency_hours: int = Field(default=6, ge=1, le=168)
    daily_application_limit: int = Field(default=10, ge=1, le=200)
    application_mode: ApplicationMode = "autonomous"
    auto_tailor_resume: bool = True
    maintain_master_resume: bool = True
    save_resume_versions: bool = True
    is_agent_enabled: bool = False
    discovery_schedule_enabled: bool = False


class AgentSettingsResponse(BaseModel):
    """Response payload for GET/PUT /api/v1/agent-settings."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    search_frequency_hours: int
    daily_application_limit: int
    application_mode: str
    auto_tailor_resume: bool
    maintain_master_resume: bool
    save_resume_versions: bool
    is_agent_enabled: bool
    discovery_schedule_enabled: bool = False
    created_at: datetime
    updated_at: datetime
