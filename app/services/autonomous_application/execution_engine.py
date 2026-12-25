"""Controlled autonomous application execution engine (Milestone 9)."""

import asyncio
from datetime import datetime, timezone
from hashlib import sha256
import logging
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.logging import redact_sensitive_text
from app.models.agent_settings import AgentSettings
from app.models.application import ApplicationStatusHistory, JobApplication
from app.models.autonomous_application import (
    ApplicationAgentRun,
    ApplicationAnswer,
    ApplicationAttempt,
    ApplicationQuestion,
)
from app.models.job import Job
from app.models.profile import UserProfile
from app.models.tailored_resume import TailoredResume
from app.models.user import User
from app.schemas.autonomous_application import (
    AnswerSubmissionItem,
    ApplicationAttemptDetail,
    ApplicationAttemptSummary,
)
from app.schemas.tailored_resume import TailoredResumeContent
from app.services.agent_settings_service import get_or_create_agent_settings
from app.services.autonomous_application.adapters.base_adapter import (
    BaseApplicationAdapter,
    SubmissionAuthError,
    SubmissionError,
    SubmissionPayload,
    SubmissionTimeoutError,
)
from app.services.autonomous_application.adapters.registry import (
    build_adapter_registry,
    get_adapter_for_source,
)
from app.services.autonomous_application.daily_limit import get_daily_limit_status
from app.services.autonomous_application.eligibility_gate import (
    evaluate_job_eligibility,
    is_within_active_window,
)
from app.services.autonomous_application.question_engine import build_questions_and_answers
from app.services.autonomous_application.state_machine import transition_attempt
from app.services.resume_tailoring.export_service import export_resume_pdf
from app.services.resume_tailoring.tailoring_provider import GeminiTailoringProvider
from app.services.resume_tailoring.tailoring_service import generate_tailored_resume

logger = logging.getLogger(__name__)


def make_idempotency_key(user_id: int, job_id: UUID) -> str:
    """Stable per-owner-per-job idempotency key preventing duplicate submissions."""
    digest = sha256(f"jobpilot:{user_id}:{job_id}".encode("utf-8")).hexdigest()
    return f"jp-{digest[:40]}"


def _find_or_create_attempt(
    db: Session,
    user_id: int,
    job: Job,
    agent_run_id: UUID | None = None,
) -> tuple[ApplicationAttempt, bool]:
    """Return (attempt, created). Reuses non-cancelled/non-failed attempts via idempotency key."""
    idem_key = make_idempotency_key(user_id, job.id)
    existing = db.scalar(
        select(ApplicationAttempt)
        .where(
            ApplicationAttempt.user_id == user_id,
            ApplicationAttempt.idempotency_key == idem_key,
        )
        .limit(1)
    )
    if existing is not None:
        return existing, False

    attempt = ApplicationAttempt(
        user_id=user_id,
        agent_run_id=agent_run_id,
        job_id=job.id,
        provider=(job.source or "unknown")[:50],
        state="queued",
        idempotency_key=idem_key,
    )
    db.add(attempt)
    db.flush()
    transition_attempt(
        db,
        attempt,
        "queued",
        f"Queued application attempt for '{job.title}' at '{job.company_name}'.",
        event_type="queued",
    )
    return attempt, True


def _prepare_resume_for_attempt(
    db: Session,
    user_id: int,
    job: Job,
    attempt: ApplicationAttempt,
    agent_settings: AgentSettings,
    settings: Settings,
    master_resume_id: int | None,
) -> tuple[TailoredResume | None, str | None]:
    """Reuse existing tailored resume or call M6 engine depending on policy."""
    policy = agent_settings.resume_selection_policy or "tailor_master"
    existing_tailored = db.scalar(
        select(TailoredResume)
        .where(
            TailoredResume.user_id == user_id,
            TailoredResume.job_id == job.id,
            TailoredResume.tailoring_status.in_(("approved", "draft")),
        )
        .order_by(TailoredResume.version_number.desc())
        .limit(1)
    )

    if policy == "master_only":
        return existing_tailored, "Using confirmed master resume directly per resume_selection_policy."

    if existing_tailored is not None:
        return existing_tailored, f"Reusing existing tailored resume v{existing_tailored.version_number}."

    if policy == "existing_tailored":
        return None, "No existing tailored resume found; continuing with confirmed master resume."

    if not settings.is_gemini_configured:
        return None, "GEMINI_API_KEY not configured; skipped automatic resume tailoring."

    try:
        provider = GeminiTailoringProvider(settings)
        coro = generate_tailored_resume(
            db,
            user_id,
            job.id,
            provider,
            master_resume_id=master_resume_id,
        )
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            resp = asyncio.run(coro)
        else:
            from concurrent.futures import ThreadPoolExecutor

            with ThreadPoolExecutor(max_workers=1) as pool:
                resp = pool.submit(asyncio.run, coro).result()
        created = db.scalar(
            select(TailoredResume).where(TailoredResume.id == resp.id).limit(1)
        )
        return created, f"Generated tailored resume v{resp.version_number} via M6 engine."
    except Exception as exc:
        logger.warning(
            "Tailored resume generation skipped during autonomous preparation.",
            extra={"event": "autonomous.tailor_skipped", "error_type": type(exc).__name__},
        )
        return None, f"Automatic tailoring unavailable ({type(exc).__name__}); proceeding without new tailored version."


def _link_confirmed_m7_application(
    db: Session,
    user_id: int,
    job: Job,
    attempt: ApplicationAttempt,
    confirmation_id: str | None,
) -> JobApplication:
    """Create or update M7 JobApplication ONLY after a confirmed external submission."""
    existing = db.scalar(
        select(JobApplication)
        .where(JobApplication.user_id == user_id, JobApplication.job_id == job.id)
        .limit(1)
    )
    now = datetime.now(timezone.utc)
    note_suffix = f"Confirmed via authorized {attempt.provider} API"
    if confirmation_id:
        note_suffix += f" (ref: {confirmation_id})"

    if existing is None:
        app_row = JobApplication(
            user_id=user_id,
            job_id=job.id,
            tailored_resume_id=attempt.tailored_resume_id,
            company_name=job.company_name,
            job_title=job.title,
            job_url=job.application_url,
            application_status="Applied",
            employment_type=job.employment_type,
            location=job.location,
            application_date=now.date(),
            notes=note_suffix,
        )
        db.add(app_row)
        db.flush()
        db.add(
            ApplicationStatusHistory(
                application_id=app_row.id,
                previous_status=None,
                new_status="Applied",
                notes=note_suffix,
            )
        )
        db.flush()
        return app_row

    prev = existing.application_status
    existing.application_status = "Applied"
    existing.application_date = existing.application_date or now.date()
    existing.tailored_resume_id = existing.tailored_resume_id or attempt.tailored_resume_id
    existing.notes = f"{existing.notes}\n{note_suffix}".strip() if existing.notes else note_suffix
    db.add(
        ApplicationStatusHistory(
            application_id=existing.id,
            previous_status=prev,
            new_status="Applied",
            notes=note_suffix,
        )
    )
    db.flush()
    return existing


def _build_submission_payload(
    db: Session,
    user: User,
    job: Job,
    attempt: ApplicationAttempt,
) -> SubmissionPayload:
    profile = db.scalar(select(UserProfile).where(UserProfile.user_id == user.id).limit(1))
    answers: dict[str, str] = {}
    for q in attempt.questions:
        if q.answer and q.answer.answer_text:
            answers[q.question_key] = q.answer.answer_text

    resume_pdf: bytes | None = None
    resume_filename: str | None = None
    if attempt.tailored_resume_id:
        tr = db.scalar(
            select(TailoredResume).where(TailoredResume.id == attempt.tailored_resume_id).limit(1)
        )
        if tr and isinstance(tr.tailored_content, dict):
            try:
                content = TailoredResumeContent.model_validate(tr.tailored_content)
                resume_pdf = export_resume_pdf(content)
                resume_filename = f"resume-{attempt.id.hex[:8]}.pdf"
            except Exception:
                resume_pdf = None

    return SubmissionPayload(
        idempotency_key=attempt.idempotency_key,
        source_job_id=job.source_job_id,
        application_url=job.application_url,
        candidate_name=(profile.full_name if profile and profile.full_name else user.email.split("@")[0]),
        candidate_email=user.email,
        candidate_phone=profile.phone_number if profile else None,
        answers=answers,
        resume_filename=resume_filename,
        resume_pdf_bytes=resume_pdf,
        linkedin_url=profile.linkedin_url if profile else None,
        github_url=profile.github_url if profile else None,
        portfolio_url=profile.portfolio_url if profile else None,
        raw_job_data=job.raw_data if isinstance(job.raw_data, dict) else {},
    )


def _execute_authorized_submission(
    db: Session,
    user: User,
    job: Job,
    attempt: ApplicationAttempt,
    agent_settings: AgentSettings,
    adapter: BaseApplicationAdapter,
) -> ApplicationAttempt:
    # Hard server-side daily cap check (counts submitted today + in-flight reserved).
    limit_status = get_daily_limit_status(
        db,
        user.id,
        agent_settings,
        exclude_attempt_id=attempt.id,
    )
    if limit_status.limit_reached:
        transition_attempt(
            db,
            attempt,
            "manual_action_required",
            f"Daily application limit reached ({limit_status.daily_limit}/day). Deferred to manual queue.",
            event_type="daily_limit_reached",
        )
        attempt.error_message = f"Daily limit of {limit_status.daily_limit} applications reached."
        db.commit()
        return attempt

    payload = _build_submission_payload(db, user, job, attempt)
    transition_attempt(
        db,
        attempt,
        "submitting",
        f"Submitting via authorized {adapter.display_name} API (idempotency key: {attempt.idempotency_key[:12]}...).",
        event_type="submission_started",
    )
    db.commit()

    try:
        result = adapter.submit_application(payload)
    except SubmissionTimeoutError as exc:
        safe_msg = redact_sensitive_text(str(exc))
        attempt.requires_status_verification = True
        attempt.error_message = safe_msg
        attempt.submission_result = {"outcome": "uncertain_timeout", "blind_retry_blocked": True}
        transition_attempt(
            db,
            attempt,
            "manual_action_required",
            f"{safe_msg} Automatic retry is blocked until status is verified.",
            event_type="submission_timeout_uncertain",
        )
        db.commit()
        return attempt
    except SubmissionAuthError as exc:
        safe_msg = redact_sensitive_text(str(exc))
        attempt.error_message = safe_msg
        attempt.submission_result = {"outcome": "auth_error"}
        transition_attempt(
            db,
            attempt,
            "failed",
            safe_msg,
            event_type="submission_auth_failed",
        )
        db.commit()
        return attempt
    except SubmissionError as exc:
        safe_msg = redact_sensitive_text(str(exc))
        attempt.error_message = safe_msg
        attempt.submission_result = {"outcome": "rejected"}
        transition_attempt(
            db,
            attempt,
            "failed",
            safe_msg,
            event_type="submission_failed",
        )
        db.commit()
        return attempt

    if not result.submitted:
        attempt.error_message = "Submission adapter did not confirm successful submission."
        attempt.submission_result = result.raw_response or {"confirmed": False}
        transition_attempt(
            db,
            attempt,
            "failed",
            attempt.error_message,
            event_type="submission_unconfirmed",
        )
        db.commit()
        return attempt

    attempt.external_confirmation_id = result.confirmation_id
    attempt.submission_result = result.raw_response or {"confirmed": True}
    attempt.error_message = None
    attempt.requires_status_verification = False

    m7_app = _link_confirmed_m7_application(db, user.id, job, attempt, result.confirmation_id)
    attempt.job_application_id = m7_app.id
    transition_attempt(
        db,
        attempt,
        "submitted",
        result.status_message or f"Confirmed submission via {adapter.display_name}.",
        event_type="submission_confirmed",
        metadata={"confirmation_id": result.confirmation_id},
    )
    db.commit()
    return attempt


def process_attempt(
    db: Session,
    user: User,
    attempt: ApplicationAttempt,
    settings: Settings,
    *,
    adapters: dict[str, BaseApplicationAdapter] | None = None,
    prepare_only: bool = False,
) -> ApplicationAttempt:
    """Advance one application attempt safely through the 11-state execution machine."""
    agent_settings = get_or_create_agent_settings(db, user.id)
    job = db.scalar(select(Job).where(Job.id == attempt.job_id, Job.user_id == user.id).limit(1))
    if job is None:
        transition_attempt(db, attempt, "failed", "Associated job record no longer exists.")
        db.commit()
        return attempt

    registry = adapters if adapters is not None else build_adapter_registry(settings)
    adapter = get_adapter_for_source(registry, job.source)
    attempt.adapter_authorized = adapter.is_authorized()

    if attempt.state in {"submitted", "cancelled"}:
        return attempt

    if attempt.state == "queued":
        transition_attempt(db, attempt, "eligibility_check", "Running deterministic eligibility gate.")
        decision = evaluate_job_eligibility(
            db, user.id, job, agent_settings, exclude_attempt_id=attempt.id
        )
        attempt.eligibility_passed = decision.passed
        attempt.eligibility_reasons = decision.reasons
        attempt.job_match_id = decision.match_id

        if not decision.passed:
            attempt.error_message = "; ".join(decision.reasons)
            transition_attempt(
                db,
                attempt,
                "failed",
                f"Eligibility check failed: {attempt.error_message}",
                event_type="eligibility_failed",
                metadata={"reasons": decision.reasons},
            )
            db.commit()
            return attempt

        transition_attempt(
            db,
            attempt,
            "resume_preparation",
            "Eligibility passed. Preparing resume package.",
            event_type="eligibility_passed",
            metadata={"requires_manual_review": decision.requires_manual_review},
        )
        tailored, note = _prepare_resume_for_attempt(
            db, user.id, job, attempt, agent_settings, settings, decision.master_resume_id
        )
        if tailored is not None:
            attempt.tailored_resume_id = tailored.id

        transition_attempt(
            db,
            attempt,
            "question_extraction",
            f"Resume step finished ({note}). Extracting application questions.",
            event_type="resume_prepared",
        )
        adapter_qs = (
            adapter.fetch_questions(job.source_job_id, job.raw_data if isinstance(job.raw_data, dict) else {})
            if adapter.is_authorized()
            else []
        )
        pending_review = build_questions_and_answers(
            db, user, attempt, agent_settings, adapter_questions=adapter_qs
        )

        if pending_review > 0 or decision.requires_manual_review:
            reason = (
                f"{pending_review} required/sensitive question(s) need explicit owner confirmation."
                if pending_review > 0
                else "Insufficient match information; owner review required before submission."
            )
            transition_attempt(
                db,
                attempt,
                "awaiting_user_input",
                reason,
                event_type="user_review_required",
                metadata={"pending_review_count": pending_review},
            )
            db.commit()
            return attempt

        if prepare_only or not adapter.is_authorized():
            msg = (
                "Prepared for manual completion (prepare-only mode)."
                if prepare_only
                else f"No employer-authorized submission API is configured for {adapter.display_name}. Prepared for manual completion."
            )
            transition_attempt(db, attempt, "manual_action_required", msg, event_type="manual_handoff")
            db.commit()
            return attempt

        if not agent_settings.is_agent_enabled or agent_settings.is_agent_paused:
            transition_attempt(
                db,
                attempt,
                "manual_action_required",
                "Autonomous submission is disabled or paused. Prepared for owner action.",
                event_type="agent_inactive_handoff",
            )
            db.commit()
            return attempt

        transition_attempt(
            db,
            attempt,
            "ready_to_submit",
            f"All checks and verified answers passed. Ready for authorized {adapter.display_name} submission.",
        )
        db.commit()

    if attempt.state == "ready_to_submit":
        if prepare_only or not adapter.is_authorized():
            transition_attempt(
                db,
                attempt,
                "manual_action_required",
                f"No authorized write API configured for {adapter.display_name}; manual submission required.",
            )
            db.commit()
            return attempt
        return _execute_authorized_submission(db, user, job, attempt, agent_settings, adapter)

    return attempt


def run_autonomous_batch(
    db: Session,
    user: User,
    settings: Settings,
    *,
    job_ids: list[UUID] | None = None,
    prepare_only: bool = False,
    max_jobs: int = 10,
    adapters: dict[str, BaseApplicationAdapter] | None = None,
) -> ApplicationAgentRun:
    """Execute a controlled autonomous application batch respecting all safety gates."""
    agent_settings = get_or_create_agent_settings(db, user.id)

    if not prepare_only:
        if not agent_settings.is_agent_enabled:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Autonomous submission is disabled by default. Enable it in Agent Settings or use Prepare-Only mode.",
            )
        if agent_settings.is_agent_paused:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Autonomous agent is currently paused. Resume it before starting a run.",
            )
        if not is_within_active_window(agent_settings):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Current UTC hour is outside your configured application time window.",
            )

    run = ApplicationAgentRun(user_id=user.id, trigger_type="manual", status="running")
    db.add(run)
    db.flush()

    if job_ids:
        jobs = list(
            db.scalars(select(Job).where(Job.user_id == user.id, Job.id.in_(job_ids))).all()
        )
    else:
        jobs = list(
            db.scalars(
                select(Job)
                .where(Job.user_id == user.id, Job.is_active.is_(True))
                .order_by(Job.discovered_at.desc())
                .limit(max_jobs)
            ).all()
        )

    for job in jobs[:max_jobs]:
        # Re-check pause flag between items so Pause halts cleanly.
        db.refresh(agent_settings)
        if not prepare_only and agent_settings.is_agent_paused:
            run.status = "paused"
            break

        run.evaluated_count += 1
        attempt, created = _find_or_create_attempt(db, user.id, job, agent_run_id=run.id)
        if created:
            run.queued_count += 1
        if attempt.state in {"submitted", "cancelled"}:
            run.skipped_count += 1
            continue

        result = process_attempt(
            db,
            user,
            attempt,
            settings,
            adapters=adapters,
            prepare_only=prepare_only,
        )
        if result.state == "submitted":
            run.submitted_count += 1
        elif result.state == "manual_action_required":
            run.manual_action_count += 1
        elif result.state == "awaiting_user_input":
            run.awaiting_input_count += 1
        elif result.state == "failed":
            run.failed_count += 1

    if run.status == "running":
        run.status = "completed"
    run.finished_at = datetime.now(timezone.utc)
    run.summary = {
        "prepare_only": prepare_only,
        "daily_limit": agent_settings.daily_application_limit,
    }
    db.commit()
    db.refresh(run)
    return run


def submit_user_answers(
    db: Session,
    user: User,
    attempt: ApplicationAttempt,
    answers: list[AnswerSubmissionItem],
    settings: Settings,
    *,
    proceed_to_submit: bool = True,
    adapters: dict[str, BaseApplicationAdapter] | None = None,
) -> ApplicationAttempt:
    """Apply owner-confirmed answers and optionally advance from awaiting_user_input."""
    if attempt.state != "awaiting_user_input":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot submit review answers while attempt is in state '{attempt.state}'.",
        )

    agent_settings = get_or_create_agent_settings(db, user.id)
    policies = dict(agent_settings.verified_answer_policies or {})
    by_qid = {q.id: q for q in attempt.questions}
    now = datetime.now(timezone.utc)

    for item in answers:
        q = by_qid.get(item.question_id)
        if q is None or q.answer is None:
            continue
        q.answer.answer_text = item.answer_text.strip()
        q.answer.answer_source = "user_confirmed"
        q.answer.confidence = "verified" if item.confirmed else "ambiguous"
        q.answer.user_confirmed = item.confirmed
        q.answer.needs_user_review = not item.confirmed
        q.answer.confirmed_at = now if item.confirmed else None

        if item.save_as_policy and item.confirmed and item.answer_text.strip():
            policies[q.question_key] = item.answer_text.strip()

    agent_settings.verified_answer_policies = policies
    db.flush()

    unresolved = [
        q
        for q in attempt.questions
        if q.answer and q.answer.needs_user_review and (q.is_required or q.is_sensitive)
    ]
    if unresolved:
        db.commit()
        return attempt

    registry = adapters if adapters is not None else build_adapter_registry(settings)
    adapter = get_adapter_for_source(registry, attempt.provider)
    attempt.adapter_authorized = adapter.is_authorized()

    if not proceed_to_submit or not adapter.is_authorized() or not agent_settings.is_agent_enabled or agent_settings.is_agent_paused:
        transition_attempt(
            db,
            attempt,
            "manual_action_required",
            "Owner confirmed all answers. Ready for manual submission (or enable authorized adapter).",
            event_type="answers_confirmed_manual",
        )
        db.commit()
        return attempt

    transition_attempt(
        db,
        attempt,
        "ready_to_submit",
        "All required and sensitive answers confirmed by owner.",
        event_type="answers_confirmed",
    )
    db.commit()
    return process_attempt(db, user, attempt, settings, adapters=registry, prepare_only=False)


def retry_attempt_safely(
    db: Session,
    user: User,
    attempt: ApplicationAttempt,
    settings: Settings,
    *,
    status_verified_not_submitted: bool = False,
    adapters: dict[str, BaseApplicationAdapter] | None = None,
) -> ApplicationAttempt:
    """Block blind retries after uncertain network timeouts."""
    agent_settings = get_or_create_agent_settings(db, user.id)
    if attempt.requires_status_verification and not status_verified_not_submitted:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Previous submission timed out with an uncertain outcome. Confirm status externally before retrying.",
        )
    if attempt.retry_count >= max(0, agent_settings.max_submission_retries):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Retry limit reached ({agent_settings.max_submission_retries}).",
        )
    if attempt.state not in {"failed", "manual_action_required"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot retry attempt in state '{attempt.state}'.",
        )

    attempt.requires_status_verification = False
    attempt.retry_count += 1
    attempt.error_message = None
    target_state = "ready_to_submit" if attempt.eligibility_passed else "queued"
    transition_attempt(
        db,
        attempt,
        target_state,
        f"Owner triggered safe retry #{attempt.retry_count}.",
        event_type="safe_retry",
    )
    db.commit()
    return process_attempt(db, user, attempt, settings, adapters=adapters, prepare_only=False)


def serialize_attempt_summary(db: Session, attempt: ApplicationAttempt) -> ApplicationAttemptSummary:
    job = db.scalar(select(Job).where(Job.id == attempt.job_id).limit(1))
    pending_review = sum(
        1
        for q in attempt.questions
        if q.answer and q.answer.needs_user_review and (q.is_required or q.is_sensitive)
    )
    return ApplicationAttemptSummary(
        id=attempt.id,
        job_id=attempt.job_id,
        job_title=job.title if job else "Deleted Job",
        company_name=job.company_name if job else "Unknown",
        location=job.location if job else None,
        application_url=job.application_url if job else None,
        provider=attempt.provider,
        state=attempt.state,
        adapter_authorized=attempt.adapter_authorized,
        eligibility_passed=attempt.eligibility_passed,
        eligibility_reasons=list(attempt.eligibility_reasons or []),
        job_match_id=attempt.job_match_id,
        tailored_resume_id=attempt.tailored_resume_id,
        job_application_id=attempt.job_application_id,
        external_confirmation_id=attempt.external_confirmation_id,
        requires_status_verification=attempt.requires_status_verification,
        retry_count=attempt.retry_count,
        error_message=attempt.error_message,
        pending_review_count=pending_review,
        started_at=attempt.started_at,
        submitted_at=attempt.submitted_at,
        created_at=attempt.created_at,
        updated_at=attempt.updated_at,
    )


def serialize_attempt_detail(db: Session, attempt: ApplicationAttempt) -> ApplicationAttemptDetail:
    summary = serialize_attempt_summary(db, attempt)
    return ApplicationAttemptDetail(
        **summary.model_dump(),
        idempotency_key=attempt.idempotency_key,
        submission_result=dict(attempt.submission_result or {}),
        questions=attempt.questions,  # type: ignore[arg-type]
        execution_logs=attempt.execution_logs,  # type: ignore[arg-type]
    )
