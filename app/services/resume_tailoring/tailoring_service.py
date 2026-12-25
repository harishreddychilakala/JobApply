"""Orchestration service for Milestone 6 AI Resume Tailoring Engine."""

from datetime import datetime, timezone
from hashlib import sha256
import logging
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.job import Job
from app.models.job_match import JobMatch, JobRequirements
from app.models.resume import Resume, ResumeExtraction
from app.models.tailored_resume import TailoredResume
from app.schemas.resume import ExtractedResumeProfile
from app.schemas.tailored_resume import (
    SectionComparison,
    TailoredCompareResponse,
    TailoredResumeContent,
    TailoredResumeResponse,
    TailoredResumeSummary,
    TailoringAnalysis,
    UpdateTailoredResumeRequest,
)
from app.services.job_matching.matching_service import (
    CandidateNotReadyError,
    build_verified_candidate_context,
)
from app.services.job_matching.requirement_extraction import (
    ExtractedJobRequirements,
    compute_job_content_hash,
)
from app.services.job_matching.scoring_service import VerifiedCandidateContext
from app.services.resume_tailoring.integrity_validator import enforce_factual_integrity
from app.services.resume_tailoring.tailoring_provider import (
    GeminiTailoringProvider,
    TailoringAiError,
    TailoringAiNotConfiguredError,
)

logger = logging.getLogger(__name__)


def _build_candidate_for_resume(
    db: Session,
    user_id: int,
    master_resume_id: int | None = None,
) -> VerifiedCandidateContext:
    """Resolve verified context strictly from a confirmed master resume."""
    if master_resume_id is None:
        try:
            return build_verified_candidate_context(db, user_id)
        except CandidateNotReadyError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc

    resume = db.scalar(
        select(Resume).where(Resume.id == master_resume_id, Resume.user_id == user_id).limit(1)
    )
    if resume is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Master resume not found.")
    if not resume.is_master_resume:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only the active master resume can be used to generate tailored versions.",
        )
    try:
        return build_verified_candidate_context(db, user_id)
    except CandidateNotReadyError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


def _next_version_number(db: Session, user_id: int, master_resume_id: int, job_id: UUID) -> int:
    current_max = db.scalar(
        select(func.max(TailoredResume.version_number)).where(
            TailoredResume.user_id == user_id,
            TailoredResume.master_resume_id == master_resume_id,
            TailoredResume.job_id == job_id,
        )
    )
    return int(current_max or 0) + 1


def _to_response(record: TailoredResume, master: Resume | None, job: Job | None) -> TailoredResumeResponse:
    return TailoredResumeResponse(
        id=record.id,
        master_resume_id=record.master_resume_id,
        master_resume_filename=master.original_filename if master else None,
        job_id=record.job_id,
        job_title=job.title if job else None,
        company_name=job.company_name if job else None,
        job_match_id=record.job_match_id,
        version_number=record.version_number,
        tailoring_model=record.tailoring_model,
        tailoring_status=record.tailoring_status,  # type: ignore[arg-type]
        tailored_content=TailoredResumeContent.model_validate(record.tailored_content or {}),
        tailoring_analysis=TailoringAnalysis.model_validate(record.tailoring_analysis or {}),
        source_content_hash=record.source_content_hash,
        job_content_hash=record.job_content_hash,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _to_summary(record: TailoredResume, master: Resume | None, job: Job | None) -> TailoredResumeSummary:
    analysis = TailoringAnalysis.model_validate(record.tailoring_analysis or {})
    return TailoredResumeSummary(
        id=record.id,
        master_resume_id=record.master_resume_id,
        master_resume_filename=master.original_filename if master else None,
        job_id=record.job_id,
        job_title=job.title if job else None,
        company_name=job.company_name if job else None,
        job_match_id=record.job_match_id,
        version_number=record.version_number,
        tailoring_model=record.tailoring_model,
        tailoring_status=record.tailoring_status,  # type: ignore[arg-type]
        keywords_included_count=len(analysis.keywords_included),
        warnings_count=len(analysis.factual_integrity_warnings),
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _get_owned_record(db: Session, user_id: int, tailored_id: UUID) -> TailoredResume:
    record = db.scalar(
        select(TailoredResume)
        .where(TailoredResume.id == tailored_id, TailoredResume.user_id == user_id)
        .limit(1)
    )
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tailored resume not found.")
    return record


async def generate_tailored_resume(
    db: Session,
    user_id: int,
    job_id: UUID,
    provider: GeminiTailoringProvider,
    *,
    master_resume_id: int | None = None,
) -> TailoredResumeResponse:
    """Generate a new versioned tailored resume without modifying the master resume."""
    candidate = _build_candidate_for_resume(db, user_id, master_resume_id)

    job = db.scalar(select(Job).where(Job.id == job_id, Job.user_id == user_id).limit(1))
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target job not found.")

    req_row = db.scalar(select(JobRequirements).where(JobRequirements.job_id == job.id).limit(1))
    requirements = (
        ExtractedJobRequirements.model_validate(req_row.requirements_data or {})
        if (req_row and req_row.requirements_data)
        else None
    )

    latest_match = db.scalar(
        select(JobMatch)
        .where(JobMatch.user_id == user_id, JobMatch.job_id == job.id, JobMatch.is_latest.is_(True))
        .limit(1)
    )

    try:
        ai_result = await provider.generate_tailored_resume_async(candidate, job, requirements)
    except TailoringAiNotConfiguredError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except TailoringAiError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    clean_content, clean_analysis = enforce_factual_integrity(
        candidate,
        ai_result.payload.tailored_content,
        ai_result.payload.tailoring_analysis,
    )

    version_number = _next_version_number(db, user_id, candidate.resume_id, job.id)
    now = datetime.now(timezone.utc)
    record = TailoredResume(
        user_id=user_id,
        master_resume_id=candidate.resume_id,
        job_id=job.id,
        job_match_id=latest_match.id if latest_match else None,
        version_number=version_number,
        tailoring_model=ai_result.model,
        tailoring_status="draft",
        tailored_content=clean_content.model_dump(),
        tailoring_analysis=clean_analysis.model_dump(),
        source_content_hash=sha256(candidate.input_fingerprint_seed.encode("utf-8")).hexdigest(),
        job_content_hash=compute_job_content_hash(job),
        created_at=now,
        updated_at=now,
    )
    db.add(record)
    db.commit()
    db.refresh(record)

    master = db.get(Resume, candidate.resume_id)
    logger.info(
        "Tailored resume generated.",
        extra={
            "event": "tailoring.generated",
            "version": version_number,
            "model": ai_result.model,
            "warnings_count": len(clean_analysis.factual_integrity_warnings),
        },
    )
    return _to_response(record, master, job)


def list_tailored_resumes(
    db: Session,
    user_id: int,
    *,
    job_id: UUID | None = None,
) -> list[TailoredResumeSummary]:
    stmt = (
        select(TailoredResume)
        .where(TailoredResume.user_id == user_id)
        .order_by(TailoredResume.created_at.desc(), TailoredResume.version_number.desc())
    )
    if job_id is not None:
        stmt = stmt.where(TailoredResume.job_id == job_id)
    records = list(db.scalars(stmt).all())

    master_ids = {r.master_resume_id for r in records}
    job_ids = {r.job_id for r in records}
    masters = (
        {m.id: m for m in db.scalars(select(Resume).where(Resume.id.in_(master_ids))).all()}
        if master_ids
        else {}
    )
    jobs = (
        {j.id: j for j in db.scalars(select(Job).where(Job.id.in_(job_ids))).all()}
        if job_ids
        else {}
    )
    return [_to_summary(r, masters.get(r.master_resume_id), jobs.get(r.job_id)) for r in records]


def get_tailored_resume(db: Session, user_id: int, tailored_id: UUID) -> TailoredResumeResponse:
    record = _get_owned_record(db, user_id, tailored_id)
    return _to_response(record, db.get(Resume, record.master_resume_id), db.get(Job, record.job_id))


def update_tailored_resume(
    db: Session,
    user_id: int,
    tailored_id: UUID,
    payload: UpdateTailoredResumeRequest,
) -> TailoredResumeResponse:
    record = _get_owned_record(db, user_id, tailored_id)
    candidate = _build_candidate_for_resume(db, user_id, record.master_resume_id)

    base_analysis = TailoringAnalysis.model_validate(record.tailoring_analysis or {})
    # Re-run factual integrity check whenever the user saves edits.
    base_analysis = base_analysis.model_copy(update={"factual_integrity_warnings": []})
    clean_content, clean_analysis = enforce_factual_integrity(
        candidate, payload.tailored_content, base_analysis
    )

    now = datetime.now(timezone.utc)
    if payload.save_as_new_version:
        version_number = _next_version_number(db, user_id, record.master_resume_id, record.job_id)
        new_record = TailoredResume(
            user_id=user_id,
            master_resume_id=record.master_resume_id,
            job_id=record.job_id,
            job_match_id=record.job_match_id,
            version_number=version_number,
            tailoring_model=record.tailoring_model,
            tailoring_status=payload.tailoring_status or "draft",
            tailored_content=clean_content.model_dump(),
            tailoring_analysis=clean_analysis.model_dump(),
            source_content_hash=record.source_content_hash,
            job_content_hash=record.job_content_hash,
            created_at=now,
            updated_at=now,
        )
        db.add(new_record)
        db.commit()
        db.refresh(new_record)
        return _to_response(
            new_record, db.get(Resume, new_record.master_resume_id), db.get(Job, new_record.job_id)
        )

    record.tailored_content = clean_content.model_dump()
    record.tailoring_analysis = clean_analysis.model_dump()
    if payload.tailoring_status is not None:
        record.tailoring_status = payload.tailoring_status
    record.updated_at = now
    db.commit()
    db.refresh(record)
    return _to_response(record, db.get(Resume, record.master_resume_id), db.get(Job, record.job_id))


async def regenerate_tailored_resume(
    db: Session,
    user_id: int,
    tailored_id: UUID,
    provider: GeminiTailoringProvider,
) -> TailoredResumeResponse:
    """Create a brand-new tailored version while preserving all previous versions."""
    existing = _get_owned_record(db, user_id, tailored_id)
    return await generate_tailored_resume(
        db,
        user_id,
        existing.job_id,
        provider,
        master_resume_id=existing.master_resume_id,
    )


def compare_tailored_to_master(
    db: Session,
    user_id: int,
    tailored_id: UUID,
) -> TailoredCompareResponse:
    """Produce a structured side-by-side comparison against the confirmed master resume."""
    record = _get_owned_record(db, user_id, tailored_id)
    ext = db.scalar(
        select(ResumeExtraction)
        .where(
            ResumeExtraction.resume_id == record.master_resume_id,
            ResumeExtraction.user_id == user_id,
            ResumeExtraction.extraction_status == "confirmed",
        )
        .order_by(ResumeExtraction.updated_at.desc())
        .limit(1)
    )
    if ext is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Confirmed master resume extraction is no longer available.",
        )

    master_profile = ExtractedResumeProfile.model_validate(ext.extracted_profile or {})
    tailored = TailoredResumeContent.model_validate(record.tailored_content or {})
    analysis = TailoringAnalysis.model_validate(record.tailoring_analysis or {})

    master_skills = sorted(
        {
            s
            for grp in (
                master_profile.technical_skills.programming_languages,
                master_profile.technical_skills.frameworks,
                master_profile.technical_skills.databases,
                master_profile.technical_skills.cloud_technologies,
                master_profile.technical_skills.devops_tools,
                master_profile.technical_skills.ai_ml_technologies,
                master_profile.technical_skills.other_technical_skills,
            )
            for s in grp
        }
    )
    tailored_skills = [s for sec in tailored.skills for s in sec.skills]

    master_exp = [
        f"{e.role or ''} — {e.company or ''} ({e.duration or ''})".strip()
        for e in master_profile.experience
    ]
    tailored_exp = [
        f"{e.role} — {e.company} ({e.duration or ''})".strip()
        for e in tailored.experience
    ]

    master_proj = [p.project_name or "" for p in master_profile.projects if p.project_name]
    tailored_proj = [p.project_name for p in tailored.projects]

    sections = [
        SectionComparison(
            section="Professional Summary",
            changed=bool(tailored.professional_summary),
            master_items=["(Generated from confirmed profile & resume facts)"],
            tailored_items=[tailored.professional_summary] if tailored.professional_summary else [],
        ),
        SectionComparison(
            section="Skills",
            changed=[s.casefold() for s in master_skills] != [s.casefold() for s in tailored_skills],
            master_items=master_skills,
            tailored_items=tailored_skills,
        ),
        SectionComparison(
            section="Experience",
            changed=master_exp != tailored_exp,
            master_items=master_exp,
            tailored_items=tailored_exp,
        ),
        SectionComparison(
            section="Projects",
            changed=master_proj != tailored_proj,
            master_items=master_proj,
            tailored_items=tailored_proj,
        ),
    ]

    return TailoredCompareResponse(
        tailored_resume_id=record.id,
        version_number=record.version_number,
        master_resume_id=record.master_resume_id,
        job_id=record.job_id,
        sections=sections,
        factual_integrity_warnings=analysis.factual_integrity_warnings,
    )
