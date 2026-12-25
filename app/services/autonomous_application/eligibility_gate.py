"""Deterministic eligibility gate evaluated before preparing or submitting applications."""

from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.agent_settings import AgentSettings
from app.models.application import JobApplication
from app.models.autonomous_application import ApplicationAttempt
from app.models.job import Job
from app.models.job_match import JobMatch
from app.models.preferences import JobPreferences
from app.models.resume import Resume, ResumeExtraction
from app.services.job_discovery.normalization_service import validate_external_url

_APPLIED_M7_STATUSES = frozenset(
    {"Applied", "Online Assessment", "Interview", "Offer", "Rejected", "Withdrawn"}
)


@dataclass(frozen=True)
class EligibilityDecision:
    """Outcome of strict pre-application eligibility gating."""

    passed: bool
    requires_manual_review: bool = False
    reasons: list[str] = field(default_factory=list)
    match_id: object | None = None
    master_resume_id: int | None = None


def is_within_active_window(agent_settings: AgentSettings, now: datetime | None = None) -> bool:
    """Check optional UTC hour window (handles overnight spans like 22 -> 6)."""
    start_h = agent_settings.active_window_start_hour
    end_h = agent_settings.active_window_end_hour
    if start_h is None or end_h is None:
        return True
    current_hour = (now or datetime.now(timezone.utc)).hour
    if start_h == end_h:
        return True
    if start_h < end_h:
        return start_h <= current_hour < end_h
    return current_hour >= start_h or current_hour < end_h


def _extract_job_deadline(job: Job) -> date | None:
    raw = job.raw_data if isinstance(job.raw_data, dict) else {}
    raw_deadline = raw.get("deadline") or raw.get("closing_date")
    if isinstance(raw_deadline, str) and raw_deadline.strip():
        try:
            return date.fromisoformat(raw_deadline.strip()[:10])
        except ValueError:
            return None
    return None


def evaluate_job_eligibility(
    db: Session,
    user_id: int,
    job: Job,
    agent_settings: AgentSettings,
    *,
    exclude_attempt_id=None,
    now: datetime | None = None,
) -> EligibilityDecision:
    """Evaluate all safety, match, preference, duplicate, and resume requirements."""
    reasons: list[str] = []
    requires_manual_review = False
    current_time = now or datetime.now(timezone.utc)

    # 1. Job active & valid external URL.
    if not job.is_active:
        reasons.append("Job listing is no longer active.")
    if not validate_external_url(job.application_url):
        reasons.append("Job application URL is missing or invalid.")

    # 2. Deadline check when known.
    deadline = _extract_job_deadline(job)
    if deadline is not None and deadline < current_time.date():
        reasons.append(f"Application deadline ({deadline.isoformat()}) has already passed.")

    # 3. Duplicate prevention against M7 JobApplication records and existing M9 attempts.
    existing_app = db.scalar(
        select(JobApplication)
        .where(
            JobApplication.user_id == user_id,
            JobApplication.job_id == job.id,
            JobApplication.application_status.in_(_APPLIED_M7_STATUSES),
        )
        .limit(1)
    )
    if existing_app is not None:
        reasons.append(f"Already tracked in Applications as '{existing_app.application_status}'.")

    existing_attempt_q = select(ApplicationAttempt).where(
        ApplicationAttempt.user_id == user_id,
        ApplicationAttempt.job_id == job.id,
        ApplicationAttempt.state == "submitted",
    )
    if exclude_attempt_id is not None:
        existing_attempt_q = existing_attempt_q.where(ApplicationAttempt.id != exclude_attempt_id)
    if db.scalar(existing_attempt_q.limit(1)) is not None:
        reasons.append("An application for this job has already been submitted.")

    # 4. Excluded companies & job titles.
    company_lower = (job.company_name or "").casefold()
    for blocked in agent_settings.excluded_companies or []:
        if blocked.strip() and blocked.strip().casefold() in company_lower:
            reasons.append(f"Company '{job.company_name}' matches excluded company '{blocked}'.")
            break

    title_lower = (job.title or "").casefold()
    for blocked_title in agent_settings.excluded_job_titles or []:
        if blocked_title.strip() and blocked_title.strip().casefold() in title_lower:
            reasons.append(f"Job title matches excluded title rule '{blocked_title}'.")
            break

    # 5. Allowed job sources.
    allowed_sources = {s.strip().casefold() for s in (agent_settings.allowed_job_sources or []) if s.strip()}
    if allowed_sources and (job.source or "").casefold() not in allowed_sources:
        reasons.append(f"Source '{job.source}' is not in allowed job sources.")

    # 6. Allowed employment types (prefer agent settings, fallback to M2 JobPreferences).
    prefs = db.scalar(select(JobPreferences).where(JobPreferences.user_id == user_id).limit(1))
    allowed_emp = [e for e in (agent_settings.allowed_employment_types or []) if e.strip()]
    if not allowed_emp and prefs and prefs.preferred_job_types:
        allowed_emp = list(prefs.preferred_job_types)
    if allowed_emp and job.employment_type:
        norm_emp = job.employment_type.casefold().replace("-", "_").replace(" ", "_")
        allowed_norm = {e.casefold().replace("-", "_").replace(" ", "_") for e in allowed_emp}
        if norm_emp not in allowed_norm:
            reasons.append(f"Employment type '{job.employment_type}' is not in allowed types.")

    # 7. Allowed workplace types.
    allowed_wp = [w for w in (agent_settings.allowed_workplace_types or []) if w.strip()]
    if not allowed_wp and prefs and prefs.preferred_work_modes:
        allowed_wp = list(prefs.preferred_work_modes)
    if allowed_wp and job.workplace_type and job.workplace_type != "unknown":
        norm_wp = job.workplace_type.casefold().replace("-", "").replace(" ", "")
        allowed_wp_norm = {w.casefold().replace("-", "").replace(" ", "") for w in allowed_wp}
        if norm_wp not in allowed_wp_norm:
            reasons.append(f"Workplace type '{job.workplace_type}' is not allowed.")

    # 8. Location acceptability.
    pref_locations = [loc for loc in (agent_settings.preferred_locations_override or []) if loc.strip()]
    if not pref_locations and prefs and prefs.preferred_locations:
        pref_locations = list(prefs.preferred_locations)
    if pref_locations and job.location:
        loc_lower = job.location.casefold()
        is_remote = job.workplace_type == "remote"
        matched_loc = any(
            loc.strip().casefold() in loc_lower or (loc.strip().casefold() == "remote" and is_remote)
            for loc in pref_locations
            if loc.strip()
        )
        if not matched_loc:
            reasons.append(f"Location '{job.location}' does not match preferred locations.")

    # 9. Salary constraints (when job publishes salary).
    min_sal = (
        agent_settings.min_salary_override
        if agent_settings.min_salary_override is not None
        else (prefs.minimum_salary if prefs else None)
    )
    if min_sal is not None and job.salary_max is not None and float(job.salary_max) < float(min_sal):
        reasons.append(f"Listed max salary ({job.salary_max}) is below minimum requirement ({min_sal}).")

    # 10. Confirmed master resume check.
    master_resume = db.scalar(
        select(Resume)
        .where(Resume.user_id == user_id, Resume.is_master_resume.is_(True))
        .limit(1)
    )
    master_resume_id: int | None = None
    if master_resume is None:
        reasons.append("No active master resume found. Upload and confirm one in Resume Studio.")
    else:
        confirmed_ext = db.scalar(
            select(ResumeExtraction)
            .where(
                ResumeExtraction.resume_id == master_resume.id,
                ResumeExtraction.user_id == user_id,
                ResumeExtraction.extraction_status == "confirmed",
            )
            .limit(1)
        )
        if confirmed_ext is None:
            reasons.append("Master resume extraction has not been confirmed by the owner yet.")
        else:
            master_resume_id = master_resume.id

    # 11. Match score & M5 eligibility check.
    latest_match = db.scalar(
        select(JobMatch)
        .where(
            JobMatch.user_id == user_id,
            JobMatch.job_id == job.id,
            JobMatch.is_latest.is_(True),
        )
        .order_by(JobMatch.evaluated_at.desc())
        .limit(1)
    )
    min_score = float(agent_settings.autonomous_min_match_score or 0.0)
    match_id = latest_match.id if latest_match is not None else None
    if latest_match is None:
        requires_manual_review = True
    else:
        if latest_match.eligibility_status == "does_not_meet_mandatory":
            reasons.append("M5 evaluation marked candidate as 'does_not_meet_mandatory'.")
        elif latest_match.eligibility_status == "insufficient_information":
            requires_manual_review = True
        if float(latest_match.overall_score) < min_score:
            reasons.append(
                f"Match score ({latest_match.overall_score:.1f}) is below minimum threshold ({min_score:.1f})."
            )

    passed = len(reasons) == 0
    return EligibilityDecision(
        passed=passed,
        requires_manual_review=requires_manual_review,
        reasons=reasons,
        match_id=match_id,
        master_resume_id=master_resume_id,
    )
