"""Protected routes for Milestone 4 Job Discovery Engine."""

from datetime import datetime
from math import ceil
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.core.config import Settings, get_settings
from app.database.session import get_db
from app.models.job import DiscoveryRun, Job
from app.models.user import User
from app.schemas.job import (
    DiscoveryRunResponse,
    DiscoveryStatusResponse,
    JobDetailResponse,
    JobSearchRequest,
    JobSummaryResponse,
    PaginatedJobsResponse,
    ProviderStatusResponse,
)
from app.services.job_discovery.base_provider import BaseJobProvider
from app.services.job_discovery.discovery_service import (
    build_provider_registry,
    build_search_params_from_user,
    get_providers_status,
    run_discovery,
)
from app.services.job_discovery.scheduler import compute_next_scheduled_run

router = APIRouter(prefix="/jobs", tags=["Job Discovery"])


def get_job_providers(settings: Settings = Depends(get_settings)) -> list[BaseJobProvider]:
    """Dependency providing the registered job-source adapters."""
    return build_provider_registry(settings)


@router.get(
    "/sources",
    response_model=list[ProviderStatusResponse],
    summary="List job discovery providers and honest configuration status",
)
def read_job_sources(
    _current_user: User = Depends(get_current_user),
    providers: list[BaseJobProvider] = Depends(get_job_providers),
) -> list[ProviderStatusResponse]:
    return [
        ProviderStatusResponse(
            source=s.source,
            display_name=s.display_name,
            configured=s.configured,
            status=s.status,
            requires_credentials=s.requires_credentials,
            details=s.details,
            board_count=s.board_count,
        )
        for s in get_providers_status(providers)
    ]


@router.get(
    "/discovery/status",
    response_model=DiscoveryStatusResponse,
    summary="Get latest discovery run, provider outcomes, and scheduler state",
)
def read_discovery_status(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    providers: list[BaseJobProvider] = Depends(get_job_providers),
) -> DiscoveryStatusResponse:
    schedule_enabled, interval_hours, next_run = compute_next_scheduled_run(
        db, current_user.id, settings
    )
    latest_run = db.scalar(
        select(DiscoveryRun)
        .where(DiscoveryRun.user_id == current_user.id)
        .order_by(DiscoveryRun.started_at.desc())
        .limit(1)
    )
    total_stored = int(
        db.scalar(select(func.count(Job.id)).where(Job.user_id == current_user.id)) or 0
    )
    configured_count = sum(1 for p in providers if p.is_configured())

    return DiscoveryStatusResponse(
        schedule_enabled=schedule_enabled,
        interval_hours=interval_hours,
        next_scheduled_run_at=next_run,
        latest_run=DiscoveryRunResponse.model_validate(latest_run) if latest_run else None,
        configured_provider_count=configured_count,
        total_provider_count=len(providers),
        total_stored_jobs=total_stored,
    )


@router.post(
    "/search",
    response_model=DiscoveryRunResponse,
    status_code=status.HTTP_200_OK,
    summary="Trigger a manual job discovery run across configured providers",
)
def trigger_job_search(
    payload: JobSearchRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    providers: list[BaseJobProvider] = Depends(get_job_providers),
) -> DiscoveryRunResponse:
    req = payload or JobSearchRequest()
    search_params = build_search_params_from_user(
        db,
        current_user.id,
        settings,
        keyword_override=req.keyword,
        location_override=req.location,
        employment_type_override=req.employment_type,
        workplace_type_override=req.workplace_type,
        max_results_override=req.max_results,
    )
    run = run_discovery(
        db,
        current_user.id,
        providers,
        search_params,
        trigger_type="manual",
        source_filter=req.source,
    )
    return DiscoveryRunResponse.model_validate(run)


@router.get(
    "",
    response_model=PaginatedJobsResponse,
    summary="List stored discovered jobs with filtering and pagination",
)
def list_jobs(
    keyword: str | None = Query(default=None, max_length=150),
    company: str | None = Query(default=None, max_length=150),
    location: str | None = Query(default=None, max_length=150),
    employment_type: str | None = Query(default=None, max_length=60),
    workplace_type: str | None = Query(default=None, pattern="^(remote|hybrid|onsite|unknown)$"),
    source: str | None = Query(default=None, max_length=50),
    posted_after: datetime | None = Query(default=None),
    is_active: bool | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PaginatedJobsResponse:
    filters = [Job.user_id == current_user.id]

    if keyword and keyword.strip():
        pattern = f"%{keyword.strip()}%"
        filters.append(
            or_(
                Job.title.ilike(pattern),
                Job.company_name.ilike(pattern),
                Job.description.ilike(pattern),
            )
        )
    if company and company.strip():
        filters.append(Job.company_name.ilike(f"%{company.strip()}%"))
    if location and location.strip():
        filters.append(Job.location.ilike(f"%{location.strip()}%"))
    if employment_type and employment_type.strip():
        norm_emp = employment_type.strip().lower().replace("-", "_").replace(" ", "_")
        filters.append(Job.employment_type == norm_emp)
    if workplace_type:
        filters.append(Job.workplace_type == workplace_type.lower())
    if source and source.strip():
        filters.append(Job.source == source.strip().lower())
    if posted_after is not None:
        filters.append(Job.posted_at >= posted_after)
    if is_active is not None:
        filters.append(Job.is_active.is_(is_active))

    total = int(db.scalar(select(func.count(Job.id)).where(*filters)) or 0)
    total_pages = ceil(total / page_size) if total > 0 else 1
    offset = (page - 1) * page_size

    stmt = (
        select(Job)
        .where(*filters)
        .order_by(Job.posted_at.desc().nullslast(), Job.discovered_at.desc())
        .offset(offset)
        .limit(page_size)
    )
    rows = list(db.scalars(stmt).all())

    return PaginatedJobsResponse(
        items=[JobSummaryResponse.model_validate(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get(
    "/{job_id}",
    response_model=JobDetailResponse,
    summary="Get full details for a discovered job",
)
def read_job_detail(
    job_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JobDetailResponse:
    job = db.scalar(
        select(Job).where(Job.id == job_id, Job.user_id == current_user.id).limit(1)
    )
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found.")
    return JobDetailResponse.model_validate(job)
