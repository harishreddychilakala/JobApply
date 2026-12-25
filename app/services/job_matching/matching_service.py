"""Matching engine orchestrator: verified candidate context, caching, history versioning, and runs."""

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import logging
import re
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.job import Job
from app.models.job_match import JobMatch, JobRequirements
from app.models.preferences import JobPreferences
from app.models.profile import UserProfile, UserSkill
from app.models.resume import Resume, ResumeExtraction
from app.schemas.resume import ExtractedResumeProfile
from app.services.job_matching.eligibility_service import assess_eligibility
from app.services.job_matching.requirement_extraction import (
    ExtractedJobRequirements,
    JobRequirementExtractor,
    RequirementAiNotConfiguredError,
    RequirementExtractionError,
    compute_job_content_hash,
)
from app.services.job_matching.scoring_service import (
    VerifiedCandidateContext,
    compute_match_score,
)
from app.services.job_matching.skill_gap_service import analyze_skill_gaps

logger = logging.getLogger(__name__)

_YEAR_RANGE_RE = re.compile(r"\b(20\d{2}|19\d{2})\s*[-–to]+\s*(20\d{2}|19\d{2}|present|current)\b", re.I)
_MONTHS_RE = re.compile(r"\b(\d+)\s*\+?\s*months?\b", re.I)
_YEARS_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*\+?\s*years?\b", re.I)


class CandidateNotReadyError(Exception):
    """Raised when no confirmed master resume exists for matching."""


@dataclass(frozen=True)
class MatchRunSummary:
    evaluated: int
    cached_hits: int
    requirements_extracted: int
    failed: int
    errors: list[str]
    matches: list[JobMatch]


def _estimate_experience_years(confirmed: ExtractedResumeProfile) -> float:
    total_years = 0.0
    current_year = datetime.now(timezone.utc).year
    for entry in confirmed.experience:
        duration = (entry.duration or "").strip()
        if not duration:
            continue
        yr_match = _YEARS_RE.search(duration)
        if yr_match:
            total_years += float(yr_match.group(1))
            continue
        mo_match = _MONTHS_RE.search(duration)
        if mo_match:
            total_years += float(mo_match.group(1)) / 12.0
            continue
        range_match = _YEAR_RANGE_RE.search(duration)
        if range_match:
            start_y = int(range_match.group(1))
            end_tok = range_match.group(2).lower()
            end_y = current_year if end_tok in {"present", "current"} else int(end_tok)
            if end_y >= start_y:
                total_years += max(0.5, float(end_y - start_y))
            continue
        # Internships typically represent ~0.25 years when no dates provided.
        if (entry.employment_type or "").lower() == "internship":
            total_years += 0.25
        else:
            total_years += 0.5
    return round(total_years, 1)


def _collect_verified_skills(
    confirmed: ExtractedResumeProfile,
    manual_skills: list[UserSkill],
) -> list[str]:
    seen: set[str] = set()
    skills: list[str] = []

    def _add(raw: str | None) -> None:
        if not raw:
            return
        cleaned = raw.strip()
        if not cleaned:
            return
        key = cleaned.casefold()
        if key not in seen:
            seen.add(key)
            skills.append(cleaned)

    for s in manual_skills:
        _add(s.skill_name)
    for group in (
        confirmed.technical_skills.programming_languages,
        confirmed.technical_skills.frameworks,
        confirmed.technical_skills.databases,
        confirmed.technical_skills.cloud_technologies,
        confirmed.technical_skills.devops_tools,
        confirmed.technical_skills.ai_ml_technologies,
        confirmed.technical_skills.other_technical_skills,
    ):
        for item in group:
            _add(item)
    for entry in confirmed.skill_entries:
        _add(entry.skill_name)
    return skills


def get_master_resume_readiness(db: Session, user_id: int) -> tuple[bool, Resume | None, ResumeExtraction | None, str | None]:
    """Check whether the user has a confirmed master resume ready for reliable matching."""
    master = db.scalar(
        select(Resume)
        .where(Resume.user_id == user_id, Resume.is_master_resume.is_(True))
        .limit(1)
    )
    if master is None:
        return (
            False,
            None,
            None,
            "No master resume uploaded yet. Upload a PDF/DOCX resume in Resume Studio, run analysis, and confirm it before running AI job matching.",
        )

    confirmed_ext = db.scalar(
        select(ResumeExtraction)
        .where(
            ResumeExtraction.resume_id == master.id,
            ResumeExtraction.user_id == user_id,
            ResumeExtraction.extraction_status == "confirmed",
        )
        .order_by(ResumeExtraction.updated_at.desc(), ResumeExtraction.id.desc())
        .limit(1)
    )
    if confirmed_ext is None:
        return (
            False,
            master,
            None,
            f"Master resume '{master.original_filename}' has not been confirmed yet. Review and confirm the extracted profile in Resume Studio before matching.",
        )

    return True, master, confirmed_ext, None


def build_verified_candidate_context(db: Session, user_id: int) -> VerifiedCandidateContext:
    """Build candidate context strictly from confirmed master resume + M2 manual profile."""
    ready, master, confirmed_ext, reason = get_master_resume_readiness(db, user_id)
    if not ready or master is None or confirmed_ext is None:
        raise CandidateNotReadyError(reason or "Confirmed master resume is required.")

    confirmed = ExtractedResumeProfile.model_validate(confirmed_ext.extracted_profile or {})
    profile = db.scalar(select(UserProfile).where(UserProfile.user_id == user_id).limit(1))
    prefs = db.scalar(select(JobPreferences).where(JobPreferences.user_id == user_id).limit(1))
    manual_skills = list(db.scalars(select(UserSkill).where(UserSkill.user_id == user_id)).all())

    verified_skills = _collect_verified_skills(confirmed, manual_skills)
    estimated_years = _estimate_experience_years(confirmed)

    experience_roles = [
        " ".join(
            part
            for part in [e.role or "", " ".join(e.responsibilities[:4])]
            if part
        )
        for e in confirmed.experience
    ]
    project_texts = [
        " ".join(
            part
            for part in [
                p.project_name or "",
                p.description or "",
                " ".join(p.technologies_used),
                " ".join(p.contributions[:3]),
            ]
            if part
        )
        for p in confirmed.projects
    ]
    education_texts = [
        " ".join(part for part in [ed.degree or "", ed.specialization or "", ed.institution or ""] if part)
        for ed in confirmed.education
    ]
    if profile and (profile.degree or profile.specialization or profile.university):
        education_texts.append(
            " ".join(
                part
                for part in [profile.degree or "", profile.specialization or "", profile.university or ""]
                if part
            )
        )

    seed = "|".join(
        [
            str(master.id),
            str(confirmed_ext.id),
            confirmed_ext.updated_at.isoformat() if confirmed_ext.updated_at else "",
            profile.updated_at.isoformat() if (profile and profile.updated_at) else "",
            prefs.updated_at.isoformat() if (prefs and prefs.updated_at) else "",
            ",".join(sorted(s.casefold() for s in verified_skills)),
        ]
    )

    return VerifiedCandidateContext(
        resume_id=master.id,
        resume_extraction_id=confirmed_ext.id,
        resume_filename=master.original_filename,
        confirmed_resume=confirmed,
        profile=profile,
        preferences=prefs,
        verified_skills=verified_skills,
        estimated_experience_years=estimated_years,
        experience_roles=experience_roles,
        project_texts=project_texts,
        education_texts=education_texts,
        input_fingerprint_seed=seed,
    )


def compute_match_input_hash(
    candidate: VerifiedCandidateContext,
    job_content_hash: str,
    algorithm_version: str,
) -> str:
    raw = f"{candidate.input_fingerprint_seed}|{job_content_hash}|{algorithm_version}"
    return sha256(raw.encode("utf-8")).hexdigest()


async def get_or_extract_job_requirements(
    db: Session,
    job: Job,
    extractor: JobRequirementExtractor,
    *,
    force_refresh: bool = False,
) -> tuple[JobRequirements, bool]:
    """Return cached JobRequirements if content hash matches, else extract via Gemini."""
    content_hash = compute_job_content_hash(job)
    cached = db.scalar(select(JobRequirements).where(JobRequirements.job_id == job.id).limit(1))

    if (
        cached is not None
        and not force_refresh
        and cached.content_hash == content_hash
        and cached.extraction_status in {"completed", "insufficient_info"}
    ):
        return cached, False

    result = await extractor.extract_requirements_async(job)
    now = datetime.now(timezone.utc)
    if cached is not None:
        cached.content_hash = content_hash
        cached.extraction_model = result.model
        cached.extraction_status = result.status
        cached.extraction_error = None
        cached.requirements_data = result.requirements.model_dump()
        cached.extracted_at = now
        cached.updated_at = now
        record = cached
    else:
        record = JobRequirements(
            job_id=job.id,
            content_hash=content_hash,
            extraction_model=result.model,
            extraction_status=result.status,
            extraction_error=None,
            requirements_data=result.requirements.model_dump(),
            extracted_at=now,
            updated_at=now,
        )
        db.add(record)

    db.commit()
    db.refresh(record)
    return record, True


async def evaluate_single_job(
    db: Session,
    user_id: int,
    candidate: VerifiedCandidateContext,
    job: Job,
    extractor: JobRequirementExtractor,
    settings: Settings,
    *,
    force_refresh: bool = False,
) -> tuple[JobMatch, bool, bool]:
    """Evaluate one job. Returns (JobMatch, used_cache, extracted_new_reqs)."""
    req_record, extracted_new = await get_or_extract_job_requirements(
        db, job, extractor, force_refresh=force_refresh
    )
    algorithm_version = settings.matching_algorithm_version
    input_hash = compute_match_input_hash(candidate, req_record.content_hash, algorithm_version)

    existing_match = db.scalar(
        select(JobMatch)
        .where(
            JobMatch.user_id == user_id,
            JobMatch.job_id == job.id,
            JobMatch.resume_id == candidate.resume_id,
            JobMatch.algorithm_version == algorithm_version,
            JobMatch.input_hash == input_hash,
        )
        .limit(1)
    )
    if existing_match is not None and not force_refresh:
        return existing_match, True, extracted_new

    requirements = ExtractedJobRequirements.model_validate(req_record.requirements_data or {})
    skill_gap = analyze_skill_gaps(
        candidate_skills=candidate.verified_skills,
        required_skills=requirements.required_skills,
        preferred_skills=requirements.preferred_skills,
    )
    score_result = compute_match_score(candidate, job, requirements, skill_gap, settings)
    eligibility = assess_eligibility(candidate, requirements, skill_gap)

    now = datetime.now(timezone.utc)
    if existing_match is not None and force_refresh:
        existing_match.overall_score = score_result.overall_score
        existing_match.score_breakdown = score_result.score_breakdown
        existing_match.eligibility_status = eligibility.status
        existing_match.eligibility_reasons = eligibility.reasons
        existing_match.matched_skills = skill_gap.matched_skills
        existing_match.missing_skills = {
            "required": skill_gap.missing_required_skills,
            "preferred": skill_gap.missing_preferred_skills,
            "transferable": skill_gap.transferable_skills,
            "learning_priorities": skill_gap.learning_priorities,
        }
        existing_match.explanation = score_result.explanation
        existing_match.is_latest = True
        existing_match.evaluated_at = now
        existing_match.updated_at = now
        db.commit()
        db.refresh(existing_match)
        return existing_match, False, extracted_new

    # Mark previous evaluations for this (user, job) as historical instead of deleting them.
    previous_latest = list(
        db.scalars(
            select(JobMatch).where(
                JobMatch.user_id == user_id,
                JobMatch.job_id == job.id,
                JobMatch.is_latest.is_(True),
            )
        ).all()
    )
    for prev in previous_latest:
        prev.is_latest = False
    if previous_latest:
        db.flush()

    match_record = JobMatch(
        user_id=user_id,
        job_id=job.id,
        resume_id=candidate.resume_id,
        resume_extraction_id=candidate.resume_extraction_id,
        algorithm_version=algorithm_version,
        input_hash=input_hash,
        overall_score=score_result.overall_score,
        score_breakdown=score_result.score_breakdown,
        eligibility_status=eligibility.status,
        eligibility_reasons=eligibility.reasons,
        matched_skills=skill_gap.matched_skills,
        missing_skills={
            "required": skill_gap.missing_required_skills,
            "preferred": skill_gap.missing_preferred_skills,
            "transferable": skill_gap.transferable_skills,
            "learning_priorities": skill_gap.learning_priorities,
        },
        explanation=score_result.explanation,
        is_latest=True,
        evaluated_at=now,
        created_at=now,
        updated_at=now,
    )
    db.add(match_record)
    db.commit()
    db.refresh(match_record)
    return match_record, False, extracted_new


async def run_matching_batch(
    db: Session,
    user_id: int,
    extractor: JobRequirementExtractor,
    settings: Settings,
    *,
    job_ids: list[UUID] | None = None,
    max_jobs: int | None = None,
    force_refresh: bool = False,
) -> MatchRunSummary:
    """Run explainable matching across active stored jobs for the authenticated user."""
    try:
        candidate = build_verified_candidate_context(db, user_id)
    except CandidateNotReadyError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    limit = min(max_jobs or settings.match_max_jobs_per_run, settings.match_max_jobs_per_run)
    filters = [Job.user_id == user_id, Job.is_active.is_(True)]
    if job_ids:
        filters.append(Job.id.in_(job_ids))

    jobs = list(
        db.scalars(
            select(Job)
            .where(*filters)
            .order_by(Job.posted_at.desc().nullslast(), Job.discovered_at.desc())
            .limit(limit)
        ).all()
    )

    evaluated = 0
    cached_hits = 0
    req_extracted = 0
    failed = 0
    errors: list[str] = []
    matches: list[JobMatch] = []

    for job in jobs:
        try:
            match, used_cache, extracted_new = await evaluate_single_job(
                db,
                user_id,
                candidate,
                job,
                extractor,
                settings,
                force_refresh=force_refresh,
            )
            matches.append(match)
            if used_cache:
                cached_hits += 1
            else:
                evaluated += 1
            if extracted_new:
                req_extracted += 1
        except RequirementAiNotConfiguredError as exc:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=str(exc),
            ) from exc
        except RequirementExtractionError as exc:
            db.rollback()
            failed += 1
            errors.append(f"{job.title} ({job.company_name}): {exc}")
        except Exception as exc:
            db.rollback()
            failed += 1
            logger.warning(
                "Unexpected error matching job.",
                extra={"event": "matching.job_error", "error_type": type(exc).__name__},
            )
            errors.append(f"{job.title} ({job.company_name}): unexpected error ({type(exc).__name__}).")

    logger.info(
        "AI matching batch finished.",
        extra={
            "event": "matching.batch_completed",
            "evaluated": evaluated,
            "cached_hits": cached_hits,
            "requirements_extracted": req_extracted,
            "failed": failed,
        },
    )
    return MatchRunSummary(
        evaluated=evaluated,
        cached_hits=cached_hits,
        requirements_extracted=req_extracted,
        failed=failed,
        errors=errors[:10],
        matches=matches,
    )


async def reevaluate_single_match(
    db: Session,
    user_id: int,
    match_id: UUID,
    extractor: JobRequirementExtractor,
    settings: Settings,
) -> JobMatch:
    existing = db.scalar(
        select(JobMatch).where(JobMatch.id == match_id, JobMatch.user_id == user_id).limit(1)
    )
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")

    job = db.scalar(select(Job).where(Job.id == existing.job_id, Job.user_id == user_id).limit(1))
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Associated job not found.")

    try:
        candidate = build_verified_candidate_context(db, user_id)
    except CandidateNotReadyError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    try:
        match, _used_cache, _extracted_new = await evaluate_single_job(
            db,
            user_id,
            candidate,
            job,
            extractor,
            settings,
            force_refresh=True,
        )
        return match
    except RequirementAiNotConfiguredError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except RequirementExtractionError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


def get_matching_status_summary(db: Session, user_id: int, settings: Settings) -> dict:
    ready, master, _ext, reason = get_master_resume_readiness(db, user_id)
    total_active_jobs = int(
        db.scalar(
            select(func.count(Job.id)).where(Job.user_id == user_id, Job.is_active.is_(True))
        )
        or 0
    )
    total_matches = int(
        db.scalar(
            select(func.count(JobMatch.id)).where(
                JobMatch.user_id == user_id, JobMatch.is_latest.is_(True)
            )
        )
        or 0
    )
    eligible_count = int(
        db.scalar(
            select(func.count(JobMatch.id)).where(
                JobMatch.user_id == user_id,
                JobMatch.is_latest.is_(True),
                JobMatch.eligibility_status.in_(["meets_requirements", "potentially_eligible"]),
            )
        )
        or 0
    )
    latest_eval_at = db.scalar(
        select(func.max(JobMatch.evaluated_at)).where(
            JobMatch.user_id == user_id, JobMatch.is_latest.is_(True)
        )
    )

    return {
        "ready": ready,
        "setup_required_reason": reason,
        "master_resume_id": master.id if master else None,
        "master_resume_filename": master.original_filename if master else None,
        "algorithm_version": settings.matching_algorithm_version,
        "weights": {
            "technical_skills": settings.match_weight_skills,
            "experience": settings.match_weight_experience,
            "projects": settings.match_weight_projects,
            "education": settings.match_weight_education,
            "role_alignment": settings.match_weight_role_alignment,
            "preferences": settings.match_weight_preferences,
        },
        "total_active_jobs": total_active_jobs,
        "total_evaluated_matches": total_matches,
        "eligible_matches": eligible_count,
        "latest_evaluated_at": latest_eval_at,
        "gemini_configured": settings.is_gemini_configured,
        "max_jobs_per_run": settings.match_max_jobs_per_run,
    }
