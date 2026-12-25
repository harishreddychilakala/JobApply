"""Pydantic schemas for Milestone 6 AI Resume Tailoring Engine."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

TailoringStatusLiteral = Literal["draft", "approved", "failed"]


def _clean_str_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    seen: set[str] = set()
    result: list[str] = []
    for item in value:
        if not isinstance(item, str):
            continue
        cleaned = item.strip()
        if not cleaned:
            continue
        key = cleaned.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(cleaned)
    return result


class TailoredHeader(BaseModel):
    full_name: str = Field(..., min_length=1, max_length=150)
    email: str | None = Field(default=None, max_length=255)
    phone_number: str | None = Field(default=None, max_length=40)
    location: str | None = Field(default=None, max_length=200)
    linkedin_url: str | None = Field(default=None, max_length=500)
    github_url: str | None = Field(default=None, max_length=500)
    portfolio_url: str | None = Field(default=None, max_length=500)


class TailoredSkillSection(BaseModel):
    category: str = Field(..., min_length=1, max_length=100)
    skills: list[str] = Field(default_factory=list)

    @field_validator("skills", mode="before")
    @classmethod
    def dedupe_skills(cls, value: object) -> list[str]:
        return _clean_str_list(value)


class TailoredExperienceItem(BaseModel):
    company: str = Field(..., min_length=1, max_length=200)
    role: str = Field(..., min_length=1, max_length=200)
    employment_type: str | None = Field(default=None, max_length=80)
    duration: str | None = Field(default=None, max_length=120)
    bullets: list[str] = Field(default_factory=list)

    @field_validator("bullets", mode="before")
    @classmethod
    def clean_bullets(cls, value: object) -> list[str]:
        return _clean_str_list(value)


class TailoredProjectItem(BaseModel):
    project_name: str = Field(..., min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1500)
    technologies_used: list[str] = Field(default_factory=list)
    bullets: list[str] = Field(default_factory=list)

    @field_validator("technologies_used", "bullets", mode="before")
    @classmethod
    def clean_lists(cls, value: object) -> list[str]:
        return _clean_str_list(value)


class TailoredEducationItem(BaseModel):
    institution: str = Field(..., min_length=1, max_length=200)
    degree: str | None = Field(default=None, max_length=150)
    specialization: str | None = Field(default=None, max_length=150)
    start_year: int | None = Field(default=None, ge=1950, le=2050)
    graduation_year: int | None = Field(default=None, ge=1950, le=2050)
    cgpa_or_percentage: str | None = Field(default=None, max_length=50)


class TailoredCertificationItem(BaseModel):
    certification_name: str = Field(..., min_length=1, max_length=200)
    issuing_organization: str | None = Field(default=None, max_length=200)
    issue_date: str | None = Field(default=None, max_length=80)
    credential_url: str | None = Field(default=None, max_length=500)


class TailoredLanguageItem(BaseModel):
    language: str = Field(..., min_length=1, max_length=100)
    proficiency: str | None = Field(default=None, max_length=60)


class TailoredResumeContent(BaseModel):
    """ATS-friendly structured resume document ready for editing and PDF/DOCX export."""

    header: TailoredHeader
    professional_summary: str | None = Field(default=None, max_length=1200)
    skills: list[TailoredSkillSection] = Field(default_factory=list)
    experience: list[TailoredExperienceItem] = Field(default_factory=list)
    projects: list[TailoredProjectItem] = Field(default_factory=list)
    education: list[TailoredEducationItem] = Field(default_factory=list)
    certifications: list[TailoredCertificationItem] = Field(default_factory=list)
    languages: list[TailoredLanguageItem] = Field(default_factory=list)
    achievements: list[str] = Field(default_factory=list)

    @field_validator("achievements", mode="before")
    @classmethod
    def clean_achievements(cls, value: object) -> list[str]:
        return _clean_str_list(value)


class ExcludedKeyword(BaseModel):
    keyword: str
    reason: str


class TailoringAnalysis(BaseModel):
    """Structured analysis accompanying every tailored resume version."""

    job_title: str | None = None
    company: str | None = None
    resume_relevance_summary: str = ""
    keywords_included: list[str] = Field(default_factory=list)
    keywords_not_included: list[ExcludedKeyword] = Field(default_factory=list)
    sections_modified: list[str] = Field(default_factory=list)
    sections_unchanged: list[str] = Field(default_factory=list)
    factual_integrity_warnings: list[str] = Field(default_factory=list)
    suggested_improvements: list[str] = Field(default_factory=list)

    @field_validator(
        "keywords_included",
        "sections_modified",
        "sections_unchanged",
        "factual_integrity_warnings",
        "suggested_improvements",
        mode="before",
    )
    @classmethod
    def clean_lists(cls, value: object) -> list[str]:
        return _clean_str_list(value)


class TailoringGenerationPayload(BaseModel):
    """Exact JSON structure requested from Gemini."""

    tailored_content: TailoredResumeContent
    tailoring_analysis: TailoringAnalysis


class GenerateTailoredResumeRequest(BaseModel):
    job_id: UUID
    master_resume_id: int | None = None


class UpdateTailoredResumeRequest(BaseModel):
    tailored_content: TailoredResumeContent
    tailoring_status: TailoringStatusLiteral | None = None
    save_as_new_version: bool = False


class TailoredResumeResponse(BaseModel):
    id: UUID
    master_resume_id: int
    master_resume_filename: str | None = None
    job_id: UUID
    job_title: str | None = None
    company_name: str | None = None
    job_match_id: UUID | None = None
    version_number: int
    tailoring_model: str | None = None
    tailoring_status: TailoringStatusLiteral
    tailored_content: TailoredResumeContent
    tailoring_analysis: TailoringAnalysis
    source_content_hash: str
    job_content_hash: str
    created_at: datetime
    updated_at: datetime


class TailoredResumeSummary(BaseModel):
    id: UUID
    master_resume_id: int
    master_resume_filename: str | None = None
    job_id: UUID
    job_title: str | None = None
    company_name: str | None = None
    job_match_id: UUID | None = None
    version_number: int
    tailoring_model: str | None = None
    tailoring_status: TailoringStatusLiteral
    keywords_included_count: int
    warnings_count: int
    created_at: datetime
    updated_at: datetime


class SectionComparison(BaseModel):
    section: str
    changed: bool
    master_items: list[str] = Field(default_factory=list)
    tailored_items: list[str] = Field(default_factory=list)


class TailoredCompareResponse(BaseModel):
    tailored_resume_id: UUID
    version_number: int
    master_resume_id: int
    job_id: UUID
    sections: list[SectionComparison] = Field(default_factory=list)
    factual_integrity_warnings: list[str] = Field(default_factory=list)
