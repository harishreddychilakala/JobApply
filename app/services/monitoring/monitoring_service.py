"""Monitoring, worker health, and stuck-execution detection service (Milestone 10)."""

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.logging import redact_sensitive_text
from app.database.session import db_manager
from app.models.agent_settings import AgentSettings
from app.models.autonomous_application import ApplicationAgentRun, ApplicationAttempt
from app.models.job import DiscoveryRun, Job
from app.models.notification import NotificationDelivery, WorkerHeartbeat
from app.services.autonomous_application.daily_limit import get_daily_limit_status

_INTERMEDIATE_ATTEMPT_STATES = (
    "eligibility_check",
    "resume_preparation",
    "question_extraction",
    "ready_to_submit",
    "submitting",
)


def record_worker_heartbeat(
    db: Session,
    worker_name: str,
    *,
    enabled: bool,
    status: str,
    current_task: str | None = None,
    success: bool = False,
    failure: bool = False,
    error_message: str | None = None,
) -> None:
    """Persist worker heartbeat without exposing secrets."""
    try:
        now = datetime.now(timezone.utc)
        row = db.scalar(
            select(WorkerHeartbeat).where(WorkerHeartbeat.worker_name == worker_name).limit(1)
        )
        if row is None:
            row = WorkerHeartbeat(worker_name=worker_name)
            db.add(row)
        row.enabled = enabled
        row.status = status
        row.current_task = current_task[:200] if current_task else None
        row.last_heartbeat_at = now
        if success:
            row.last_success_at = now
        if failure:
            row.last_failure_at = now
        if error_message is not None:
            row.last_error = redact_sensitive_text(error_message)[:500]
        elif success:
            row.last_error = None
        db.commit()
    except Exception:
        db.rollback()


def _get_alembic_revision(db: Session) -> str | None:
    try:
        return db.scalar(text("SELECT version_num FROM alembic_version LIMIT 1"))
    except Exception:
        return None


def get_backend_health_report(
    db: Session,
    settings: Settings,
    started_at: datetime | None,
) -> dict[str, Any]:
    db_result = db_manager.check_health(settings)
    revision = _get_alembic_revision(db) if db_result.connected else None
    uptime_seconds = (
        round((datetime.now(timezone.utc) - started_at).total_seconds(), 1)
        if started_at is not None
        else None
    )
    overall = "healthy" if db_result.status == "healthy" else (
        "degraded" if db_result.status == "not_configured" else "unavailable"
    )
    return {
        "status": overall,
        "version": settings.app_version,
        "environment": settings.environment,
        "uptime_seconds": uptime_seconds,
        "database": {
            "status": db_result.status,
            "configured": db_result.configured,
            "connected": db_result.connected,
            "latency_ms": db_result.latency_ms,
            "migration_revision": revision,
        },
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }


def get_workers_report(
    db: Session,
    settings: Settings,
    user_id: int,
    *,
    telegram_worker=None,
    notification_worker=None,
) -> list[dict[str, Any]]:
    agent_cfg = db.scalar(select(AgentSettings).where(AgentSettings.user_id == user_id).limit(1))
    heartbeats = {
        h.worker_name: h
        for h in db.scalars(select(WorkerHeartbeat)).all()
    }

    workers: list[dict[str, Any]] = []

    # 1. Discovery scheduler (intentionally disabled when schedule flag is off).
    sched_enabled = bool(
        settings.discovery_scheduler_enabled
        and agent_cfg is not None
        and agent_cfg.discovery_schedule_enabled
    )
    latest_disc = db.scalar(
        select(DiscoveryRun)
        .where(DiscoveryRun.user_id == user_id)
        .order_by(DiscoveryRun.started_at.desc())
        .limit(1)
    )
    disc_hb = heartbeats.get("discovery_scheduler")
    workers.append(
        {
            "worker_name": "discovery_scheduler",
            "display_name": "Job Discovery Scheduler",
            "enabled": sched_enabled,
            "status": "disabled" if not sched_enabled else (
                "degraded" if latest_disc and latest_disc.status == "failed" else "healthy"
            ),
            "running": sched_enabled,
            "last_success_at": (
                latest_disc.finished_at.isoformat()
                if latest_disc and latest_disc.status in {"completed", "partial_failure"} and latest_disc.finished_at
                else (disc_hb.last_success_at.isoformat() if disc_hb and disc_hb.last_success_at else None)
            ),
            "last_failure_at": (
                latest_disc.finished_at.isoformat()
                if latest_disc and latest_disc.status == "failed" and latest_disc.finished_at
                else (disc_hb.last_failure_at.isoformat() if disc_hb and disc_hb.last_failure_at else None)
            ),
            "current_task": disc_hb.current_task if disc_hb else None,
            "last_error": redact_sensitive_text(latest_disc.error_message) if latest_disc and latest_disc.error_message else None,
        }
    )

    # 2. Telegram polling worker.
    tg_enabled = bool(settings.is_telegram_configured and settings.telegram_polling_enabled)
    tg_snap = telegram_worker.snapshot() if telegram_worker is not None else None
    if not tg_enabled:
        tg_status = "disabled"
    elif tg_snap is not None and tg_snap.last_error:
        tg_status = "degraded"
    elif tg_snap is not None and tg_snap.running:
        tg_status = "healthy"
    else:
        tg_status = "unavailable"
    workers.append(
        {
            "worker_name": "telegram_poller",
            "display_name": "Telegram Polling Worker",
            "enabled": tg_enabled,
            "status": tg_status,
            "running": bool(tg_snap.running) if tg_snap is not None else False,
            "last_success_at": tg_snap.last_poll_at.isoformat() if tg_snap and tg_snap.last_poll_at else None,
            "last_failure_at": None,
            "current_task": f"polling ({tg_snap.processed_updates} updates)" if tg_snap and tg_snap.running else None,
            "last_error": redact_sensitive_text(tg_snap.last_error) if tg_snap and tg_snap.last_error else None,
        }
    )

    # 3. Notification delivery worker.
    notif_enabled = bool(settings.notifications_enabled and settings.notification_worker_enabled)
    n_snap = notification_worker.snapshot() if notification_worker is not None else None
    n_hb = heartbeats.get("notification_worker")
    if not notif_enabled:
        n_status = "disabled"
    elif (n_snap and n_snap.get("last_error")) or (n_hb and n_hb.last_error):
        n_status = "degraded"
    elif n_snap and n_snap.get("running"):
        n_status = "healthy"
    else:
        n_status = "healthy" if settings.environment == "test" else "unavailable"
    workers.append(
        {
            "worker_name": "notification_worker",
            "display_name": "Notification Delivery Worker",
            "enabled": notif_enabled,
            "status": n_status,
            "running": bool(n_snap.get("running")) if n_snap else False,
            "last_success_at": (
                n_hb.last_success_at.isoformat()
                if n_hb and n_hb.last_success_at
                else (n_snap["last_success_at"].isoformat() if n_snap and n_snap.get("last_success_at") else None)
            ),
            "last_failure_at": (
                n_hb.last_failure_at.isoformat()
                if n_hb and n_hb.last_failure_at
                else (n_snap["last_failure_at"].isoformat() if n_snap and n_snap.get("last_failure_at") else None)
            ),
            "current_task": n_hb.current_task if n_hb else None,
            "last_error": (
                redact_sensitive_text(n_snap["last_error"])
                if n_snap and n_snap.get("last_error")
                else (redact_sensitive_text(n_hb.last_error) if n_hb and n_hb.last_error else None)
            ),
        }
    )

    # 4. Autonomous application engine.
    auto_enabled = bool(agent_cfg is not None and agent_cfg.is_agent_enabled and not agent_cfg.is_agent_paused)
    latest_run = db.scalar(
        select(ApplicationAgentRun)
        .where(ApplicationAgentRun.user_id == user_id)
        .order_by(ApplicationAgentRun.started_at.desc())
        .limit(1)
    )
    auto_status = "disabled" if not auto_enabled else (
        "degraded" if latest_run and latest_run.status == "failed" else "healthy"
    )
    workers.append(
        {
            "worker_name": "autonomous_engine",
            "display_name": "Autonomous Application Engine",
            "enabled": auto_enabled,
            "status": auto_status,
            "running": bool(latest_run and latest_run.status == "running"),
            "last_success_at": (
                latest_run.finished_at.isoformat()
                if latest_run and latest_run.status == "completed" and latest_run.finished_at
                else None
            ),
            "last_failure_at": (
                latest_run.finished_at.isoformat()
                if latest_run and latest_run.status == "failed" and latest_run.finished_at
                else None
            ),
            "current_task": f"run:{latest_run.status}" if latest_run else None,
            "last_error": (
                redact_sensitive_text(latest_run.error_message)
                if latest_run and latest_run.error_message
                else None
            ),
        }
    )

    return workers


def get_discovery_monitoring(db: Session, settings: Settings, user_id: int) -> dict[str, Any]:
    runs = list(
        db.scalars(
            select(DiscoveryRun)
            .where(DiscoveryRun.user_id == user_id)
            .order_by(DiscoveryRun.started_at.desc())
            .limit(50)
        ).all()
    )
    total_jobs = int(db.scalar(select(func.count(Job.id)).where(Job.user_id == user_id)) or 0)
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=settings.stuck_discovery_timeout_minutes)

    stuck_runs = 0
    provider_failures: list[dict[str, Any]] = []
    for r in runs:
        started = r.started_at.replace(tzinfo=timezone.utc) if r.started_at.tzinfo is None else r.started_at
        if r.status == "running" and started < cutoff:
            stuck_runs += 1
        for pr in r.provider_results or []:
            if isinstance(pr, dict) and pr.get("status") == "failed":
                provider_failures.append(
                    {
                        "run_id": str(r.id),
                        "source": pr.get("source"),
                        "error": redact_sensitive_text(str(pr.get("error") or "Provider failed"))[:250],
                        "timestamp": r.started_at.isoformat(),
                    }
                )

    latest = runs[0] if runs else None
    return {
        "total_runs": len(runs),
        "successful_runs": sum(1 for r in runs if r.status == "completed"),
        "partial_failure_runs": sum(1 for r in runs if r.status == "partial_failure"),
        "failed_runs": sum(1 for r in runs if r.status == "failed"),
        "stuck_runs": stuck_runs,
        "total_stored_jobs": total_jobs,
        "total_new_jobs": sum(r.new_jobs_count for r in runs),
        "total_updated_jobs": sum(r.updated_jobs_count for r in runs),
        "last_discovery_at": latest.started_at.isoformat() if latest else None,
        "latest_run_status": latest.status if latest else None,
        "recent_provider_failures": provider_failures[:10],
    }


def get_applications_monitoring(db: Session, user_id: int, settings: Settings) -> dict[str, Any]:
    attempts = list(
        db.scalars(select(ApplicationAttempt).where(ApplicationAttempt.user_id == user_id)).all()
    )
    agent_cfg = db.scalar(select(AgentSettings).where(AgentSettings.user_id == user_id).limit(1))
    quota = (
        get_daily_limit_status(db, user_id, agent_cfg)
        if agent_cfg is not None
        else None
    )
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=settings.stuck_attempt_timeout_minutes)

    stuck_attempts = 0
    for a in attempts:
        updated = a.updated_at.replace(tzinfo=timezone.utc) if a.updated_at.tzinfo is None else a.updated_at
        if a.state in _INTERMEDIATE_ATTEMPT_STATES and updated < cutoff:
            stuck_attempts += 1

    latest_run = db.scalar(
        select(ApplicationAgentRun)
        .where(ApplicationAgentRun.user_id == user_id)
        .order_by(ApplicationAgentRun.started_at.desc())
        .limit(1)
    )

    return {
        "total_attempts": len(attempts),
        "submitted_count": sum(1 for a in attempts if a.state == "submitted"),
        "failed_count": sum(1 for a in attempts if a.state == "failed"),
        "manual_action_count": sum(1 for a in attempts if a.state == "manual_action_required"),
        "awaiting_input_count": sum(1 for a in attempts if a.state == "awaiting_user_input"),
        "pending_count": sum(1 for a in attempts if a.state in ("queued",) + _INTERMEDIATE_ATTEMPT_STATES),
        "uncertain_timeout_count": sum(1 for a in attempts if a.requires_status_verification),
        "stuck_attempts": stuck_attempts,
        "daily_quota": {
            "daily_limit": quota.daily_limit if quota else 10,
            "submitted_today": quota.submitted_today if quota else 0,
            "reserved_in_flight": quota.reserved_in_flight if quota else 0,
            "remaining": quota.remaining if quota else 10,
        },
        "latest_run": (
            {
                "id": str(latest_run.id),
                "status": latest_run.status,
                "started_at": latest_run.started_at.isoformat(),
                "submitted_count": latest_run.submitted_count,
                "failed_count": latest_run.failed_count,
            }
            if latest_run
            else None
        ),
    }


def get_notification_delivery_monitoring(
    db: Session,
    settings: Settings,
    user_id: int,
) -> dict[str, Any]:
    deliveries = list(
        db.scalars(
            select(NotificationDelivery)
            .where(NotificationDelivery.user_id == user_id)
            .order_by(NotificationDelivery.created_at.desc())
            .limit(200)
        ).all()
    )
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=settings.stuck_notification_timeout_minutes)

    stuck_pending = 0
    recent_errors: list[dict[str, Any]] = []
    counts = {"pending": 0, "sent": 0, "failed": 0, "skipped": 0}
    for d in deliveries:
        counts[d.status] = counts.get(d.status, 0) + 1
        created = d.created_at.replace(tzinfo=timezone.utc) if d.created_at.tzinfo is None else d.created_at
        if d.status == "pending" and created < cutoff:
            stuck_pending += 1
        if d.status == "failed" and d.last_error:
            recent_errors.append(
                {
                    "delivery_id": str(d.id),
                    "channel": d.channel,
                    "error": redact_sensitive_text(d.last_error)[:250],
                    "timestamp": d.updated_at.isoformat(),
                }
            )

    return {
        "counts": counts,
        "stuck_pending_count": stuck_pending,
        "recent_errors": recent_errors[:10],
    }
