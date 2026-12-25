"""Schemas for application and database health-check endpoints."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    """Response payload for GET /api/v1/health."""

    status: Literal["healthy"] = "healthy"
    service: str = Field(..., examples=["JobPilot AI API"])
    version: str = Field(..., examples=["0.1.0"])
    environment: str = Field(..., examples=["development"])
    timestamp: datetime
    database_configured: bool


class DatabaseHealthResponse(BaseModel):
    """Response payload for GET /api/v1/health/database."""

    status: Literal["healthy", "not_configured", "unhealthy"]
    configured: bool
    connected: bool
    driver: str | None = Field(default=None, examples=["postgresql+psycopg"])
    message: str
    latency_ms: float | None = Field(default=None, ge=0)
    error_type: str | None = None
    checked_at: datetime
