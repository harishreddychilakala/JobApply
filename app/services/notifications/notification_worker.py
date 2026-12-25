"""Background asyncio worker delivering queued Telegram notifications and updating heartbeats."""

import asyncio
from datetime import datetime, timezone
import logging

from app.core.config import Settings
from app.core.logging import redact_sensitive_text
from app.database.session import db_manager
from app.services.monitoring.monitoring_service import record_worker_heartbeat
from app.services.notifications.notification_service import deliver_pending_telegram_notifications

logger = logging.getLogger(__name__)


class NotificationDeliveryWorker:
    """Delivers queued Telegram notifications inside FastAPI lifespan safely."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._last_success_at: datetime | None = None
        self._last_failure_at: datetime | None = None
        self._last_error: str | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def snapshot(self) -> dict:
        return {
            "enabled": bool(
                self._settings.notifications_enabled and self._settings.notification_worker_enabled
            ),
            "running": self.running,
            "last_success_at": self._last_success_at,
            "last_failure_at": self._last_failure_at,
            "last_error": self._last_error,
        }

    async def start(self) -> None:
        if self._settings.environment == "test":
            return
        if not (self._settings.notifications_enabled and self._settings.notification_worker_enabled):
            logger.info(
                "Notification delivery worker disabled via configuration.",
                extra={"event": "notifications.worker_disabled"},
            )
            return
        if not self._settings.is_database_configured:
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._loop(), name="jobpilot-notification-worker")
        logger.info("Notification delivery worker started.", extra={"event": "notifications.worker_started"})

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
        logger.info("Notification delivery worker stopped.", extra={"event": "notifications.worker_stopped"})

    async def _loop(self) -> None:
        interval = max(5, int(self._settings.notification_poll_interval_seconds))
        while not self._stop_event.is_set():
            try:
                if db_manager.session_factory is not None:
                    with db_manager.session_factory() as db:
                        await deliver_pending_telegram_notifications(db, self._settings)
                        self._last_success_at = datetime.now(timezone.utc)
                        self._last_error = None
                        record_worker_heartbeat(
                            db,
                            "notification_worker",
                            enabled=True,
                            status="running",
                            current_task="deliver_telegram_queue",
                            success=True,
                        )
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self._last_failure_at = datetime.now(timezone.utc)
                self._last_error = redact_sensitive_text(f"{type(exc).__name__}")
                logger.warning(
                    "Notification delivery worker tick failed.",
                    extra={"event": "notifications.worker_error", "error_type": type(exc).__name__},
                )
            await asyncio.sleep(interval)
