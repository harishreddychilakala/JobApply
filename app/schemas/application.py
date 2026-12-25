"""Pydantic schemas for Milestone 7 Application Management & Tracking."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

ApplicationStatusLiteral = Literal[
    "Interested",
    "Preparing",
    "Applied",
    "Online Assessment",
    "Interview",
    "Offer",
    "Rejected",
    "Withdrawn",
]


def _clean_optional(value: object) -> object:
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned or None
    return value


def _validate_optional_http_url(value: str | None) -> str | None:
    if value is None:
        return None
    lower = value.lower()
    if not (lower.startswith("http://") or lower.startswith("https://")):
        raise ValueError("URL must start with http:// or https://")
    return value


class ApplicationCreateRequest(BaseModel):
    job_id: UUID | None = None
    tailored_resume_id: UUID | None = None
    company_name: str = Field(..., min_length=1, max_length=255)
    job_title: str = Field(..., min_length=1, max_length=300)
    job_url: str | None = Field(default=None, max_length=1000)
    application_status: ApplicationStatusLiteral = "Interested"
    employment_type: str | None = Field(default=None, max_length=60)
    location: str | None = Field(default=None, max_length=300)
    application_date: date | None = None
    deadline: date | None = None
    notes: str | None = Field(default=None, max_length=5000)

    @field_validator("company_name", "job_title", mode="before")
    @classmethod
    def strip_required(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("job_url", "employment_type", "location", "notes", mode="before")
    @classmethod
    def clean_opt(cls, value: object) -> object:
        return _clean_optional(value)

    @field_validator("job_url")
    @classmethod
    def check_url(cls, value: str | None) -> str | None:
        return _validate_optional_http_url(value)


class ApplicationUpdateRequest(BaseModel):
    tailored_resume_id: UUID | None = None
    company_name: str = Field(..., min_length=1, max_length=255)
    job_title: str = Field(..., min_length=1, max_length=300)
    job_url: str | None = Field(default=None, max_length=1000)
    application_status: ApplicationStatusLiteral
    employment_type: str | None = Field(default=None, max_length=60)
    location: str | None = Field(default=None, max_length=300)
    application_date: date | None = None
    deadline: date | None = None
    notes: str | None = Field(default=None, max_length=5000)

    @field_validator("company_name", "job_title", mode="before")
    @classmethod
    def strip_required(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("job_url", "employment_type", "location", "notes", mode="before")
    @classmethod
    def clean_opt(cls, value: object) -> object:
        return _clean_optional(value)

    @field_validator("job_url")
    @classmethod
    def check_url(cls, value: str | None) -> str | None:
        return _validate_optional_http_url(value)


class ApplicationStatusUpdateRequest(BaseModel):
    application_status: ApplicationStatusLiteral
    notes: str | None = Field(default=None, max_length=1000)
    application_date: date | None = None

    @field_validator("notes", mode="before")
    @classmethod
    def clean_notes(cls, value: object) -> object:
        return _clean_optional(value)


class StatusHistoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    application_id: UUID
    previous_status: str | None = None
    new_status: str
    changed_at: datetime
    notes: str | None = None


class FollowUpCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    due_date: date | None = None

    @field_validator("title", mode="before")
    @classmethod
    def strip_title(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("description", mode="before")
    @classmethod
    def clean_desc(cls, value: object) -> object:
        return _clean_optional(value)


class FollowUpUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    due_date: date | None = None
    completed: bool | None = None


class FollowUpResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    application_id: UUID
    title: str
    description: str | None = None
    due_date: date | None = None
    completed: bool
    created_at: datetime
    updated_at: datetime


class InterviewCreateRequest(BaseModel):
    interview_round: str = Field(..., min_length=1, max_length=120)
    interview_type: str | None = Field(default=None, max_length=80)
    scheduled_at: datetime | None = None
    meeting_link: str | None = Field(default=None, max_length=1000)
    interviewer: str | None = Field(default=None, max_length=200)
    notes: str | None = Field(default=None, max_length=3000)
    feedback: str | None = Field(default=None, max_length=3000)
    result: str | None = Field(default="Pending", max_length=40)

    @field_validator("interview_round", mode="before")
    @classmethod
    def strip_round(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("interview_type", "meeting_link", "interviewer", "notes", "feedback", "result", mode="before")
    @classmethod
    def clean_opt(cls, value: object) -> object:
        return _clean_optional(value)

    @field_validator("meeting_link")
    @classmethod
    def check_link(cls, value: str | None) -> str | None:
        return _validate_optional_http_url(value)


class InterviewUpdateRequest(BaseModel):
    interview_round: str = Field(..., min_length=1, max_length=120)
    interview_type: str | None = Field(default=None, max_length=80)
    scheduled_at: datetime | None = None
    meeting_link: str | None = Field(default=None, max_length=1000)
    interviewer: str | None = Field(default=None, max_length=200)
    notes: str | None = Field(default=None, max_length=3000)
    feedback: str | None = Field(default=None, max_length=3000)
    result: str | None = Field(default=None, max_length=40)

    @field_validator("interview_round", mode="before")
    @classmethod
    def strip_round(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("interview_type", "meeting_link", "interviewer", "notes", "feedback", "result", mode="before")
    @classmethod
    def clean_opt(cls, value: object) -> object:
        return _clean_optional(value)

    @field_validator("meeting_link")
    @classmethod
    def check_link(cls, value: str | None) -> str | None:
        return _validate_optional_http_url(value)


class InterviewResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    application_id: UUID
    interview_round: str
    interview_type: str | None = None
    scheduled_at: datetime | None = None
    meeting_link: str | None = None
    interviewer: str | None = None
    notes: str | None = None
    feedback: str | None = None
    result: str | None = None
    created_at: datetime
    updated_at: datetime


class ApplicationSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    job_id: UUID | None = None
    tailored_resume_id: UUID | None = None
    company_name: str
    job_title: str
    job_url: str | None = None
    application_status: ApplicationStatusLiteral
    employment_type: str | None = None
    location: str | None = None
    application_date: date | None = None
    deadline: date | None = None
    notes: str | None = None
    follow_ups_pending: int = 0
    interviews_count: int = 0
    created_at: datetime
    updated_at: datetime


class ApplicationDetailResponse(ApplicationSummaryResponse):
    status_history: list[StatusHistoryResponse] = Field(default_factory=list)
    follow_ups: list[FollowUpResponse] = Field(default_factory=list)
    interviews: list[InterviewResponse] = Field(default_factory=list)


class MonthlyCount(BaseModel):
    month: str
    count: int


class ApplicationAnalyticsResponse(BaseModel):
    total_applications: int
    submitted_applications: int
    interested_count: int
    preparing_count: int
    applied_count: int
    online_assessment_count: int
    interview_count: int
    offer_count: int
    rejected_count: int
    withdrawn_count: int
    by_status: dict[str, int]
    by_month: list[MonthlyCount]
    interview_conversion_rate: float | None = None
    offer_conversion_rate: float | None = None
    avg_response_days: float | None = None
    response_sample_size: int = 0
