"""11-stage multi-model AI job discovery, classification, and ranking orchestrator."""

from datetime import datetime, timezone
from hashlib import sha256
import logging
import time
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.logging import redact_sensitive_text
from app.models.ai_search import AIProviderUsage, AISearchEvent, AISearchSession
from app.models.job import Job
from app.models.job_match import JobMatch
from app.models.preferences import JobPreferences
from app.models.profile import UserSkill
from app.models.resume import Resume, ResumeExtraction
from app.services.ai_providers.base_provider import (
    AIProviderError,
    AIUsageMetrics,
    BaseJobResearchProvider,
    JobResearchQuery,
    ResearchedJob,
)
from app.services.ai_providers.gemini_provider import GeminiResumeClassifier
from app.services.ai_providers.provider_registry import select_research_provider
from app.services.job_discovery.base_provider import NormalizedJobData
from app.services.job_discovery.deduplication_service import upsert_discovered_jobs
from app.services.job_discovery.normalization_service import (
    infer_experience_level,
    normalize_employment_type,
    normalize_workplace_type,
    sanitize_description,
    validate_external_url,
)
from app.services.job_matching.matching_service import (
    CandidateNotReadyError,
    build_verified_candidate_context,
    evaluate_single_job,
)
from app.services.job_matching.requirement_extraction import JobRequirementExtractor

logger = logging.getLogger(__name__)

SEARCH_STAGES: list[tuple[str, str]] = [
    ("understanding_preferences", "Understanding career preferences"),
    ("connecting_research_provider", "Connecting to web research AI"),
    ("searching_web", "Searching the web"),
    ("discovering_opportunities", "Discovering job opportunities"),
    ("validating_sources", "Validating job sources"),
    ("removing_duplicates", "Removing duplicates"),
    ("sending_to_gemini", "Sending relevant job information to Gemini"),
    ("classifying_resume_skills", "Classifying resume skills"),
    ("evaluating_eligibility", "Evaluating job eligibility"),
    ("ranking_opportunities", "Ranking relevant opportunities"),
    ("preparing_recommendations", "Preparing final recommendations"),
]


def build_initial_stages() -> list[dict[str, Any]]:
    return [
        {
            "key": key,
            "label": label,
            "status": "pending",
            "started_at": None,
            "completed_at": None,
            "message": "",
        }
        for key, label in SEARCH_STAGES
    ]


def _update_stage(
    db: Session,
    session: AISearchSession,
    stage_key: str,
    status: str,
    message: str,
    *,
    event_type: str = "stage_update",
    payload: dict[str, Any] | None = None,
) -> AISearchEvent:
    now_iso = datetime.now(timezone.utc).isoformat()
    updated_stages = []
    for st in list(session.stages or build_initial_stages()):
        item = dict(st)
        if item.get("key") == stage_key:
            item["status"] = status
            if status == "active" and not item.get("started_at"):
                item["started_at"] = now_iso
            if status in {"completed", "failed", "skipped"}:
                if not item.get("started_at"):
                    item["started_at"] = now_iso
                item["completed_at"] = now_iso
            item["message"] = redact_sensitive_text(message)[:400]
        updated_stages.append(item)
    session.stages = updated_stages
    session.current_stage = stage_key
    session.updated_at = datetime.now(timezone.utc)

    seq = int(
        db.scalar(
            select(func.coalesce(func.max(AISearchEvent.sequence), 0)).where(
                AISearchEvent.session_id == session.id
            )
        )
        or 0
    ) + 1
    evt = AISearchEvent(
        session_id=session.id,
        sequence=seq,
        stage=stage_key,
        event_type=event_type,
        status=status,
        message=redact_sensitive_text(message)[:600],
        payload=payload or {},
    )
    db.add(evt)
    db.commit()
    return evt


def _record_usage(
    db: Session,
    user_id: int,
    session_id: UUID | None,
    usage: AIUsageMetrics,
) -> None:
    try:
        db.add(
            AIProviderUsage(
                user_id=user_id,
                session_id=session_id,
                provider=usage.provider,
                model=usage.model,
                operation=usage.operation,
                success=usage.success,
                latency_ms=usage.latency_ms,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                error_type=usage.error_type,
            )
        )
        db.commit()
    except Exception:
        db.rollback()


def _is_cancelled(db: Session, session_id: UUID) -> bool:
    status_val = db.scalar(
        select(AISearchSession.status).where(AISearchSession.id == session_id).limit(1)
    )
    return status_val == "cancelled"


def _normalize_researched_job(job: ResearchedJob, provider_name: str) -> NormalizedJobData | None:
    safe_url = validate_external_url(job.application_url)
    if not safe_url:
        return None
    title = (job.title or "").strip()[:300]
    company = (job.company_name or "").strip()[:255]
    if not title or not company:
        return None
    src_hash = sha256(f"{provider_name}:{safe_url}".encode("utf-8")).hexdigest()[:32]
    return NormalizedJobData(
        source=provider_name,
        source_job_id=src_hash,
        title=title,
        company_name=company,
        description=sanitize_description(job.description),
        location=job.location.strip()[:300] if job.location else None,
        country=job.country.strip()[:100] if job.country else None,
        employment_type=normalize_employment_type(job.employment_type, title=title),
        experience_level=(
            job.experience_level.strip()[:60]
            if job.experience_level
            else infer_experience_level(title)
        ),
        workplace_type=normalize_workplace_type(
            job.workplace_type,
            location=job.location,
            title=title,
        ),
        application_url=safe_url,
        company_url=validate_external_url(job.source_url),
        raw_data={
            "ai_research_provider": provider_name,
            "source_url": validate_external_url(job.source_url),
            "skills": list(job.skills or [])[:20],
            "eligibility_note": job.eligibility,
            "deadline": job.deadline,
            "quality_note": job.quality_note,
            "potentially_expired": bool(job.potentially_expired),
            "verified_by_employer_api": False,
        },
    )


async def execute_ai_search_session(
    db: Session,
    session_id: UUID,
    user_id: int,
    settings: Settings,
    *,
    research_provider_override: BaseJobResearchProvider | None = None,
    gemini_classifier_override: GeminiResumeClassifier | None = None,
) -> AISearchSession:
    """Run the full 11-stage multi-model search pipeline with real persisted SSE events."""
    session = db.scalar(
        select(AISearchSession).where(
            AISearchSession.id == session_id, AISearchSession.user_id == user_id
        )
    )
    if session is None:
        raise ValueError("Search session not found.")

    session.status = "running"
    session.started_at = datetime.now(timezone.utc)
    if not session.stages:
        session.stages = build_initial_stages()
    db.commit()

    criteria = dict(session.search_criteria or {})
    partial_failure = False

    # Stage 1: Understanding career preferences.
    _update_stage(db, session, "understanding_preferences", "active", "Reading career preferences and search criteria.")
    prefs = db.scalar(select(JobPreferences).where(JobPreferences.user_id == user_id).limit(1))
    skills = list(db.scalars(select(UserSkill).where(UserSkill.user_id == user_id)).all())

    roles = list(criteria.get("roles") or (prefs.desired_roles if prefs and prefs.desired_roles else ["Software Engineer Intern"]))
    locations = list(criteria.get("locations") or (prefs.preferred_locations if prefs and prefs.preferred_locations else ["India", "Remote"]))
    work_modes = list(criteria.get("work_modes") or (prefs.preferred_work_modes if prefs and prefs.preferred_work_modes else []))
    emp_types = list(criteria.get("employment_types") or (prefs.preferred_job_types if prefs and prefs.preferred_job_types else []))
    keywords = list(criteria.get("keywords") or [])
    target_companies = list(criteria.get("target_companies") or [])
    max_results = min(int(criteria.get("max_results") or settings.ai_search_max_results), settings.ai_search_max_results)

    query = JobResearchQuery(
        roles=roles,
        skills=[s.skill_name for s in skills[:15]],
        experience_level=criteria.get("experience_level"),
        locations=locations,
        work_modes=work_modes,
        employment_types=emp_types,
        include_internships=bool(criteria.get("include_internships", True)),
        include_fresher=bool(criteria.get("include_fresher", True)),
        target_companies=target_companies,
        keywords=keywords,
        max_results=max_results,
    )
    _update_stage(
        db,
        session,
        "understanding_preferences",
        "completed",
        f"Prepared query for {', '.join(roles[:3])} across {', '.join(locations[:3])}.",
    )

    if _is_cancelled(db, session.id):
        return session

    # Stage 2: Connecting to research provider (xAI Grok preferred, GroqCloud fallback).
    preferred = str(criteria.get("preferred_provider") or "auto")
    _update_stage(db, session, "connecting_research_provider", "active", f"Selecting online web-search provider (preference: {preferred}).")
    provider = research_provider_override or select_research_provider(settings, preferred)
    if provider is None:
        msg = (
            "No online web-search AI provider is configured/enabled. "
            "Add XAI_API_KEY (xAI Grok) or GROQ_API_KEY (GroqCloud) in backend/.env."
        )
        _update_stage(db, session, "connecting_research_provider", "failed", msg)
        session.status = "failed"
        session.error_message = msg
        session.completed_at = datetime.now(timezone.utc)
        db.commit()
        return session

    session.search_provider = provider.provider_name
    db.commit()
    _update_stage(
        db,
        session,
        "connecting_research_provider",
        "completed",
        f"Connected to {provider.display_name}.",
        payload={"provider": provider.provider_name},
    )

    if _is_cancelled(db, session.id):
        return session

    # Stage 3 & 4: Searching the web & discovering opportunities.
    _update_stage(db, session, "searching_web", "active", f"Querying {provider.display_name} with live web search (no private resume text sent).")
    started = time.perf_counter()
    try:
        research_res = await provider.search_jobs_online(query)
        _record_usage(db, user_id, session.id, research_res.usage)
    except AIProviderError as exc:
        err_msg = redact_sensitive_text(str(exc))
        _record_usage(
            db,
            user_id,
            session.id,
            AIUsageMetrics(
                provider=provider.provider_name,
                model="unknown",
                operation="web_job_search",
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
                success=False,
                error_type=type(exc).__name__,
            ),
        )
        _update_stage(db, session, "searching_web", "failed", err_msg)
        session.status = "failed"
        session.error_message = err_msg
        session.completed_at = datetime.now(timezone.utc)
        db.commit()
        return session

    _update_stage(
        db,
        session,
        "searching_web",
        "completed",
        f"Web search completed in {research_res.usage.latency_ms:.0f} ms with {len(research_res.citations)} source link(s).",
        payload={"citations": research_res.citations[:10]},
    )

    companies = sorted({j.company_name for j in research_res.jobs if j.company_name})
    _update_stage(
        db,
        session,
        "discovering_opportunities",
        "completed",
        f"Discovered {len(research_res.jobs)} candidate listing(s) ({research_res.rejected_count} malformed skipped).",
        payload={"discovered": len(research_res.jobs), "companies": companies[:15]},
    )

    if _is_cancelled(db, session.id):
        return session

    # Stage 5: Validating job sources.
    _update_stage(db, session, "validating_sources", "active", "Validating URLs, fields, and flagging potentially expired listings.")
    normalized_jobs: list[NormalizedJobData] = []
    invalid_count = research_res.rejected_count
    expired_flagged = 0
    for raw_job in research_res.jobs:
        if raw_job.potentially_expired:
            expired_flagged += 1
        norm = _normalize_researched_job(raw_job, provider.provider_name)
        if norm is None:
            invalid_count += 1
        else:
            normalized_jobs.append(norm)

    session.discovered_count = len(normalized_jobs)
    _update_stage(
        db,
        session,
        "validating_sources",
        "completed",
        f"Validated {len(normalized_jobs)} listing(s); {invalid_count} rejected; {expired_flagged} flagged potentially expired.",
    )

    # Stage 6: Deduplicating & persisting using existing M4 deduplication_service.
    _update_stage(db, session, "removing_duplicates", "active", "Checking cross-source duplicates against Neon PostgreSQL.")
    new_count, updated_count = upsert_discovered_jobs(db, user_id, normalized_jobs)
    session.new_jobs_count = new_count
    session.duplicate_count = updated_count

    stored_ids: list[str] = []
    stored_jobs: list[Job] = []
    for norm in normalized_jobs:
        row = db.scalar(
            select(Job)
            .where(
                Job.user_id == user_id,
                Job.source == norm.source,
                Job.source_job_id == norm.source_job_id,
            )
            .limit(1)
        )
        if row is not None and str(row.id) not in stored_ids:
            stored_ids.append(str(row.id))
            stored_jobs.append(row)
    session.result_job_ids = stored_ids
    _update_stage(
        db,
        session,
        "removing_duplicates",
        "completed",
        f"Persisted {new_count} new job(s); merged {updated_count} duplicate(s).",
        payload={"new_jobs": new_count, "duplicates": updated_count},
    )

    if _is_cancelled(db, session.id):
        return session

    # Stage 7 & 8: Gemini resume skill classification (cached by content hash).
    gemini = gemini_classifier_override or GeminiResumeClassifier(settings)
    classification_summary = ""
    candidate_ctx = None
    master_resume = db.scalar(
        select(Resume).where(Resume.user_id == user_id, Resume.is_master_resume.is_(True)).limit(1)
    )
    confirmed_ext = (
        db.scalar(
            select(ResumeExtraction)
            .where(
                ResumeExtraction.resume_id == master_resume.id,
                ResumeExtraction.extraction_status == "confirmed",
            )
            .limit(1)
        )
        if master_resume is not None
        else None
    )

    if confirmed_ext is None:
        _update_stage(db, session, "sending_to_gemini", "skipped", "No confirmed master resume found. Upload and confirm one in Resume Studio for AI classification & matching.")
        _update_stage(db, session, "classifying_resume_skills", "skipped", "Skipped until master resume is confirmed.")
    elif not gemini.is_configured():
        partial_failure = True
        _update_stage(db, session, "sending_to_gemini", "failed", "Gemini is not configured or disabled.")
        _update_stage(db, session, "classifying_resume_skills", "skipped", "Skipped because Gemini is unavailable.")
    else:
        _update_stage(db, session, "sending_to_gemini", "active", "Preparing confirmed master resume for Gemini skill classification.")
        try:
            classification, usage, cache_hit = gemini.classify_resume(
                confirmed_ext.extracted_profile,
                db=db,
                user_id=user_id,
                resume_id=master_resume.id,
            )
            _record_usage(db, user_id, session.id, usage)
            classification_summary = classification.summary or "Classified technical skills with evidence citations."
            _update_stage(
                db,
                session,
                "sending_to_gemini",
                "completed",
                "Resume context ready (cache hit)." if cache_hit else "Sent confirmed resume to Gemini.",
                payload={"cache_hit": cache_hit},
            )
            _update_stage(
                db,
                session,
                "classifying_resume_skills",
                "completed",
                f"Classified {len(classification.programming_languages)} language(s), {len(classification.frameworks)} framework(s), {len(classification.cloud_technologies)} cloud skill(s).",
            )
            try:
                candidate_ctx = build_verified_candidate_context(db, user_id)
            except CandidateNotReadyError:
                candidate_ctx = None
        except AIProviderError as exc:
            partial_failure = True
            _update_stage(db, session, "sending_to_gemini", "failed", redact_sensitive_text(str(exc)))
            _update_stage(db, session, "classifying_resume_skills", "failed", "Gemini classification failed; continuing with discovered jobs.")

    # Stage 9 & 10: Eligibility & Ranking via M5 (when confirmed master resume + Gemini ready).
    result_summaries: list[dict[str, Any]] = []
    matched_count = 0
    _update_stage(db, session, "evaluating_eligibility", "active", f"Evaluating eligibility across {len(stored_jobs)} discovered job(s).")

    req_extractor = JobRequirementExtractor(settings) if (candidate_ctx is not None and gemini.is_configured()) else None
    for job in stored_jobs:
        match_obj: JobMatch | None = None
        if candidate_ctx is not None and req_extractor is not None:
            try:
                match_obj, _used_cache, _extracted_new = await evaluate_single_job(
                    db, user_id, candidate_ctx, job, req_extractor, settings
                )
                matched_count += 1
            except Exception as exc:
                logger.warning(
                    "Match evaluation skipped for researched job.",
                    extra={"event": "ai_search.match_skipped", "error_type": type(exc).__name__},
                )

        if match_obj is None:
            match_obj = db.scalar(
                select(JobMatch)
                .where(JobMatch.user_id == user_id, JobMatch.job_id == job.id, JobMatch.is_latest.is_(True))
                .limit(1)
            )

        raw = job.raw_data if isinstance(job.raw_data, dict) else {}
        result_summaries.append(
            {
                "job_id": str(job.id),
                "title": job.title,
                "company_name": job.company_name,
                "location": job.location,
                "employment_type": job.employment_type,
                "workplace_type": job.workplace_type,
                "experience_level": job.experience_level,
                "deadline": raw.get("deadline"),
                "source": job.source,
                "source_url": raw.get("source_url"),
                "application_url": job.application_url,
                "potentially_expired": bool(raw.get("potentially_expired")),
                "quality_note": raw.get("quality_note"),
                "verified_by_employer_api": False,
                "match_score": round(float(match_obj.overall_score), 1) if match_obj else None,
                "eligibility_status": match_obj.eligibility_status if match_obj else "unverified",
                "matched_skills": list(match_obj.matched_skills or []) if match_obj else list(raw.get("skills") or [])[:8],
                "missing_skills": list(match_obj.missing_required_skills or []) if match_obj else [],
                "recommendation": match_obj.explanation if match_obj else (raw.get("eligibility_note") or "Discovered via AI web search; confirm details on original posting."),
                "classification_summary": classification_summary,
            }
        )

    result_summaries.sort(key=lambda x: (x["match_score"] is None, -(x["match_score"] or 0.0)))
    session.matched_count = matched_count
    session.result_summaries = result_summaries

    _update_stage(
        db,
        session,
        "evaluating_eligibility",
        "completed",
        f"Evaluated {len(stored_jobs)} job(s); {matched_count} matched via M5 engine.",
    )
    _update_stage(
        db,
        session,
        "ranking_opportunities",
        "completed",
        f"Ranked {len(result_summaries)} opportunity card(s).",
    )
    _update_stage(
        db,
        session,
        "preparing_recommendations",
        "completed",
        f"Search finished ({len(result_summaries)} result(s)).",
        event_type="completed",
        payload={"total_results": len(result_summaries), "new_jobs": new_count},
    )

    session.status = "partial_failure" if partial_failure else "completed"
    session.completed_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(session)
    return session
