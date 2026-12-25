"""Job discovery orchestration, provider registry, overlap locks, and run tracking."""

from datetime import datetime, timedelta, timezone
import logging
import threading
import time
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.job import DiscoveryRun
from app.models.preferences import JobPreferences
from app.models.profile import UserProfile
from app.services.job_discovery.base_provider import (
    BaseJobProvider,
    JobSearchParams,
    ProviderError,
    ProviderNotConfiguredError,
    ProviderStatus,
)
from app.services.job_discovery.deduplication_service import upsert_discovered_jobs
from app.services.job_discovery.providers.adzuna_provider import AdzunaProvider
from app.services.job_discovery.providers.ashby_provider import AshbyProvider
from app.services.job_discovery.providers.greenhouse_provider import GreenhouseProvider
from app.services.job_discovery.providers.jooble_provider import JoobleProvider
from app.services.job_discovery.providers.lever_provider import LeverProvider
from app.services.job_discovery.providers.smartrecruiters_provider import SmartRecruitersProvider

logger = logging.getLogger(__name__)

_IN_PROCESS_DISCOVERY_LOCK = threading.Lock()
_STALE_RUN_TIMEOUT_MINUTES = 10


def build_provider_registry(settings: Settings) -> list[BaseJobProvider]:
    """Instantiate all supported job-source providers from environment settings."""
    timeout = settings.job_request_timeout
    retries = settings.job_max_retries
    return [
        AdzunaProvider(
            app_id=settings.adzuna_app_id,
            app_key=settings.adzuna_app_key,
            default_country=settings.adzuna_default_country,
            timeout_seconds=timeout,
            max_retries=retries,
        ),
        JoobleProvider(
            api_key=settings.jooble_api_key,
            base_url=settings.jooble_api_base_url,
            timeout_seconds=timeout,
            max_retries=retries,
        ),
        GreenhouseProvider(
            board_tokens=settings.greenhouse_boards,
            timeout_seconds=timeout,
            max_retries=retries,
        ),
        LeverProvider(
            site_tokens=settings.lever_sites,
            timeout_seconds=timeout,
            max_retries=retries,
        ),
        AshbyProvider(
            board_names=settings.ashby_boards,
            timeout_seconds=timeout,
            max_retries=retries,
        ),
        SmartRecruitersProvider(
            company_ids=settings.smartrecruiters_companies,
            timeout_seconds=timeout,
            max_retries=retries,
        ),
    ]


def get_providers_status(providers: list[BaseJobProvider]) -> list[ProviderStatus]:
    """Return honest configuration statuses for all registered providers."""
    return [provider.get_status() for provider in providers]


def build_search_params_from_user(
    db: Session,
    user_id: int,
    settings: Settings,
    *,
    keyword_override: str | None = None,
    location_override: str | None = None,
    employment_type_override: str | None = None,
    workplace_type_override: str | None = None,
    max_results_override: int | None = None,
) -> JobSearchParams:
    """Build search parameters from user's JobPreferences/Profile without mutating them."""
    prefs = db.scalar(select(JobPreferences).where(JobPreferences.user_id == user_id).limit(1))
    profile = db.scalar(select(UserProfile).where(UserProfile.user_id == user_id).limit(1))

    if keyword_override and keyword_override.strip():
        keywords = [keyword_override.strip()]
    elif prefs and prefs.desired_roles:
        keywords = [str(role).strip() for role in prefs.desired_roles[:5] if str(role).strip()]
    else:
        keywords = ["software engineer"]

    if location_override and location_override.strip():
        locations = [location_override.strip()]
    elif prefs and prefs.preferred_locations:
        locations = [str(loc).strip() for loc in prefs.preferred_locations[:3] if str(loc).strip()]
    else:
        locations = []

    if employment_type_override and employment_type_override.strip():
        employment_types = [employment_type_override.strip()]
    elif prefs and prefs.preferred_job_types:
        employment_types = [str(t).strip() for t in prefs.preferred_job_types if str(t).strip()]
    else:
        employment_types = []

    if workplace_type_override and workplace_type_override.strip():
        workplace_types = [workplace_type_override.strip()]
    elif prefs and prefs.preferred_work_modes:
        workplace_types = [str(m).strip() for m in prefs.preferred_work_modes if str(m).strip()]
    else:
        workplace_types = []

    country = settings.adzuna_default_country
    if profile and profile.country:
        c_lower = profile.country.strip().lower()
        if c_lower in {"india", "in"}:
            country = "in"
        elif c_lower in {"united kingdom", "uk", "gb"}:
            country = "gb"
        elif c_lower in {"united states", "usa", "us"}:
            country = "us"
        elif c_lower in {"canada", "ca"}:
            country = "ca"
        elif c_lower in {"australia", "au"}:
            country = "au"

    max_results = min(
        max_results_override or settings.job_max_results_per_provider,
        settings.job_max_results_per_provider,
    )

    return JobSearchParams(
        keywords=keywords,
        locations=locations,
        employment_types=employment_types,
        workplace_types=workplace_types,
        experience_level=profile.experience_level if profile else None,
        salary_min=prefs.minimum_salary if prefs else None,
        salary_max=prefs.maximum_salary if prefs else None,
        country=country,
        max_results=max(1, max_results),
    )


def _has_active_db_run(db: Session, user_id: int) -> bool:
    """Return True if another non-stale discovery run is currently active in DB.

    This is PgBouncer transaction-pooler safe (unlike session-level pg_advisory_lock,
    which can stay pinned to a pooled Neon backend connection after commit).
    """
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=_STALE_RUN_TIMEOUT_MINUTES)
    existing = db.scalar(
        select(DiscoveryRun.id)
        .where(
            DiscoveryRun.user_id == user_id,
            DiscoveryRun.status == "running",
            DiscoveryRun.started_at >= cutoff,
        )
        .limit(1)
    )
    return existing is not None


def run_discovery(
    db: Session,
    user_id: int,
    providers: list[BaseJobProvider],
    search_params: JobSearchParams,
    *,
    trigger_type: str = "manual",
    source_filter: str | None = None,
) -> DiscoveryRun:
    """Execute a discovery run across configured providers with overlap protection."""
    if not _IN_PROCESS_DISCOVERY_LOCK.acquire(blocking=False):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A job discovery run is already in progress. Please wait for it to finish.",
        )

    try:
        if _has_active_db_run(db, user_id):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Another worker process is currently running job discovery.",
            )

        selected_providers = (
            [p for p in providers if p.source_name == source_filter.lower()]
            if source_filter
            else providers
        )
        if source_filter and not selected_providers:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unknown job source '{source_filter}'.",
            )

        run = DiscoveryRun(
            user_id=user_id,
            trigger_type=trigger_type,
            status="running",
            started_at=datetime.now(timezone.utc),
            total_discovered=0,
            new_jobs_count=0,
            updated_jobs_count=0,
            provider_results=[],
            search_params={
                "keywords": search_params.keywords,
                "locations": search_params.locations,
                "employment_types": search_params.employment_types,
                "workplace_types": search_params.workplace_types,
                "country": search_params.country,
                "max_results": search_params.max_results,
                "source_filter": source_filter,
            },
        )
        db.add(run)
        db.commit()
        db.refresh(run)

        provider_results: list[dict[str, Any]] = []
        total_discovered = 0
        total_new = 0
        total_updated = 0
        configured_count = 0
        succeeded_count = 0
        failed_count = 0

        for provider in selected_providers:
            started_at = time.perf_counter()
            if not provider.is_configured():
                provider_results.append(
                    {
                        "source": provider.source_name,
                        "display_name": provider.display_name,
                        "status": "not_configured",
                        "jobs_fetched": 0,
                        "new_jobs": 0,
                        "updated_jobs": 0,
                        "duration_ms": 0.0,
                        "error": provider.get_status().details,
                    }
                )
                continue

            configured_count += 1
            try:
                jobs = provider.search_jobs(search_params)
                new_cnt, upd_cnt = upsert_discovered_jobs(db, user_id, jobs)
                elapsed_ms = round((time.perf_counter() - started_at) * 1000, 2)
                total_discovered += len(jobs)
                total_new += new_cnt
                total_updated += upd_cnt
                succeeded_count += 1
                provider_results.append(
                    {
                        "source": provider.source_name,
                        "display_name": provider.display_name,
                        "status": "success",
                        "jobs_fetched": len(jobs),
                        "new_jobs": new_cnt,
                        "updated_jobs": upd_cnt,
                        "duration_ms": elapsed_ms,
                        "error": None,
                    }
                )
            except (ProviderNotConfiguredError, ProviderError) as exc:
                db.rollback()
                elapsed_ms = round((time.perf_counter() - started_at) * 1000, 2)
                failed_count += 1
                logger.warning(
                    "Job provider run failed.",
                    extra={
                        "event": "jobs.provider_failed",
                        "source": provider.source_name,
                        "duration_ms": elapsed_ms,
                        "error_type": type(exc).__name__,
                    },
                )
                provider_results.append(
                    {
                        "source": provider.source_name,
                        "display_name": provider.display_name,
                        "status": "failed",
                        "jobs_fetched": 0,
                        "new_jobs": 0,
                        "updated_jobs": 0,
                        "duration_ms": elapsed_ms,
                        "error": str(exc),
                    }
                )
            except Exception as exc:
                db.rollback()
                elapsed_ms = round((time.perf_counter() - started_at) * 1000, 2)
                failed_count += 1
                logger.warning(
                    "Unexpected error during job provider run.",
                    extra={
                        "event": "jobs.provider_error",
                        "source": provider.source_name,
                        "error_type": type(exc).__name__,
                    },
                )
                provider_results.append(
                    {
                        "source": provider.source_name,
                        "display_name": provider.display_name,
                        "status": "failed",
                        "jobs_fetched": 0,
                        "new_jobs": 0,
                        "updated_jobs": 0,
                        "duration_ms": elapsed_ms,
                        "error": f"Unexpected provider error ({type(exc).__name__}).",
                    }
                )

        if configured_count == 0:
            run.status = "no_providers_configured"
            run.error_message = (
                "No job discovery providers are configured. Add provider credentials or public ATS board IDs to backend/.env."
            )
        elif failed_count == 0:
            run.status = "completed"
        elif succeeded_count > 0:
            run.status = "partial_success"
        else:
            run.status = "failed"
            run.error_message = "All configured job providers failed during this run."

        run.total_discovered = total_discovered
        run.new_jobs_count = total_new
        run.updated_jobs_count = total_updated
        run.provider_results = provider_results
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(run)

        logger.info(
            "Job discovery run finished.",
            extra={
                "event": "jobs.discovery_completed",
                "trigger_type": trigger_type,
                "status": run.status,
                "total_discovered": total_discovered,
                "new_jobs": total_new,
                "updated_jobs": total_updated,
            },
        )
        return run
    finally:
        _IN_PROCESS_DISCOVERY_LOCK.release()
