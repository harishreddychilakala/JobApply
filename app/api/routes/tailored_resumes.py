"""Protected routes for Milestone 6 AI Resume Tailoring Engine."""

import re
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.core.config import Settings, get_settings
from app.database.session import get_db
from app.models.user import User
from app.schemas.tailored_resume import (
    GenerateTailoredResumeRequest,
    TailoredCompareResponse,
    TailoredResumeContent,
    TailoredResumeResponse,
    TailoredResumeSummary,
    UpdateTailoredResumeRequest,
)
from app.services.resume_tailoring.export_service import export_resume_docx, export_resume_pdf
from app.services.resume_tailoring.tailoring_provider import GeminiTailoringProvider
from app.services.resume_tailoring.tailoring_service import (
    compare_tailored_to_master,
    generate_tailored_resume,
    get_tailored_resume,
    list_tailored_resumes,
    regenerate_tailored_resume,
    update_tailored_resume,
)

router = APIRouter(prefix="/tailored-resumes", tags=["Resume Tailoring"])

_SAFE_SLUG_RE = re.compile(r"[^a-zA-Z0-9_-]+")


def get_tailoring_provider(
    settings: Settings = Depends(get_settings),
) -> GeminiTailoringProvider:
    return GeminiTailoringProvider(settings)


@router.post(
    "/generate",
    response_model=TailoredResumeResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Generate a tailored resume version for a target job",
)
async def generate_endpoint(
    payload: GenerateTailoredResumeRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    provider: GeminiTailoringProvider = Depends(get_tailoring_provider),
) -> TailoredResumeResponse:
    return await generate_tailored_resume(
        db,
        current_user.id,
        payload.job_id,
        provider,
        master_resume_id=payload.master_resume_id,
    )


@router.get(
    "",
    response_model=list[TailoredResumeSummary],
    summary="List tailored resume versions",
)
def list_endpoint(
    job_id: UUID | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[TailoredResumeSummary]:
    return list_tailored_resumes(db, current_user.id, job_id=job_id)


@router.get(
    "/{resume_id}",
    response_model=TailoredResumeResponse,
    summary="Get a tailored resume version and its analysis",
)
def get_endpoint(
    resume_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TailoredResumeResponse:
    return get_tailored_resume(db, current_user.id, resume_id)


@router.put(
    "/{resume_id}",
    response_model=TailoredResumeResponse,
    summary="Save manual edits (updates draft or creates a new version)",
)
def update_endpoint(
    resume_id: UUID,
    payload: UpdateTailoredResumeRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TailoredResumeResponse:
    return update_tailored_resume(db, current_user.id, resume_id, payload)


@router.post(
    "/{resume_id}/regenerate",
    response_model=TailoredResumeResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Regenerate a brand-new tailored resume version preserving prior versions",
)
async def regenerate_endpoint(
    resume_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    provider: GeminiTailoringProvider = Depends(get_tailoring_provider),
) -> TailoredResumeResponse:
    return await regenerate_tailored_resume(db, current_user.id, resume_id, provider)


@router.get(
    "/{resume_id}/compare",
    response_model=TailoredCompareResponse,
    summary="Compare tailored resume version against confirmed master resume",
)
def compare_endpoint(
    resume_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TailoredCompareResponse:
    return compare_tailored_to_master(db, current_user.id, resume_id)


@router.get(
    "/{resume_id}/export",
    summary="Export tailored resume as ATS-friendly PDF or DOCX",
)
def export_endpoint(
    resume_id: UUID,
    format: str = Query(default="pdf", pattern="^(pdf|docx)$"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    record = get_tailored_resume(db, current_user.id, resume_id)
    content = TailoredResumeContent.model_validate(record.tailored_content)

    base_name = _SAFE_SLUG_RE.sub("_", content.header.full_name).strip("_") or "resume"
    company_slug = _SAFE_SLUG_RE.sub("_", record.company_name or "target").strip("_") or "target"
    filename = f"{base_name}_{company_slug}_v{record.version_number}.{format}"

    if format == "pdf":
        data = export_resume_pdf(content)
        media_type = "application/pdf"
    elif format == "docx":
        data = export_resume_docx(content)
        media_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported format.")

    return Response(
        content=data,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
