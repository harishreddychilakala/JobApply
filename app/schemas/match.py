"""Pydantic schemas for Milestone 5 AI Job Matching & Ranking endpoints."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

EligibilityStatusLiteral = Literal[
    "meets_requirements",
    "potentially_eligible",
    "does_not_meet_mandatory",
    "insufficient_information",
]


class MatchRunRequest(BaseModel):
    """Optional parameters for POST /api/v1/matches/run."""

    job_ids: list[UUID] | None = None
    max_jobs: int | None = Field(default=None, ge=1, le=100)
    force_refresh: bool = False


class MatchJobInfo(BaseModel):
    """Job metadata embedded in match responses."""

    id: UUID
    source: str
    title: str
    company_name: str
    location: str | None = None
    employment_type: str | None = None
    workplace_type: str
    application_url: str | None = None
    posted_at: datetime | None = None
    description_summary: str | None = None


class ScoreBreakdownItem(BaseModel):
    score: float
    weight_pct: float
    weighted_points: float
    evidence: str


class MissingSkillsPayload(BaseModel):
    required: list[str] = Field(default_factory=list)
    preferred: list[str] = Field(default_factory=list)
    transferable: list[dict[str, str]] = Field(default_factory=list)
    learning_priorities: list[str] = Field(default_factory=list)


class JobMatchResponse(BaseModel):
    """Explainable job match evaluation returned by matches APIs."""

    id: UUID
    job_id: UUID
    resume_id: int
    algorithm_version: str
    overall_score: float
    score_breakdown: dict[str, ScoreBreakdownItem]
    eligibility_status: EligibilityStatusLiteral
    eligibility_reasons: list[str] = Field(default_factory=list)
    matched_skills: list[str] = Field(default_factory=list)
    missing_skills: MissingSkillsPayload
    explanation: str
    is_latest: bool
    evaluated_at: datetime
    job: MatchJobInfo


class PaginatedMatchesResponse(BaseModel):
    items: list[JobMatchResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class MatchRunResponse(BaseModel):
    evaluated: int
    cached_hits: int
    requirements_extracted: int
    failed: int
    errors: list[str] = Field(default_factory=list)
    items: list[JobMatchResponse] = Field(default_factory=list)


class MatchStatusResponse(BaseModel):
    ready: bool
    setup_required_reason: str | None = None
    master_resume_id: int | None = None
    master_resume_filename: str | None = None
    algorithm_version: str
    weights: dict[str, float]
    total_active_jobs: int
    total_evaluated_matches: int
    eligible_matches: int
    latest_evaluated_at: datetime | None = None
    gemini_configured: bool
    max_jobs_per_run: int
    raw_meta: dict[str, Any] = Field(default_factory=dict)
