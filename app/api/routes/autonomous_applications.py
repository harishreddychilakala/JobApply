"""Authenticated API routes for Milestone 9 Autonomous AI Job Application Engine."""

from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.core.config import Settings, get_settings
from app.database.session import get_db
from app.models.autonomous_application import (
    ATTEMPT_STATES,
    ApplicationAgentRun,
    ApplicationAttempt,
)
from app.models.job import Job
from app.models.user import User
from app.schemas.autonomous_application import (
    AdapterCapabilityResponse,
    AgentRunResponse,
    ApplicationAttemptDetail,
    ApplicationAttemptSummary,
    AutonomousDashboardResponse,
    AutonomousSettingsResponse,
    AutonomousSettingsUpdate,
    DailyLimitStatusResponse,
    ExcludeCompanyRequest,
    QueueJobsRequest,
    RetryAttemptRequest,
    StartAgentRunRequest,
    SubmitAnswersRequest,
)
from app.services.agent_settings_service import get_or_create_agent_settings
from app.services.autonomous_application.adapters.base_adapter import BaseApplicationAdapter
from app.services.autonomous_application.adapters.registry import build_adapter_registry
from app.services.autonomous_application.daily_limit import get_daily_limit_status
from app.services.autonomous_application.execution_engine import (
    _find_or_create_attempt,
    process_attempt,
    retry_attempt_safely,
    run_autonomous_batch,
    serialize_attempt_detail,
    serialize_attempt_summary,
    submit_user_answers,
)
from app.services.autonomous_application.state_machine import transition_attempt

router = APIRouter(prefix="/autonomous", tags=["Autonomous Applications"])


def get_application_adapters(
    settings: Settings = Depends(get_settings),
) -> dict[str, BaseApplicationAdapter]:
    """Dependency providing authorized/manual ATS submission adapters."""
    return build_adapter_registry(settings)


def _get_owned_attempt(db: Session, user_id: int, attempt_id: UUID) -> ApplicationAttempt:
    attempt = db.scalar(
        select(ApplicationAttempt)
        .where(ApplicationAttempt.id == attempt_id, ApplicationAttempt.user_id == user_id)
        .limit(1)
    )
    if attempt is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Application attempt not found.",
        )
    return attempt


@router.get("/settings", response_model=AutonomousSettingsResponse)
def read_autonomous_settings(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AutonomousSettingsResponse:
    record = get_or_create_agent_settings(db, current_user.id)
    return AutonomousSettingsResponse.model_validate(record)


@router.put("/settings", response_model=AutonomousSettingsResponse)
def update_autonomous_settings(
    payload: AutonomousSettingsUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AutonomousSettingsResponse:
    record = get_or_create_agent_settings(db, current_user.id)
    for field, value in payload.model_dump().items():
        setattr(record, field, value)
    db.commit()
    db.refresh(record)
    return AutonomousSettingsResponse.model_validate(record)


@router.get("/adapters", response_model=list[AdapterCapabilityResponse])
def read_adapters(
    _current_user: User = Depends(get_current_user),
    adapters: dict[str, BaseApplicationAdapter] = Depends(get_application_adapters),
) -> list[AdapterCapabilityResponse]:
    return [
        AdapterCapabilityResponse(
            source=cap.source,
            display_name=cap.display_name,
            authorized=cap.authorized,
            submission_mode=cap.submission_mode,
            auth_requirement=cap.auth_requirement,
            notes=cap.notes,
        )
        for cap in (a.get_capability() for a in adapters.values())
    ]


@router.get("/dashboard", response_model=AutonomousDashboardResponse)
def read_dashboard(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    adapters: dict[str, BaseApplicationAdapter] = Depends(get_application_adapters),
) -> AutonomousDashboardResponse:
    agent_cfg = get_or_create_agent_settings(db, current_user.id)
    limit = get_daily_limit_status(db, current_user.id, agent_cfg)

    rows = db.execute(
        select(ApplicationAttempt.state, func.count(ApplicationAttempt.id))
        .where(ApplicationAttempt.user_id == current_user.id)
        .group_by(ApplicationAttempt.state)
    ).all()
    state_counts = {state: 0 for state in ATTEMPT_STATES}
    for state, count in rows:
        state_counts[state] = int(count)

    elig_fail = int(
        db.scalar(
            select(func.count(ApplicationAttempt.id)).where(
                ApplicationAttempt.user_id == current_user.id,
                ApplicationAttempt.eligibility_passed.is_(False),
                ApplicationAttempt.state == "failed",
            )
        )
        or 0
    )

    runs = list(
        db.scalars(
            select(ApplicationAgentRun)
            .where(ApplicationAgentRun.user_id == current_user.id)
            .order_by(ApplicationAgentRun.started_at.desc())
            .limit(10)
        ).all()
    )

    return AutonomousDashboardResponse(
        is_agent_enabled=agent_cfg.is_agent_enabled,
        is_agent_paused=agent_cfg.is_agent_paused,
        daily_limit=DailyLimitStatusResponse(
            daily_limit=limit.daily_limit,
            submitted_today=limit.submitted_today,
            reserved_in_flight=limit.reserved_in_flight,
            remaining=limit.remaining,
            limit_reached=limit.limit_reached,
        ),
        state_counts=state_counts,
        eligibility_failure_count=elig_fail,
        recent_runs=[AgentRunResponse.model_validate(r) for r in runs],
        adapters=[
            AdapterCapabilityResponse(
                source=cap.source,
                display_name=cap.display_name,
                authorized=cap.authorized,
                submission_mode=cap.submission_mode,
                auth_requirement=cap.auth_requirement,
                notes=cap.notes,
            )
            for cap in (a.get_capability() for a in adapters.values())
        ],
    )


@router.post("/agent/pause", response_model=AutonomousSettingsResponse)
def pause_agent(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AutonomousSettingsResponse:
    record = get_or_create_agent_settings(db, current_user.id)
    record.is_agent_paused = True
    db.commit()
    db.refresh(record)
    return AutonomousSettingsResponse.model_validate(record)


@router.post("/agent/resume", response_model=AutonomousSettingsResponse)
def resume_agent(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AutonomousSettingsResponse:
    record = get_or_create_agent_settings(db, current_user.id)
    record.is_agent_paused = False
    db.commit()
    db.refresh(record)
    return AutonomousSettingsResponse.model_validate(record)


@router.post("/runs/start", response_model=AgentRunResponse)
def start_run(
    payload: StartAgentRunRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    adapters: dict[str, BaseApplicationAdapter] = Depends(get_application_adapters),
) -> AgentRunResponse:
    req = payload or StartAgentRunRequest()
    run = run_autonomous_batch(
        db,
        current_user,
        settings,
        job_ids=req.job_ids,
        prepare_only=req.prepare_only,
        max_jobs=req.max_jobs,
        adapters=adapters,
    )
    return AgentRunResponse.model_validate(run)


@router.post("/runs/{run_id}/stop", response_model=AgentRunResponse)
def stop_run(
    run_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AgentRunResponse:
    run = db.scalar(
        select(ApplicationAgentRun)
        .where(ApplicationAgentRun.id == run_id, ApplicationAgentRun.user_id == current_user.id)
        .limit(1)
    )
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent run not found.")
    agent_cfg = get_or_create_agent_settings(db, current_user.id)
    agent_cfg.is_agent_paused = True
    if run.status == "running":
        run.status = "stopped"
        run.finished_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(run)
    return AgentRunResponse.model_validate(run)


@router.post("/queue", response_model=list[ApplicationAttemptSummary])
def queue_jobs(
    payload: QueueJobsRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ApplicationAttemptSummary]:
    jobs = list(
        db.scalars(
            select(Job).where(Job.user_id == current_user.id, Job.id.in_(payload.job_ids))
        ).all()
    )
    results: list[ApplicationAttemptSummary] = []
    for job in jobs:
        attempt, _created = _find_or_create_attempt(db, current_user.id, job)
        results.append(serialize_attempt_summary(db, attempt))
    db.commit()
    return results


@router.get("/attempts", response_model=list[ApplicationAttemptSummary])
def list_attempts(
    state: str | None = Query(default=None),
    provider: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ApplicationAttemptSummary]:
    query = select(ApplicationAttempt).where(ApplicationAttempt.user_id == current_user.id)
    if state:
        query = query.where(ApplicationAttempt.state == state)
    if provider:
        query = query.where(ApplicationAttempt.provider == provider.lower())
    attempts = list(
        db.scalars(query.order_by(ApplicationAttempt.updated_at.desc()).limit(limit)).all()
    )
    return [serialize_attempt_summary(db, a) for a in attempts]


@router.get("/attempts/{attempt_id}", response_model=ApplicationAttemptDetail)
def read_attempt_detail(
    attempt_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ApplicationAttemptDetail:
    attempt = _get_owned_attempt(db, current_user.id, attempt_id)
    return serialize_attempt_detail(db, attempt)


@router.post("/attempts/{attempt_id}/process", response_model=ApplicationAttemptDetail)
def advance_attempt(
    attempt_id: UUID,
    prepare_only: bool = Query(default=False),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    adapters: dict[str, BaseApplicationAdapter] = Depends(get_application_adapters),
) -> ApplicationAttemptDetail:
    attempt = _get_owned_attempt(db, current_user.id, attempt_id)
    updated = process_attempt(
        db,
        current_user,
        attempt,
        settings,
        adapters=adapters,
        prepare_only=prepare_only,
    )
    db.refresh(updated)
    return serialize_attempt_detail(db, updated)


@router.post("/attempts/{attempt_id}/answers", response_model=ApplicationAttemptDetail)
def confirm_answers(
    attempt_id: UUID,
    payload: SubmitAnswersRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    adapters: dict[str, BaseApplicationAdapter] = Depends(get_application_adapters),
) -> ApplicationAttemptDetail:
    attempt = _get_owned_attempt(db, current_user.id, attempt_id)
    updated = submit_user_answers(
        db,
        current_user,
        attempt,
        payload.answers,
        settings,
        proceed_to_submit=payload.proceed_to_submit,
        adapters=adapters,
    )
    db.refresh(updated)
    return serialize_attempt_detail(db, updated)


@router.post("/attempts/{attempt_id}/cancel", response_model=ApplicationAttemptDetail)
def cancel_attempt(
    attempt_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ApplicationAttemptDetail:
    attempt = _get_owned_attempt(db, current_user.id, attempt_id)
    if attempt.state in {"submitted", "cancelled"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot cancel attempt already in state '{attempt.state}'.",
        )
    transition_attempt(db, attempt, "cancelled", "Cancelled by owner.", event_type="cancelled")
    db.commit()
    db.refresh(attempt)
    return serialize_attempt_detail(db, attempt)


@router.post("/attempts/{attempt_id}/retry", response_model=ApplicationAttemptDetail)
def retry_attempt(
    attempt_id: UUID,
    payload: RetryAttemptRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    adapters: dict[str, BaseApplicationAdapter] = Depends(get_application_adapters),
) -> ApplicationAttemptDetail:
    attempt = _get_owned_attempt(db, current_user.id, attempt_id)
    req = payload or RetryAttemptRequest()
    updated = retry_attempt_safely(
        db,
        current_user,
        attempt,
        settings,
        status_verified_not_submitted=req.status_verified_not_submitted,
        adapters=adapters,
    )
    db.refresh(updated)
    return serialize_attempt_detail(db, updated)


@router.post("/exclusions/company", response_model=AutonomousSettingsResponse)
def add_excluded_company(
    payload: ExcludeCompanyRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AutonomousSettingsResponse:
    record = get_or_create_agent_settings(db, current_user.id)
    name = payload.company_name.strip()
    existing = list(record.excluded_companies or [])
    if name and all(item.casefold() != name.casefold() for item in existing):
        existing.append(name)
        record.excluded_companies = existing
        db.commit()
        db.refresh(record)
    return AutonomousSettingsResponse.model_validate(record)
