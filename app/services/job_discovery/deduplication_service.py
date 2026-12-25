"""Safe job deduplication and upsert service preserving existing records."""

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.job import Job
from app.services.job_discovery.base_provider import NormalizedJobData
from app.services.job_discovery.normalization_service import (
    build_dedup_key,
    canonicalize_url,
    sanitize_description,
    validate_external_url,
)


def _refresh_job_fields(existing: Job, incoming: NormalizedJobData, now: datetime) -> None:
    """Refresh available fields and update last_seen_at without discarding good data."""
    existing.last_seen_at = now
    existing.is_active = True

    if incoming.description:
        existing.description = sanitize_description(incoming.description)
    if incoming.location and not existing.location:
        existing.location = incoming.location[:300]
    if incoming.country and not existing.country:
        existing.country = incoming.country[:100]
    if incoming.employment_type and not existing.employment_type:
        existing.employment_type = incoming.employment_type[:60]
    if incoming.experience_level and not existing.experience_level:
        existing.experience_level = incoming.experience_level[:60]
    if incoming.salary_min is not None:
        existing.salary_min = incoming.salary_min  # type: ignore[assignment]
    if incoming.salary_max is not None:
        existing.salary_max = incoming.salary_max  # type: ignore[assignment]
    if incoming.salary_currency and not existing.salary_currency:
        existing.salary_currency = incoming.salary_currency[:10]
    if incoming.workplace_type != "unknown" and existing.workplace_type == "unknown":
        existing.workplace_type = incoming.workplace_type
    if incoming.application_url:
        safe_url = validate_external_url(incoming.application_url)
        if safe_url:
            existing.application_url = safe_url
    if incoming.company_url and not existing.company_url:
        safe_company_url = validate_external_url(incoming.company_url)
        if safe_company_url:
            existing.company_url = safe_company_url
    if incoming.posted_at and existing.posted_at is None:
        existing.posted_at = incoming.posted_at
    if incoming.raw_data:
        existing.raw_data = incoming.raw_data


def upsert_discovered_jobs(
    db: Session,
    user_id: int,
    jobs: list[NormalizedJobData],
) -> tuple[int, int]:
    """Insert new jobs or refresh matching existing jobs. Returns (new_count, updated_count)."""
    now = datetime.now(timezone.utc)
    new_count = 0
    updated_count = 0

    for item in jobs:
        title = (item.title or "").strip()[:300]
        company_name = (item.company_name or "Unknown").strip()[:255]
        if not title:
            continue

        dedup_key = build_dedup_key(company_name, title, item.location)
        existing: Job | None = None

        # Tier 1: Exact same source + source_job_id match.
        if item.source_job_id:
            existing = db.scalar(
                select(Job)
                .where(
                    Job.user_id == user_id,
                    Job.source == item.source,
                    Job.source_job_id == str(item.source_job_id)[:255],
                )
                .limit(1)
            )

        # Tier 2: Cross-source exact normalized (company, title, location) fingerprint match.
        if existing is None:
            existing = db.scalar(
                select(Job)
                .where(Job.user_id == user_id, Job.dedup_key == dedup_key)
                .limit(1)
            )

        # Tier 3: Cross-source canonical application URL match (when distinct URL exists).
        if existing is None and item.application_url:
            incoming_canonical = canonicalize_url(item.application_url)
            if incoming_canonical:
                candidates = list(
                    db.scalars(
                        select(Job).where(
                            Job.user_id == user_id,
                            Job.company_name == company_name,
                            Job.application_url.is_not(None),
                        )
                    ).all()
                )
                for candidate in candidates:
                    if canonicalize_url(candidate.application_url) == incoming_canonical:
                        existing = candidate
                        break

        if existing is not None:
            _refresh_job_fields(existing, item, now)
            updated_count += 1
        else:
            db.add(
                Job(
                    user_id=user_id,
                    source=item.source[:50],
                    source_job_id=str(item.source_job_id)[:255] if item.source_job_id else None,
                    title=title,
                    company_name=company_name,
                    description=sanitize_description(item.description),
                    location=item.location[:300] if item.location else None,
                    country=item.country[:100] if item.country else None,
                    employment_type=item.employment_type[:60] if item.employment_type else None,
                    experience_level=item.experience_level[:60] if item.experience_level else None,
                    salary_min=item.salary_min,  # type: ignore[arg-type]
                    salary_max=item.salary_max,  # type: ignore[arg-type]
                    salary_currency=item.salary_currency[:10] if item.salary_currency else None,
                    workplace_type=item.workplace_type
                    if item.workplace_type in {"remote", "hybrid", "onsite", "unknown"}
                    else "unknown",
                    application_url=validate_external_url(item.application_url),
                    company_url=validate_external_url(item.company_url),
                    dedup_key=dedup_key,
                    posted_at=item.posted_at,
                    discovered_at=now,
                    last_seen_at=now,
                    is_active=True,
                    raw_data=item.raw_data or {},
                )
            )
            db.flush()
            new_count += 1

    db.commit()
    return new_count, updated_count
