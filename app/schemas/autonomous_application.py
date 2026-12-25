"""Pydantic schemas for Milestone 9 Autonomous AI Job Application Engine."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

ResumeSelectionPolicy = Literal["tailor_master", "master_only", "existing_tailored"]

AttemptState = Literal[
    "queued",
    "eligibility_check",
    "resume_preparation",
    "question_extraction",
    "awaiting_user_input",
    "ready_to_submit",
    "submitting",
    "submitted",
    "failed",
    "manual_action_required",
    "cancelled",
]


def _clean_str_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    seen: set[str] = set()
    items: list[str] = []
    for raw in value:
        if not isinstance(raw, str):
            continue
        cleaned = raw.strip()
        if not cleaned:
            continue
        key = cleaned.casefold()
        if key in seen:
            continue
        seen.add(key)
        items.append(cleaned)
    return items


class AutonomousSettingsUpdate(BaseModel):
    """Editable autonomous application engine settings (agent stays disabled by default)."""

    is_agent_enabled: bool = False
    is_agent_paused: bool = False
    daily_application_limit: int = Field(default=10, ge=1, le=200)
    autonomous_min_match_score: float = Field(default=70.0, ge=0.0, le=100.0)
    allowed_employment_types: list[str] = Field(default_factory=list)
    allowed_workplace_types: list[str] = Field(default_factory=list)
    allowed_job_sources: list[str] = Field(default_factory=list)
    excluded_companies: list[str] = Field(default_factory=list)
    excluded_job_titles: list[str] = Field(default_factory=list)
    preferred_locations_override: list[str] = Field(default_factory=list)
    min_salary_override: int | None = Field(default=None, ge=0)
    max_salary_override: int | None = Field(default=None, ge=0)
    resume_selection_policy: ResumeSelectionPolicy = "tailor_master"
    max_submission_retries: int = Field(default=1, ge=0, le=3)
    active_window_start_hour: int | None = Field(default=None, ge=0, le=23)
    active_window_end_hour: int | None = Field(default=None, ge=0, le=23)
    verified_answer_policies: dict[str, Any] = Field(default_factory=dict)

    @field_validator(
        "allowed_employment_types",
        "allowed_workplace_types",
        "allowed_job_sources",
        "excluded_companies",
        "excluded_job_titles",
        "preferred_locations_override",
        mode="before",
    )
    @classmethod
    def clean_lists(cls, value: object) -> list[str]:
        return _clean_str_list(value)


class AutonomousSettingsResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    is_agent_enabled: bool
    is_agent_paused: bool
    daily_application_limit: int
    autonomous_min_match_score: float
    allowed_employment_types: list[str]
    allowed_workplace_types: list[str]
    allowed_job_sources: list[str]
    excluded_companies: list[str]
    excluded_job_titles: list[str]
    preferred_locations_override: list[str]
    min_salary_override: int | None
    max_salary_override: int | None
    resume_selection_policy: str
    max_submission_retries: int
    active_window_start_hour: int | None
    active_window_end_hour: int | None
    verified_answer_policies: dict[str, Any]
    updated_at: datetime


class AdapterCapabilityResponse(BaseModel):
    """Honest ATS application submission authorization status."""

    source: str
    display_name: str
    authorized: bool
    submission_mode: str  # "authorized_api" | "manual_only"
    auth_requirement: str
    notes: str


class DailyLimitStatusResponse(BaseModel):
    daily_limit: int
    submitted_today: int
    reserved_in_flight: int
    remaining: int
    limit_reached: bool


class AgentRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    trigger_type: str
    status: str
    started_at: datetime
    finished_at: datetime | None
    evaluated_count: int
    queued_count: int
    submitted_count: int
    manual_action_count: int
    awaiting_input_count: int
    skipped_count: int
    failed_count: int
    summary: dict[str, Any]
    error_message: str | None


class ApplicationAnswerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    question_id: UUID
    answer_text: str | None
    answer_source: str
    confidence: str
    needs_user_review: bool
    user_confirmed: bool
    confirmed_at: datetime | None


class ApplicationQuestionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    question_key: str
    question_text: str
    category: str
    is_required: bool
    is_sensitive: bool
    options: list[str]
    answer: ApplicationAnswerResponse | None = None


class ApplicationExecutionLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    from_state: str | None
    to_state: str
    event_type: str
    message: str
    metadata_json: dict[str, Any]
    created_at: datetime


class ApplicationAttemptSummary(BaseModel):
    id: UUID
    job_id: UUID
    job_title: str
    company_name: str
    location: str | None
    application_url: str | None
    provider: str
    state: str
    adapter_authorized: bool
    eligibility_passed: bool
    eligibility_reasons: list[str]
    job_match_id: UUID | None
    tailored_resume_id: UUID | None
    job_application_id: UUID | None
    external_confirmation_id: str | None
    requires_status_verification: bool
    retry_count: int
    error_message: str | None
    pending_review_count: int = 0
    started_at: datetime | None
    submitted_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ApplicationAttemptDetail(ApplicationAttemptSummary):
    idempotency_key: str
    submission_result: dict[str, Any]
    questions: list[ApplicationQuestionResponse] = Field(default_factory=list)
    execution_logs: list[ApplicationExecutionLogResponse] = Field(default_factory=list)


class AutonomousDashboardResponse(BaseModel):
    is_agent_enabled: bool
    is_agent_paused: bool
    daily_limit: DailyLimitStatusResponse
    state_counts: dict[str, int]
    eligibility_failure_count: int
    recent_runs: list[AgentRunResponse]
    adapters: list[AdapterCapabilityResponse]


class StartAgentRunRequest(BaseModel):
    job_ids: list[UUID] | None = None
    prepare_only: bool = False
    max_jobs: int = Field(default=10, ge=1, le=50)


class QueueJobsRequest(BaseModel):
    job_ids: list[UUID] = Field(min_length=1, max_length=50)


class AnswerSubmissionItem(BaseModel):
    question_id: UUID
    answer_text: str = Field(max_length=4000)
    confirmed: bool = True
    save_as_policy: bool = False


class SubmitAnswersRequest(BaseModel):
    answers: list[AnswerSubmissionItem] = Field(min_length=1)
    proceed_to_submit: bool = True


class RetryAttemptRequest(BaseModel):
    status_verified_not_submitted: bool = False


class ExcludeCompanyRequest(BaseModel):
    company_name: str = Field(min_length=1, max_length=255)
