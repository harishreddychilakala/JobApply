"""Pydantic schemas for authentication endpoints."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class InitializeAccountRequest(BaseModel):
    """Payload to initialize the single owner account."""

    email: EmailStr
    password: str = Field(..., min_length=10, max_length=128)
    full_name: str | None = Field(default=None, max_length=150)
    setup_token: str | None = Field(default=None, max_length=256)

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("full_name", "setup_token", mode="before")
    @classmethod
    def strip_optional_text(cls, value: object) -> object:
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned or None
        return value


class LoginRequest(BaseModel):
    """Payload to authenticate with email and password."""

    email: EmailStr
    password: str = Field(..., min_length=1, max_length=128)

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower()
        return value


class UserResponse(BaseModel):
    """Safe public representation of the authenticated owner account."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    is_active: bool
    created_at: datetime
    updated_at: datetime


class AuthStatusResponse(BaseModel):
    """Non-sensitive status indicating whether initial setup is still open."""

    initialized: bool
    setup_token_required: bool


class AuthSessionResponse(BaseModel):
    """Response returned on initialize/login when establishing an HttpOnly cookie session."""

    user: UserResponse
    csrf_token: str
    expires_at: datetime
    expires_in_seconds: int


class MessageResponse(BaseModel):
    """Simple message confirmation payload."""

    message: str
