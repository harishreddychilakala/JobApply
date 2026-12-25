"""Protected routes for Milestone 3 Resume Intelligence Engine."""

from fastapi import APIRouter, Depends, File, Response, UploadFile, status
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.core.config import Settings, get_settings
from app.database.session import get_db
from app.models.user import User
from app.schemas.resume import (
    ConfirmExtractionRequest,
    ConfirmExtractionResponse,
    ResumeExtractionResponse,
    ResumeExtractionUpdateRequest,
    ResumeResponse,
    ResumeUploadResponse,
)
from app.services.resume.gemini_provider import GeminiProvider
from app.services.resume.resume_service import (
    analyze_resume,
    confirm_extraction_to_profile,
    delete_user_resume,
    get_resume_extraction,
    get_user_resume,
    list_user_resumes,
    set_master_resume,
    update_resume_extraction,
    upload_resume,
)
from app.services.resume.storage_service import LocalPrivateStorageBackend, ResumeStorageBackend

router = APIRouter(prefix="/resumes", tags=["Resumes"])


def get_storage_backend(settings: Settings = Depends(get_settings)) -> ResumeStorageBackend:
    """Dependency injecting the active private resume storage backend."""
    return LocalPrivateStorageBackend(settings.resolved_resume_storage_path)


def get_ai_provider(settings: Settings = Depends(get_settings)) -> GeminiProvider:
    """Dependency injecting the reusable Gemini structured extraction provider."""
    return GeminiProvider(settings)


@router.post(
    "/upload",
    response_model=ResumeUploadResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a PDF or DOCX resume to private storage",
)
async def upload_resume_endpoint(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    storage: ResumeStorageBackend = Depends(get_storage_backend),
) -> ResumeUploadResponse:
    return await upload_resume(db, current_user.id, file, storage, settings)


@router.get(
    "",
    response_model=list[ResumeResponse],
    summary="List uploaded resumes",
)
def list_resumes_endpoint(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ResumeResponse]:
    return list_user_resumes(db, current_user.id)


@router.get(
    "/{resume_id}",
    response_model=ResumeResponse,
    summary="Get resume metadata",
)
def get_resume_endpoint(
    resume_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ResumeResponse:
    return get_user_resume(db, current_user.id, resume_id)


@router.post(
    "/{resume_id}/analyze",
    response_model=ResumeExtractionResponse,
    summary="Parse resume and run Gemini AI structured extraction",
)
def analyze_resume_endpoint(
    resume_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: ResumeStorageBackend = Depends(get_storage_backend),
    ai_provider: GeminiProvider = Depends(get_ai_provider),
) -> ResumeExtractionResponse:
    return analyze_resume(db, current_user.id, resume_id, storage, ai_provider)


@router.get(
    "/{resume_id}/extraction",
    response_model=ResumeExtractionResponse,
    summary="Get latest extracted profile and reconciliation report",
)
def get_extraction_endpoint(
    resume_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ResumeExtractionResponse:
    return get_resume_extraction(db, current_user.id, resume_id)


@router.put(
    "/{resume_id}/extraction",
    response_model=ResumeExtractionResponse,
    summary="Update extracted resume information after review",
)
def update_extraction_endpoint(
    resume_id: int,
    payload: ResumeExtractionUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ResumeExtractionResponse:
    return update_resume_extraction(db, current_user.id, resume_id, payload.extracted_profile)


@router.post(
    "/{resume_id}/confirm",
    response_model=ConfirmExtractionResponse,
    summary="Confirm and apply selected extracted fields/skills to personal profile",
)
def confirm_extraction_endpoint(
    resume_id: int,
    payload: ConfirmExtractionRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConfirmExtractionResponse:
    return confirm_extraction_to_profile(db, current_user.id, resume_id, payload)


@router.post(
    "/{resume_id}/set-master",
    response_model=ResumeResponse,
    summary="Set a resume as the single active master resume",
)
def set_master_resume_endpoint(
    resume_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ResumeResponse:
    return set_master_resume(db, current_user.id, resume_id)


@router.delete(
    "/{resume_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a resume and its private file",
)
def delete_resume_endpoint(
    resume_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: ResumeStorageBackend = Depends(get_storage_backend),
) -> Response:
    delete_user_resume(db, current_user.id, resume_id, storage)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
