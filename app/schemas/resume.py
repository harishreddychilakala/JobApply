"""Strongly typed Pydantic schemas for Milestone 3 Resume Intelligence Engine."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ParsingStatus = Literal["pending", "parsed", "ocr_required", "failed"]
AiAnalysisStatus = Literal["not_started", "completed", "failed", "not_configured"]
ExtractionStatus = Literal["completed", "failed", "confirmed"]
ReconciliationState = Literal["matching", "missing", "conflicting", "only_in_profile"]


def _clean_optional(value: object) -> object:
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned or None
    return value


def _clean_str_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    seen: set[str] = set()
    result: list[str] = []
    for item in value:
        if not isinstance(item, str):
            continue
        text = item.strip()
        if not text:
            continue
        key = text.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(text)
    return result


def _validate_optional_url(value: str | None) -> str | None:
    if value is None:
        return None
    lower = value.lower()
    if lower.startswith("http://") or lower.startswith("https://"):
        return value
    # Treat bare social/domain links cautiously without rejecting valid AI-extracted strings abruptly.
    return None


class PersonalInformation(BaseModel):
    """Extracted personal and contact details."""

    full_name: str | None = Field(default=None, max_length=150)
    email: str | None = Field(default=None, max_length=255)
    phone_number: str | None = Field(default=None, max_length=40)
    location: str | None = Field(default=None, max_length=200)
    linkedin_url: str | None = Field(default=None, max_length=500)
    github_url: str | None = Field(default=None, max_length=500)
    portfolio_url: str | None = Field(default=None, max_length=500)

    @field_validator(
        "full_name",
        "email",
        "phone_number",
        "location",
        "linkedin_url",
        "github_url",
        "portfolio_url",
        mode="before",
    )
    @classmethod
    def clean_fields(cls, value: object) -> object:
        return _clean_optional(value)

    @field_validator("linkedin_url", "github_url", "portfolio_url")
    @classmethod
    def safe_urls(cls, value: str | None) -> str | None:
        return _validate_optional_url(value)


class EducationEntry(BaseModel):
    """Extracted academic qualification entry."""

    institution: str | None = Field(default=None, max_length=200)
    degree: str | None = Field(default=None, max_length=150)
    specialization: str | None = Field(default=None, max_length=150)
    start_year: int | None = Field(default=None, ge=1950, le=2050)
    graduation_year: int | None = Field(default=None, ge=1950, le=2050)
    cgpa_or_percentage: str | None = Field(default=None, max_length=50)

    @field_validator("institution", "degree", "specialization", "cgpa_or_percentage", mode="before")
    @classmethod
    def clean_fields(cls, value: object) -> object:
        return _clean_optional(value)


class CategorizedSkills(BaseModel):
    """Technical skills grouped into standard resume categories."""

    programming_languages: list[str] = Field(default_factory=list)
    frameworks: list[str] = Field(default_factory=list)
    databases: list[str] = Field(default_factory=list)
    cloud_technologies: list[str] = Field(default_factory=list)
    devops_tools: list[str] = Field(default_factory=list)
    ai_ml_technologies: list[str] = Field(default_factory=list)
    other_technical_skills: list[str] = Field(default_factory=list)

    @field_validator(
        "programming_languages",
        "frameworks",
        "databases",
        "cloud_technologies",
        "devops_tools",
        "ai_ml_technologies",
        "other_technical_skills",
        mode="before",
    )
    @classmethod
    def clean_lists(cls, value: object) -> list[str]:
        return _clean_str_list(value)


class SkillEntry(BaseModel):
    """Individual extracted skill entry with optional category and explicit evidence."""

    skill_name: str = Field(..., min_length=1, max_length=120)
    category: str | None = Field(default=None, max_length=100)
    evidence: str | None = Field(default=None, max_length=300)

    @field_validator("skill_name", mode="before")
    @classmethod
    def strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("category", "evidence", mode="before")
    @classmethod
    def clean_optionals(cls, value: object) -> object:
        return _clean_optional(value)


class ExperienceEntry(BaseModel):
    """Extracted work or internship experience entry."""

    company: str | None = Field(default=None, max_length=200)
    role: str | None = Field(default=None, max_length=200)
    employment_type: str | None = Field(default=None, max_length=80)
    duration: str | None = Field(default=None, max_length=120)
    responsibilities: list[str] = Field(default_factory=list)
    achievements: list[str] = Field(default_factory=list)

    @field_validator("company", "role", "employment_type", "duration", mode="before")
    @classmethod
    def clean_fields(cls, value: object) -> object:
        return _clean_optional(value)

    @field_validator("responsibilities", "achievements", mode="before")
    @classmethod
    def clean_lists(cls, value: object) -> list[str]:
        return _clean_str_list(value)


class ProjectEntry(BaseModel):
    """Extracted project entry."""

    project_name: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    technologies_used: list[str] = Field(default_factory=list)
    contributions: list[str] = Field(default_factory=list)
    achievements: list[str] = Field(default_factory=list)

    @field_validator("project_name", "description", mode="before")
    @classmethod
    def clean_fields(cls, value: object) -> object:
        return _clean_optional(value)

    @field_validator("technologies_used", "contributions", "achievements", mode="before")
    @classmethod
    def clean_lists(cls, value: object) -> list[str]:
        return _clean_str_list(value)


class CertificationEntry(BaseModel):
    """Extracted certification entry."""

    certification_name: str = Field(..., min_length=1, max_length=200)
    issuing_organization: str | None = Field(default=None, max_length=200)
    issue_date: str | None = Field(default=None, max_length=80)
    credential_url: str | None = Field(default=None, max_length=500)

    @field_validator("certification_name", mode="before")
    @classmethod
    def strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("issuing_organization", "issue_date", "credential_url", mode="before")
    @classmethod
    def clean_fields(cls, value: object) -> object:
        return _clean_optional(value)

    @field_validator("credential_url")
    @classmethod
    def safe_url(cls, value: str | None) -> str | None:
        return _validate_optional_url(value)


class LanguageEntry(BaseModel):
    """Extracted spoken/written language entry."""

    language: str = Field(..., min_length=1, max_length=100)
    proficiency: str | None = Field(default=None, max_length=60)

    @field_validator("language", mode="before")
    @classmethod
    def strip_lang(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("proficiency", mode="before")
    @classmethod
    def clean_prof(cls, value: object) -> object:
        return _clean_optional(value)


class AdditionalInformation(BaseModel):
    """Additional resume sections."""

    languages: list[LanguageEntry] = Field(default_factory=list)
    achievements: list[str] = Field(default_factory=list)
    publications: list[str] = Field(default_factory=list)
    extracurricular_activities: list[str] = Field(default_factory=list)

    @field_validator("achievements", "publications", "extracurricular_activities", mode="before")
    @classmethod
    def clean_lists(cls, value: object) -> list[str]:
        return _clean_str_list(value)


class ExtractedResumeProfile(BaseModel):
    """Validated structured representation extracted strictly from resume content."""

    personal_information: PersonalInformation = Field(default_factory=PersonalInformation)
    education: list[EducationEntry] = Field(default_factory=list)
    technical_skills: CategorizedSkills = Field(default_factory=CategorizedSkills)
    skill_entries: list[SkillEntry] = Field(default_factory=list)
    experience: list[ExperienceEntry] = Field(default_factory=list)
    projects: list[ProjectEntry] = Field(default_factory=list)
    certifications: list[CertificationEntry] = Field(default_factory=list)
    additional_information: AdditionalInformation = Field(default_factory=AdditionalInformation)
    uncertainty_notes: list[str] = Field(default_factory=list)

    @field_validator("uncertainty_notes", mode="before")
    @classmethod
    def clean_notes(cls, value: object) -> list[str]:
        return _clean_str_list(value)


class ResumeAnalysisStatus(BaseModel):
    """Compact parsing and AI analysis status snapshot."""

    parsing_status: ParsingStatus
    ai_analysis_status: AiAnalysisStatus
    extraction_status: ExtractionStatus | None = None
    extraction_error: str | None = None


class ResumeUploadResponse(BaseModel):
    """Response payload returned after uploading a resume (no storage path exposed)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    original_filename: str
    file_type: Literal["pdf", "docx"]
    file_size: int
    file_hash: str
    parsing_status: ParsingStatus
    ai_analysis_status: AiAnalysisStatus
    is_master_resume: bool
    uploaded_at: datetime
    updated_at: datetime
    message: str


class ResumeResponse(BaseModel):
    """Resume record metadata for library and detail endpoints."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    original_filename: str
    file_type: Literal["pdf", "docx"]
    file_size: int
    file_hash: str
    parsing_status: ParsingStatus
    ai_analysis_status: AiAnalysisStatus
    is_master_resume: bool
    uploaded_at: datetime
    updated_at: datetime
    latest_extraction_id: int | None = None
    latest_extraction_status: ExtractionStatus | None = None
    latest_extraction_error: str | None = None


class ReconciliationField(BaseModel):
    """Field-by-field comparison between existing manual profile and extracted resume."""

    field: str
    label: str
    status: ReconciliationState
    existing_value: str | None = None
    extracted_value: str | None = None


class SkillReconciliation(BaseModel):
    """Skill comparison between manual profile skills and extracted resume skills."""

    matching: list[str] = Field(default_factory=list)
    missing_in_profile: list[str] = Field(default_factory=list)
    only_in_profile: list[str] = Field(default_factory=list)


class ReconciliationSummary(BaseModel):
    """Counts summarizing reconciliation state."""

    matching: int = 0
    missing: int = 0
    conflicting: int = 0
    only_in_profile: int = 0
    missing_skills: int = 0


class ProfileReconciliation(BaseModel):
    """Complete reconciliation report between manual profile and extracted resume data."""

    fields: list[ReconciliationField] = Field(default_factory=list)
    skills: SkillReconciliation = Field(default_factory=SkillReconciliation)
    summary: ReconciliationSummary = Field(default_factory=ReconciliationSummary)


class ResumeExtractionResponse(BaseModel):
    """Full AI extraction response with live profile reconciliation report."""

    id: int
    resume_id: int
    extracted_profile: ExtractedResumeProfile
    extraction_model: str | None = None
    extraction_status: ExtractionStatus
    extraction_error: str | None = None
    created_at: datetime
    updated_at: datetime
    reconciliation: ProfileReconciliation


class ResumeExtractionUpdateRequest(BaseModel):
    """Payload to save user edits to an extracted resume profile."""

    extracted_profile: ExtractedResumeProfile


class ConfirmExtractionRequest(BaseModel):
    """Explicit confirmation payload selecting which fields/skills to apply to profile."""

    apply_fields: list[str] = Field(default_factory=list)
    add_skills: list[str] = Field(default_factory=list)
    add_certifications: bool = False
    add_languages: bool = False
    extracted_profile: ExtractedResumeProfile | None = None


class ConfirmExtractionResponse(BaseModel):
    """Confirmation outcome detailing every profile update applied."""

    message: str
    updated_fields: list[str] = Field(default_factory=list)
    added_skills: list[str] = Field(default_factory=list)
    added_certifications: int = 0
    added_languages: int = 0
    extraction: ResumeExtractionResponse
