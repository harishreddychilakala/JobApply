"""Pydantic schemas for personal profile and skills endpoints."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _clean_optional_str(value: object) -> object:
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned or None
    return value


def _validate_optional_http_url(value: str | None) -> str | None:
    if value is None:
        return None
    lowered = value.lower()
    if not (lowered.startswith("http://") or lowered.startswith("https://")):
        raise ValueError("URL must start with http:// or https://")
    return value


class CertificationItem(BaseModel):
    """Structured certification entry stored inside profile JSON."""

    name: str = Field(..., min_length=1, max_length=200)
    issuer: str | None = Field(default=None, max_length=200)
    issue_year: int | None = Field(default=None, ge=1950, le=2100)
    credential_url: str | None = Field(default=None, max_length=500)

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("issuer", "credential_url", mode="before")
    @classmethod
    def clean_optionals(cls, value: object) -> object:
        return _clean_optional_str(value)

    @field_validator("credential_url")
    @classmethod
    def validate_url(cls, value: str | None) -> str | None:
        return _validate_optional_http_url(value)


class LanguageItem(BaseModel):
    """Structured spoken/written language entry stored inside profile JSON."""

    language: str = Field(..., min_length=1, max_length=100)
    proficiency: str | None = Field(default=None, max_length=60)

    @field_validator("language", mode="before")
    @classmethod
    def strip_language(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("proficiency", mode="before")
    @classmethod
    def clean_proficiency(cls, value: object) -> object:
        return _clean_optional_str(value)


class UserProfileUpdate(BaseModel):
    """Editable fields for PUT /api/v1/profile."""

    full_name: str | None = Field(default=None, max_length=150)
    phone_number: str | None = Field(default=None, max_length=40)

    country: str | None = Field(default=None, max_length=100)
    state: str | None = Field(default=None, max_length=100)
    city: str | None = Field(default=None, max_length=100)

    university: str | None = Field(default=None, max_length=200)
    degree: str | None = Field(default=None, max_length=150)
    specialization: str | None = Field(default=None, max_length=150)
    graduation_year: int | None = Field(default=None, ge=1950, le=2050)

    current_status: str | None = Field(default=None, max_length=100)
    experience_level: str | None = Field(default=None, max_length=100)

    linkedin_url: str | None = Field(default=None, max_length=500)
    github_url: str | None = Field(default=None, max_length=500)
    portfolio_url: str | None = Field(default=None, max_length=500)

    certifications: list[CertificationItem] = Field(default_factory=list, max_length=50)
    languages: list[LanguageItem] = Field(default_factory=list, max_length=30)

    @field_validator(
        "full_name",
        "phone_number",
        "country",
        "state",
        "city",
        "university",
        "degree",
        "specialization",
        "current_status",
        "experience_level",
        "linkedin_url",
        "github_url",
        "portfolio_url",
        mode="before",
    )
    @classmethod
    def clean_strings(cls, value: object) -> object:
        return _clean_optional_str(value)

    @field_validator("linkedin_url", "github_url", "portfolio_url")
    @classmethod
    def validate_profile_urls(cls, value: str | None) -> str | None:
        return _validate_optional_http_url(value)


class UserProfileResponse(BaseModel):
    """Response payload for GET/PUT /api/v1/profile."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    full_name: str | None = None
    phone_number: str | None = None
    country: str | None = None
    state: str | None = None
    city: str | None = None
    university: str | None = None
    degree: str | None = None
    specialization: str | None = None
    graduation_year: int | None = None
    current_status: str | None = None
    experience_level: str | None = None
    linkedin_url: str | None = None
    github_url: str | None = None
    portfolio_url: str | None = None
    certifications: list[CertificationItem] = Field(default_factory=list)
    languages: list[LanguageItem] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class UserSkillBase(BaseModel):
    """Shared validation for skill creation and updates."""

    skill_name: str = Field(..., min_length=1, max_length=120)
    skill_category: str | None = Field(default=None, max_length=100)
    proficiency_level: str | None = Field(default=None, max_length=50)

    @field_validator("skill_name", mode="before")
    @classmethod
    def strip_skill_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("skill_category", "proficiency_level", mode="before")
    @classmethod
    def clean_optionals(cls, value: object) -> object:
        return _clean_optional_str(value)


class UserSkillCreate(UserSkillBase):
    """Payload for POST /api/v1/profile/skills."""


class UserSkillUpdate(UserSkillBase):
    """Payload for PUT /api/v1/profile/skills/{skill_id}."""


class UserSkillResponse(BaseModel):
    """Response payload for a UserSkill record."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    skill_name: str
    skill_category: str | None = None
    proficiency_level: str | None = None
