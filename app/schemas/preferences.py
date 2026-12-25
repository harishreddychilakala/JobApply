"""Pydantic schemas for job preferences endpoints."""

from datetime import datetime
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def _normalize_string_list(values: object) -> list[str]:
    if not isinstance(values, list):
        return []
    seen: set[str] = set()
    cleaned: list[str] = []
    for item in values:
        if not isinstance(item, str):
            continue
        text = item.strip()
        if not text:
            continue
        key = text.casefold()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(text)
    return cleaned


class JobPreferencesUpdate(BaseModel):
    """Editable fields for PUT /api/v1/preferences."""

    desired_roles: list[str] = Field(default_factory=list, max_length=50)
    preferred_job_types: list[str] = Field(default_factory=list, max_length=20)
    preferred_locations: list[str] = Field(default_factory=list, max_length=50)
    preferred_work_modes: list[str] = Field(default_factory=list, max_length=10)
    preferred_technologies: list[str] = Field(default_factory=list, max_length=80)
    minimum_salary: int | None = Field(default=None, ge=0, le=100_000_000)
    maximum_salary: int | None = Field(default=None, ge=0, le=100_000_000)
    salary_currency: str = Field(default="USD", min_length=3, max_length=10)
    minimum_match_score: int = Field(default=70, ge=0, le=100)

    @field_validator(
        "desired_roles",
        "preferred_job_types",
        "preferred_locations",
        "preferred_work_modes",
        "preferred_technologies",
        mode="before",
    )
    @classmethod
    def dedupe_lists(cls, value: object) -> list[str]:
        return _normalize_string_list(value)

    @field_validator("salary_currency", mode="before")
    @classmethod
    def normalize_currency(cls, value: object) -> str:
        if isinstance(value, str) and value.strip():
            return value.strip().upper()
        return "USD"

    @model_validator(mode="after")
    def validate_salary_bounds(self) -> Self:
        if (
            self.minimum_salary is not None
            and self.maximum_salary is not None
            and self.maximum_salary < self.minimum_salary
        ):
            raise ValueError("maximum_salary must be greater than or equal to minimum_salary.")
        return self


class JobPreferencesResponse(BaseModel):
    """Response payload for GET/PUT /api/v1/preferences."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    desired_roles: list[str] = Field(default_factory=list)
    preferred_job_types: list[str] = Field(default_factory=list)
    preferred_locations: list[str] = Field(default_factory=list)
    preferred_work_modes: list[str] = Field(default_factory=list)
    preferred_technologies: list[str] = Field(default_factory=list)
    minimum_salary: int | None = None
    maximum_salary: int | None = None
    salary_currency: str = "USD"
    minimum_match_score: int = 70
    created_at: datetime
    updated_at: datetime
