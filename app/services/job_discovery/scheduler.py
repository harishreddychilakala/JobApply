"""Lightweight asyncio discovery scheduler compatible with single-process FastAPI."""

import asyncio
from datetime import datetime, timedelta, timezone
import logging

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.database.session import db_manager
from app.models.agent_settings import AgentSettings
from app.models.job import DiscoveryRun
from app.models.user import User
from app.services.job_discovery.discovery_service import (
    build_provider_registry,
    build_search_params_from_user,
    run_discovery,
)

logger = logging.getLogger(__name__)

_CHECK_INTERVAL_SECONDS = 60


def is_discovery_due(
    db: Session,
    user_id: int,
    agent_settings: AgentSettings,
    now: datetime | None = None,
) -> bool:
    """Return True when scheduled discovery is enabled and the configured interval has elapsed."""
    if not agent_settings.discovery_schedule_enabled:
        return False

    current_time = now or datetime.now(timezone.utc)
    interval_hours = max(1, agent_settings.search_frequency_hours or 6)
    last_run = db.scalar(
        select(DiscoveryRun)
        .where(DiscoveryRun.user_id == user_id)
        .order_by(DiscoveryRun.started_at.desc())
        .limit(1)
    )
    if last_run is None:
        return True

    last_started = last_run.started_at
    if last_started.tzinfo is None:
        last_started = last_started.replace(tzinfo=timezone.utc)
    return (current_time - last_started) >= timedelta(hours=interval_hours)


def compute_next_scheduled_run(
    db: Session,
    user_id: int,
    settings: Settings,
) -> tuple[bool, int, datetime | None]:
    """Return (schedule_enabled, interval_hours, next_scheduled_at)."""
    agent_cfg = db.scalar(select(AgentSettings).where(AgentSettings.user_id == user_id).limit(1))
    interval_hours = max(1, (agent_cfg.search_frequency_hours if agent_cfg else 6) or 6)
    enabled = bool(
        settings.discovery_scheduler_enabled
        and agent_cfg is not None
        and agent_cfg.discovery_schedule_enabled
    )
    if not enabled:
        return False, interval_hours, None

    last_run = db.scalar(
        select(DiscoveryRun)
        .where(DiscoveryRun.user_id == user_id)
        .order_by(DiscoveryRun.started_at.desc())
        .limit(1)
    )
    now = datetime.now(timezone.utc)
    if last_run is None:
        return True, interval_hours, now
    last_started = last_run.started_at
    if last_started.tzinfo is None:
        last_started = last_started.replace(tzinfo=timezone.utc)
    next_time = max(now, last_started + timedelta(hours=interval_hours))
    return True, interval_hours, next_time


def _run_scheduled_tick(settings: Settings) -> None:
    if db_manager.session_factory is None:
        return
    with db_manager.session_factory() as db:
        owner = db.scalar(select(User).where(User.is_active.is_(True)).limit(1))
        if owner is None:
            return
        agent_cfg = db.scalar(
            select(AgentSettings).where(AgentSettings.user_id == owner.id).limit(1)
        )
        if agent_cfg is None or not is_discovery_due(db, owner.id, agent_cfg):
            return

        providers = build_provider_registry(settings)
        if not any(p.is_configured() for p in providers):
            return

        search_params = build_search_params_from_user(db, owner.id, settings)
        try:
            run_discovery(
                db,
                owner.id,
                providers,
                search_params,
                trigger_type="scheduled",
            )
        except HTTPException as exc:
            # Skip silently on 409 overlap lock.
            if exc.status_code != 409:
                logger.warning(
                    "Scheduled job discovery skipped.",
                    extra={"event": "jobs.scheduler_http_error", "status_code": exc.status_code},
                )


class DiscoveryScheduler:
    """Runs periodic discovery checks inside FastAPI lifespan without external brokers.

    Note: Intended for single-process personal deployments. Multi-worker deployments
    rely on PostgreSQL advisory locks inside run_discovery() to avoid overlapping runs.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    async def start(self) -> None:
        if not self._settings.discovery_scheduler_enabled or self._settings.environment == "test":
            return
        if not self._settings.is_database_configured:
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._loop(), name="jobpilot-discovery-scheduler")
        logger.info("Job discovery scheduler started.", extra={"event": "jobs.scheduler_started"})

    async def stop(self) -> None:
        if self._task is None:
            return
        self._stop_event.set()
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        self._task = None
        logger.info("Job discovery scheduler stopped.", extra={"event": "jobs.scheduler_stopped"})

    async def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.sleep(_CHECK_INTERVAL_SECONDS)
                if self._stop_event.is_set():
                    break
                await asyncio.to_thread(_run_scheduled_tick, self._settings)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning(
                    "Job discovery scheduler tick failed.",
                    extra={"event": "jobs.scheduler_tick_error", "error_type": type(exc).__name__},
                )
