"""Protected routes for Milestone 5 AI Job Matching & Ranking Engine."""

from math import ceil
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.core.config import Settings, get_settings
from app.database.session import get_db
from app.models.job import Job
from app.models.job_match import JobMatch
from app.models.user import User
from app.schemas.match import (
    JobMatchResponse,
    MatchJobInfo,
    MatchRunRequest,
    MatchRunResponse,
    MatchStatusResponse,
    MissingSkillsPayload,
    PaginatedMatchesResponse,
    ScoreBreakdownItem,
)
from app.services.job_matching.matching_service import (
    get_matching_status_summary,
    reevaluate_single_match,
    run_matching_batch,
)
from app.services.job_matching.ranking_service import sort_matches
from app.services.job_matching.requirement_extraction import JobRequirementExtractor

router = APIRouter(prefix="/matches", tags=["Job Matching"])


def get_requirement_extractor(
    settings: Settings = Depends(get_settings),
) -> JobRequirementExtractor:
    return JobRequirementExtractor(settings)


def _summarize_description(desc: str | None, max_len: int = 380) -> str | None:
    if not desc:
        return None
    cleaned = " ".join(desc.split())
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[:max_len].rstrip() + "..."


def _to_match_response(match: JobMatch, job: Job) -> JobMatchResponse:
    breakdown = {
        key: ScoreBreakdownItem(**val)
        for key, val in (match.score_breakdown or {}).items()
        if isinstance(val, dict)
    }
    missing = MissingSkillsPayload.model_validate(match.missing_skills or {})
    return JobMatchResponse(
        id=match.id,
        job_id=match.job_id,
        resume_id=match.resume_id,
        algorithm_version=match.algorithm_version,
        overall_score=match.overall_score,
        score_breakdown=breakdown,
        eligibility_status=match.eligibility_status,  # type: ignore[arg-type]
        eligibility_reasons=list(match.eligibility_reasons or []),
        matched_skills=list(match.matched_skills or []),
        missing_skills=missing,
        explanation=match.explanation,
        is_latest=match.is_latest,
        evaluated_at=match.evaluated_at,
        job=MatchJobInfo(
            id=job.id,
            source=job.source,
            title=job.title,
            company_name=job.company_name,
            location=job.location,
            employment_type=job.employment_type,
            workplace_type=job.workplace_type,
            application_url=job.application_url,
            posted_at=job.posted_at,
            description_summary=_summarize_description(job.description),
        ),
    )


@router.get(
    "/status",
    response_model=MatchStatusResponse,
    summary="Check matching readiness, confirmed master resume, and algorithm weights",
)
def read_matching_status(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> MatchStatusResponse:
    summary = get_matching_status_summary(db, current_user.id, settings)
    return MatchStatusResponse(**summary)


@router.post(
    "/run",
    response_model=MatchRunResponse,
    summary="Run explainable AI matching across active stored jobs",
)
async def trigger_matching_run(
    payload: MatchRunRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    extractor: JobRequirementExtractor = Depends(get_requirement_extractor),
) -> MatchRunResponse:
    req = payload or MatchRunRequest()
    summary = await run_matching_batch(
        db,
        current_user.id,
        extractor,
        settings,
        job_ids=req.job_ids,
        max_jobs=req.max_jobs,
        force_refresh=req.force_refresh,
    )
    job_ids = [m.job_id for m in summary.matches]
    job_map = (
        {
            j.id: j
            for j in db.scalars(select(Job).where(Job.id.in_(job_ids), Job.user_id == current_user.id)).all()
        }
        if job_ids
        else {}
    )
    ordered = sort_matches(summary.matches, "ranked")
    return MatchRunResponse(
        evaluated=summary.evaluated,
        cached_hits=summary.cached_hits,
        requirements_extracted=summary.requirements_extracted,
        failed=summary.failed,
        errors=summary.errors,
        items=[_to_match_response(m, job_map[m.job_id]) for m in ordered if m.job_id in job_map],
    )


def _query_filtered_matches(
    db: Session,
    user_id: int,
    *,
    min_score: float | None = None,
    eligibility_status: str | None = None,
    employment_type: str | None = None,
    location: str | None = None,
    workplace_type: str | None = None,
    company: str | None = None,
    source: str | None = None,
    sort_by: str = "ranked",
) -> list[tuple[JobMatch, Job]]:
    stmt = (
        select(JobMatch, Job)
        .join(Job, JobMatch.job_id == Job.id)
        .where(JobMatch.user_id == user_id, JobMatch.is_latest.is_(True), Job.user_id == user_id)
    )
    if min_score is not None:
        stmt = stmt.where(JobMatch.overall_score >= min_score)
    if eligibility_status:
        stmt = stmt.where(JobMatch.eligibility_status == eligibility_status)
    if employment_type:
        norm_emp = employment_type.strip().lower().replace("-", "_").replace(" ", "_")
        stmt = stmt.where(Job.employment_type == norm_emp)
    if location:
        stmt = stmt.where(Job.location.ilike(f"%{location.strip()}%"))
    if workplace_type:
        stmt = stmt.where(Job.workplace_type == workplace_type.lower())
    if company:
        stmt = stmt.where(Job.company_name.ilike(f"%{company.strip()}%"))
    if source:
        stmt = stmt.where(Job.source == source.strip().lower())

    pairs = list(db.execute(stmt).all())
    job_by_match_id = {m.id: j for m, j in pairs}
    sorted_m = sort_matches([m for m, _j in pairs], sort_by=sort_by)
    return [(m, job_by_match_id[m.id]) for m in sorted_m]


@router.get(
    "/top",
    response_model=list[JobMatchResponse],
    summary="Return top-ranked eligible matches",
)
def read_top_matches(
    limit: int = Query(default=10, ge=1, le=50),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[JobMatchResponse]:
    pairs = _query_filtered_matches(db, current_user.id, sort_by="ranked")
    eligible_pairs = [
        (m, j)
        for m, j in pairs
        if m.eligibility_status in {"meets_requirements", "potentially_eligible"}
    ]
    return [_to_match_response(m, j) for m, j in eligible_pairs[:limit]]


@router.get(
    "",
    response_model=PaginatedMatchesResponse,
    summary="List ranked and filtered job matches",
)
def list_matches(
    min_score: float | None = Query(default=None, ge=0, le=100),
    eligibility_status: str | None = Query(
        default=None,
        pattern="^(meets_requirements|potentially_eligible|does_not_meet_mandatory|insufficient_information)$",
    ),
    employment_type: str | None = Query(default=None, max_length=60),
    location: str | None = Query(default=None, max_length=150),
    workplace_type: str | None = Query(default=None, pattern="^(remote|hybrid|onsite|unknown)$"),
    company: str | None = Query(default=None, max_length=150),
    source: str | None = Query(default=None, max_length=50),
    sort_by: str = Query(default="ranked", pattern="^(ranked|score_desc|score_asc|recent)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PaginatedMatchesResponse:
    pairs = _query_filtered_matches(
        db,
        current_user.id,
        min_score=min_score,
        eligibility_status=eligibility_status,
        employment_type=employment_type,
        location=location,
        workplace_type=workplace_type,
        company=company,
        source=source,
        sort_by=sort_by,
    )
    total = len(pairs)
    total_pages = ceil(total / page_size) if total > 0 else 1
    start = (page - 1) * page_size
    page_pairs = pairs[start : start + page_size]

    return PaginatedMatchesResponse(
        items=[_to_match_response(m, j) for m, j in page_pairs],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get(
    "/{match_id}",
    response_model=JobMatchResponse,
    summary="Get full match explanation and score breakdown",
)
def read_match_detail(
    match_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JobMatchResponse:
    row = db.execute(
        select(JobMatch, Job)
        .join(Job, JobMatch.job_id == Job.id)
        .where(JobMatch.id == match_id, JobMatch.user_id == current_user.id, Job.user_id == current_user.id)
        .limit(1)
    ).first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")
    match, job = row
    return _to_match_response(match, job)


@router.post(
    "/{match_id}/reevaluate",
    response_model=JobMatchResponse,
    summary="Force fresh re-evaluation for a single match",
)
async def reevaluate_match_endpoint(
    match_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    extractor: JobRequirementExtractor = Depends(get_requirement_extractor),
) -> JobMatchResponse:
    updated = await reevaluate_single_match(db, current_user.id, match_id, extractor, settings)
    job = db.scalar(select(Job).where(Job.id == updated.job_id, Job.user_id == current_user.id).limit(1))
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Associated job not found.")
    return _to_match_response(updated, job)
