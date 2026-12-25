"""Core Resume Intelligence Engine orchestration service."""

from hashlib import sha256
from io import BytesIO
import logging
from pathlib import Path
import re
from typing import Literal
from zipfile import BadZipFile, ZipFile

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.profile import UserSkill
from app.models.resume import Resume, ResumeExtraction
from app.schemas.resume import (
    ConfirmExtractionRequest,
    ConfirmExtractionResponse,
    ExtractedResumeProfile,
    ResumeExtractionResponse,
    ResumeResponse,
    ResumeUploadResponse,
)
from app.services.profile_service import get_or_create_profile, list_skills
from app.services.resume.document_parser import (
    DocumentParsingError,
    OcrRequiredError,
    parse_resume_document,
)
from app.services.resume.gemini_provider import (
    AiExtractionError,
    AiNotConfiguredError,
    GeminiProvider,
)
from app.services.resume.reconciliation import (
    extract_skill_category_lookup,
    reconcile_with_profile,
)
from app.services.resume.storage_service import ResumeStorageBackend, StorageError

logger = logging.getLogger(__name__)

_ALLOWED_EXTENSIONS = {".pdf": "pdf", ".docx": "docx"}
_ALLOWED_MIME_TYPES = {
    "pdf": frozenset({"application/pdf", "application/octet-stream", "application/x-pdf"}),
    "docx": frozenset(
        {
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/octet-stream",
            "application/zip",
        }
    ),
}
_SAFE_DISPLAY_NAME_RE = re.compile(r"[^\w.\- ()]+")
_PDF_MAGIC = b"%PDF-"
_ZIP_MAGIC = b"PK\x03\x04"


def _sanitize_display_filename(raw_name: str | None) -> str:
    base = Path((raw_name or "resume").replace("\\", "/")).name
    cleaned = _SAFE_DISPLAY_NAME_RE.sub("_", base).strip()
    if not cleaned:
        cleaned = "resume"
    return cleaned[:200]


def _validate_file_signature(content: bytes, file_type: Literal["pdf", "docx"]) -> None:
    if file_type == "pdf":
        if not content.startswith(_PDF_MAGIC):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="File signature does not match a valid PDF document.",
            )
        return

    if not content.startswith(_ZIP_MAGIC):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File signature does not match a valid DOCX document.",
        )
    try:
        with ZipFile(BytesIO(content)) as archive:
            names = set(archive.namelist())
            if "[Content_Types].xml" not in names or not any(n.startswith("word/") for n in names):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Uploaded ZIP archive is not a valid DOCX document.",
                )
    except BadZipFile as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The uploaded DOCX file appears corrupted or invalid.",
        ) from exc


def _to_resume_response(resume: Resume, latest: ResumeExtraction | None) -> ResumeResponse:
    return ResumeResponse(
        id=resume.id,
        original_filename=resume.original_filename,
        file_type=resume.file_type,  # type: ignore[arg-type]
        file_size=resume.file_size,
        file_hash=resume.file_hash,
        parsing_status=resume.parsing_status,  # type: ignore[arg-type]
        ai_analysis_status=resume.ai_analysis_status,  # type: ignore[arg-type]
        is_master_resume=resume.is_master_resume,
        uploaded_at=resume.uploaded_at,
        updated_at=resume.updated_at,
        latest_extraction_id=latest.id if latest else None,
        latest_extraction_status=latest.extraction_status if latest else None,  # type: ignore[arg-type]
        latest_extraction_error=latest.extraction_error if latest else None,
    )


def _get_owned_resume(db: Session, user_id: int, resume_id: int) -> Resume:
    resume = db.scalar(
        select(Resume).where(Resume.id == resume_id, Resume.user_id == user_id).limit(1)
    )
    if resume is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resume not found.")
    return resume


def _get_latest_extraction(db: Session, user_id: int, resume_id: int) -> ResumeExtraction | None:
    return db.scalar(
        select(ResumeExtraction)
        .where(ResumeExtraction.resume_id == resume_id, ResumeExtraction.user_id == user_id)
        .order_by(ResumeExtraction.created_at.desc(), ResumeExtraction.id.desc())
        .limit(1)
    )


def _build_extraction_response(
    db: Session,
    user_id: int,
    extraction: ResumeExtraction,
) -> ResumeExtractionResponse:
    validated_profile = ExtractedResumeProfile.model_validate(extraction.extracted_profile or {})
    profile = get_or_create_profile(db, user_id)
    skills = list_skills(db, user_id)
    reconciliation = reconcile_with_profile(profile, skills, validated_profile)
    return ResumeExtractionResponse(
        id=extraction.id,
        resume_id=extraction.resume_id,
        extracted_profile=validated_profile,
        extraction_model=extraction.extraction_model,
        extraction_status=extraction.extraction_status,  # type: ignore[arg-type]
        extraction_error=extraction.extraction_error,
        created_at=extraction.created_at,
        updated_at=extraction.updated_at,
        reconciliation=reconciliation,
    )


async def upload_resume(
    db: Session,
    user_id: int,
    upload: UploadFile,
    storage: ResumeStorageBackend,
    settings: Settings,
) -> ResumeUploadResponse:
    """Validate, deduplicate, privately store, and register a PDF/DOCX resume."""
    display_name = _sanitize_display_filename(upload.filename)
    ext = Path(display_name).suffix.lower()
    file_type = _ALLOWED_EXTENSIONS.get(ext)
    if file_type is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported file format. Only PDF and DOCX resumes are allowed.",
        )

    mime_type = (upload.content_type or "").split(";", 1)[0].strip().lower()
    if mime_type and mime_type not in _ALLOWED_MIME_TYPES[file_type]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid MIME type '{mime_type}' for a .{file_type} file.",
        )

    max_bytes = settings.max_resume_upload_bytes
    content = await upload.read(max_bytes + 1)
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The uploaded file is empty.",
        )
    if len(content) > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"File exceeds the maximum allowed upload size of {settings.max_resume_upload_mb} MB.",
        )

    _validate_file_signature(content, file_type)  # type: ignore[arg-type]

    file_hash = sha256(content).hexdigest()
    duplicate = db.scalar(
        select(Resume.id)
        .where(Resume.user_id == user_id, Resume.file_hash == file_hash)
        .limit(1)
    )
    if duplicate is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This exact resume file has already been uploaded.",
        )

    # Validate text extraction before persisting so corrupted/scanned PDFs give immediate feedback.
    parsing_status = "parsed"
    message = "Resume uploaded and parsed successfully. Ready for Gemini AI analysis."
    try:
        parse_resume_document(content, file_type)
    except OcrRequiredError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except DocumentParsingError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    has_master = (
        db.scalar(
            select(Resume.id)
            .where(Resume.user_id == user_id, Resume.is_master_resume.is_(True))
            .limit(1)
        )
        is not None
    )

    try:
        storage_key = storage.save(content, file_type)
    except StorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to store uploaded resume privately.",
        ) from exc

    resume = Resume(
        user_id=user_id,
        original_filename=display_name,
        storage_key=storage_key,
        file_type=file_type,
        file_size=len(content),
        file_hash=file_hash,
        parsing_status=parsing_status,
        ai_analysis_status="not_started",
        is_master_resume=not has_master,
    )
    db.add(resume)

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        try:
            storage.delete(storage_key)
        except StorageError:
            pass
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This resume could not be saved because a duplicate record exists.",
        ) from exc

    db.refresh(resume)
    logger.info(
        "Resume uploaded privately.",
        extra={
            "event": "resume.uploaded",
            "user_id": user_id,
            "resume_id": resume.id,
            "file_type": file_type,
            "file_size": len(content),
        },
    )

    return ResumeUploadResponse(
        id=resume.id,
        original_filename=resume.original_filename,
        file_type=resume.file_type,  # type: ignore[arg-type]
        file_size=resume.file_size,
        file_hash=resume.file_hash,
        parsing_status=resume.parsing_status,  # type: ignore[arg-type]
        ai_analysis_status=resume.ai_analysis_status,  # type: ignore[arg-type]
        is_master_resume=resume.is_master_resume,
        uploaded_at=resume.uploaded_at,
        updated_at=resume.updated_at,
        message=message,
    )


def list_user_resumes(db: Session, user_id: int) -> list[ResumeResponse]:
    resumes = list(
        db.scalars(
            select(Resume)
            .where(Resume.user_id == user_id)
            .order_by(Resume.is_master_resume.desc(), Resume.uploaded_at.desc(), Resume.id.desc())
        ).all()
    )
    results: list[ResumeResponse] = []
    for resume in resumes:
        latest = _get_latest_extraction(db, user_id, resume.id)
        results.append(_to_resume_response(resume, latest))
    return results


def get_user_resume(db: Session, user_id: int, resume_id: int) -> ResumeResponse:
    resume = _get_owned_resume(db, user_id, resume_id)
    latest = _get_latest_extraction(db, user_id, resume.id)
    return _to_resume_response(resume, latest)


def analyze_resume(
    db: Session,
    user_id: int,
    resume_id: int,
    storage: ResumeStorageBackend,
    ai_provider: GeminiProvider,
) -> ResumeExtractionResponse:
    """Parse stored document and run structured Gemini extraction, preserving history."""
    resume = _get_owned_resume(db, user_id, resume_id)

    try:
        raw_bytes = storage.read(resume.storage_key)
    except StorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Stored resume document could not be read.",
        ) from exc

    try:
        parsed = parse_resume_document(raw_bytes, resume.file_type)
        resume.parsing_status = "parsed"
    except OcrRequiredError as exc:
        resume.parsing_status = "ocr_required"
        resume.ai_analysis_status = "failed"
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except DocumentParsingError as exc:
        resume.parsing_status = "failed"
        resume.ai_analysis_status = "failed"
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    try:
        ai_result = ai_provider.extract_resume_profile(parsed.text)
    except AiNotConfiguredError as exc:
        resume.ai_analysis_status = "not_configured"
        extraction = ResumeExtraction(
            resume_id=resume.id,
            user_id=user_id,
            extracted_profile=ExtractedResumeProfile().model_dump(),
            extraction_model=ai_provider.model_name,
            extraction_status="failed",
            extraction_error=str(exc),
        )
        db.add(extraction)
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except AiExtractionError as exc:
        resume.ai_analysis_status = "failed"
        extraction = ResumeExtraction(
            resume_id=resume.id,
            user_id=user_id,
            extracted_profile=ExtractedResumeProfile().model_dump(),
            extraction_model=ai_provider.model_name,
            extraction_status="failed",
            extraction_error=str(exc),
        )
        db.add(extraction)
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    resume.ai_analysis_status = "completed"
    extraction = ResumeExtraction(
        resume_id=resume.id,
        user_id=user_id,
        extracted_profile=ai_result.profile.model_dump(),
        extraction_model=ai_result.model,
        extraction_status="completed",
        extraction_error=None,
    )
    db.add(extraction)
    db.commit()
    db.refresh(extraction)

    logger.info(
        "Resume analyzed successfully.",
        extra={
            "event": "resume.analyzed",
            "user_id": user_id,
            "resume_id": resume.id,
            "extraction_id": extraction.id,
            "model": ai_result.model,
        },
    )
    return _build_extraction_response(db, user_id, extraction)


def get_resume_extraction(
    db: Session,
    user_id: int,
    resume_id: int,
) -> ResumeExtractionResponse:
    _get_owned_resume(db, user_id, resume_id)
    extraction = _get_latest_extraction(db, user_id, resume_id)
    if extraction is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No extraction exists yet for this resume. Run analysis first.",
        )
    return _build_extraction_response(db, user_id, extraction)


def update_resume_extraction(
    db: Session,
    user_id: int,
    resume_id: int,
    extracted_profile: ExtractedResumeProfile,
) -> ResumeExtractionResponse:
    _get_owned_resume(db, user_id, resume_id)
    extraction = _get_latest_extraction(db, user_id, resume_id)
    if extraction is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No extraction exists yet for this resume.",
        )

    extraction.extracted_profile = extracted_profile.model_dump()
    if extraction.extraction_status == "failed":
        extraction.extraction_status = "completed"
        extraction.extraction_error = None
    db.commit()
    db.refresh(extraction)
    return _build_extraction_response(db, user_id, extraction)


def confirm_extraction_to_profile(
    db: Session,
    user_id: int,
    resume_id: int,
    payload: ConfirmExtractionRequest,
) -> ConfirmExtractionResponse:
    """Explicitly apply user-selected extracted fields and skills into M2 profile."""
    _get_owned_resume(db, user_id, resume_id)
    extraction = _get_latest_extraction(db, user_id, resume_id)
    if extraction is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No extraction exists yet for this resume.",
        )

    if payload.extracted_profile is not None:
        extraction.extracted_profile = payload.extracted_profile.model_dump()

    extracted = ExtractedResumeProfile.model_validate(extraction.extracted_profile or {})
    profile = get_or_create_profile(db, user_id)
    primary_edu = extracted.education[0] if extracted.education else None
    personal = extracted.personal_information

    field_values: dict[str, object] = {
        "full_name": personal.full_name,
        "phone_number": personal.phone_number,
        "linkedin_url": personal.linkedin_url,
        "github_url": personal.github_url,
        "portfolio_url": personal.portfolio_url,
        "university": primary_edu.institution if primary_edu else None,
        "degree": primary_edu.degree if primary_edu else None,
        "specialization": primary_edu.specialization if primary_edu else None,
        "graduation_year": primary_edu.graduation_year if primary_edu else None,
    }

    updated_fields: list[str] = []
    for field_name in payload.apply_fields:
        if field_name in field_values and field_values[field_name] is not None:
            setattr(profile, field_name, field_values[field_name])
            updated_fields.append(field_name)

    added_skills: list[str] = []
    if payload.add_skills:
        category_lookup = extract_skill_category_lookup(extracted)
        existing_lower = {
            name.strip().casefold()
            for name in db.scalars(
                select(UserSkill.skill_name).where(UserSkill.user_id == user_id)
            ).all()
        }
        for raw_skill in payload.add_skills:
            skill_name = raw_skill.strip()
            key = skill_name.casefold()
            if not skill_name or key in existing_lower:
                continue
            db.add(
                UserSkill(
                    user_id=user_id,
                    skill_name=skill_name,
                    skill_category=category_lookup.get(key, "Technical"),
                    # Never infer proficiency without explicit user/resume evidence.
                    proficiency_level=None,
                )
            )
            existing_lower.add(key)
            added_skills.append(skill_name)

    added_certifications = 0
    if payload.add_certifications and extracted.certifications:
        existing_certs = list(profile.certifications or [])
        existing_cert_names = {
            str(item.get("name", "")).strip().casefold()
            for item in existing_certs
            if isinstance(item, dict)
        }
        for cert in extracted.certifications:
            key = cert.certification_name.strip().casefold()
            if key in existing_cert_names:
                continue
            year_match = re.search(r"\b(19|20)\d{2}\b", cert.issue_date or "")
            existing_certs.append(
                {
                    "name": cert.certification_name,
                    "issuer": cert.issuing_organization,
                    "issue_year": int(year_match.group(0)) if year_match else None,
                    "credential_url": cert.credential_url,
                }
            )
            existing_cert_names.add(key)
            added_certifications += 1
        profile.certifications = existing_certs

    added_languages = 0
    if payload.add_languages and extracted.additional_information.languages:
        existing_langs = list(profile.languages or [])
        existing_lang_names = {
            str(item.get("language", "")).strip().casefold()
            for item in existing_langs
            if isinstance(item, dict)
        }
        for lang in extracted.additional_information.languages:
            key = lang.language.strip().casefold()
            if key in existing_lang_names:
                continue
            existing_langs.append({"language": lang.language, "proficiency": lang.proficiency})
            existing_lang_names.add(key)
            added_languages += 1
        profile.languages = existing_langs

    extraction.extraction_status = "confirmed"
    db.commit()
    db.refresh(extraction)

    logger.info(
        "Resume extraction confirmed to profile.",
        extra={
            "event": "resume.confirmed",
            "user_id": user_id,
            "resume_id": resume_id,
            "updated_field_count": len(updated_fields),
            "added_skill_count": len(added_skills),
        },
    )

    return ConfirmExtractionResponse(
        message="Confirmed resume updates applied to your personal profile.",
        updated_fields=updated_fields,
        added_skills=added_skills,
        added_certifications=added_certifications,
        added_languages=added_languages,
        extraction=_build_extraction_response(db, user_id, extraction),
    )


def set_master_resume(db: Session, user_id: int, resume_id: int) -> ResumeResponse:
    target = _get_owned_resume(db, user_id, resume_id)

    # Clear existing master first within the same transaction so partial unique index stays satisfied.
    current_masters = list(
        db.scalars(
            select(Resume).where(
                Resume.user_id == user_id,
                Resume.is_master_resume.is_(True),
                Resume.id != resume_id,
            )
        ).all()
    )
    for master in current_masters:
        master.is_master_resume = False
    if current_masters:
        db.flush()

    target.is_master_resume = True
    db.commit()
    db.refresh(target)
    latest = _get_latest_extraction(db, user_id, target.id)
    return _to_resume_response(target, latest)


def delete_user_resume(
    db: Session,
    user_id: int,
    resume_id: int,
    storage: ResumeStorageBackend,
) -> None:
    resume = _get_owned_resume(db, user_id, resume_id)
    storage_key = resume.storage_key
    was_master = resume.is_master_resume

    db.delete(resume)
    db.flush()

    if was_master:
        next_resume = db.scalar(
            select(Resume)
            .where(Resume.user_id == user_id)
            .order_by(func.coalesce(Resume.uploaded_at, Resume.id).desc(), Resume.id.desc())
            .limit(1)
        )
        if next_resume is not None:
            next_resume.is_master_resume = True

    db.commit()

    try:
        storage.delete(storage_key)
    except StorageError:
        logger.warning(
            "Resume record deleted but private file cleanup failed.",
            extra={"event": "resume.storage_cleanup_failed", "resume_id": resume_id},
        )
