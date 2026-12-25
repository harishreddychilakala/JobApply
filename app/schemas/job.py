"""Pydantic schemas for Milestone 4 Job Discovery Engine endpoints."""

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

WorkplaceType = Literal["remote", "hybrid", "onsite", "unknown"]


class JobSearchRequest(BaseModel):
    """Optional overrides when triggering a manual POST /api/v1/jobs/search run."""

    keyword: str | None = Field(default=None, max_length=150)
    location: str | None = Field(default=None, max_length=150)
    employment_type: str | None = Field(default=None, max_length=60)
    workplace_type: WorkplaceType | None = None
    source: str | None = Field(default=None, max_length=50)
    max_results: int | None = Field(default=None, ge=1, le=200)

    @field_validator("keyword", "location", "employment_type", "source", mode="before")
    @classmethod
    def clean_optional(cls, value: object) -> object:
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned or None
        return value


class ProviderStatusResponse(BaseModel):
    """Honest status report for each job discovery provider."""

    source: str
    display_name: str
    configured: bool
    status: str
    requires_credentials: bool
    details: str
    board_count: int = 0


class ProviderRunResult(BaseModel):
    """Outcome for a single provider within a discovery run."""

    source: str
    display_name: str
    status: str
    jobs_fetched: int = 0
    new_jobs: int = 0
    updated_jobs: int = 0
    duration_ms: float = 0.0
    error: str | None = None


class DiscoveryRunResponse(BaseModel):
    """Audit record for a discovery run."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    trigger_type: str
    status: str
    started_at: datetime
    finished_at: datetime | None = None
    total_discovered: int
    new_jobs_count: int
    updated_jobs_count: int
    provider_results: list[ProviderRunResult] = Field(default_factory=list)
    search_params: dict[str, Any] = Field(default_factory=dict)
    error_message: str | None = None


class DiscoveryStatusResponse(BaseModel):
    """Combined discovery scheduler and latest run status."""

    schedule_enabled: bool
    interval_hours: int
    next_scheduled_run_at: datetime | None = None
    latest_run: DiscoveryRunResponse | None = None
    configured_provider_count: int
    total_provider_count: int
    total_stored_jobs: int


class JobSummaryResponse(BaseModel):
    """Job listing summary returned in paginated GET /api/v1/jobs."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    source: str
    source_job_id: str | None = None
    title: str
    company_name: str
    location: str | None = None
    country: str | None = None
    employment_type: str | None = None
    experience_level: str | None = None
    salary_min: float | None = None
    salary_max: float | None = None
    salary_currency: str | None = None
    workplace_type: str
    application_url: str | None = None
    company_url: str | None = None
    posted_at: datetime | None = None
    discovered_at: datetime
    last_seen_at: datetime
    is_active: bool

    @field_validator("salary_min", "salary_max", mode="before")
    @classmethod
    def decimal_to_float(cls, value: object) -> float | None:
        if value is None:
            return None
        if isinstance(value, Decimal):
            return float(value)
        if isinstance(value, (int, float)):
            return float(value)
        return None


class JobDetailResponse(JobSummaryResponse):
    """Full job record including sanitized plain-text description."""

    description: str | None = None
    created_at: datetime
    updated_at: datetime


class PaginatedJobsResponse(BaseModel):
    """Paginated response wrapper for GET /api/v1/jobs."""

    items: list[JobSummaryResponse]
    total: int
    page: int
    page_size: int
    total_pages: int
