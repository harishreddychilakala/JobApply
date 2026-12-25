"""Background asyncio long-polling worker for single-owner Telegram bot development."""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import logging

from app.core.config import Settings
from app.core.logging import redact_sensitive_text
from app.database.session import db_manager
from app.services.telegram.bot_service import TelegramBotService
from app.services.telegram.telegram_client import (
    TelegramApiError,
    TelegramAuthError,
    TelegramClient,
    TelegramRateLimitError,
)

logger = logging.getLogger(__name__)


@dataclass
class TelegramWorkerSnapshot:
    """Safe, secret-free runtime status snapshot for API reporting."""

    running: bool
    started_at: datetime | None
    last_poll_at: datetime | None
    last_error: str | None
    processed_updates: int
    bot_username: str | None


class TelegramPollingWorker:
    """Runs Telegram getUpdates long polling inside FastAPI lifespan.

    Intended for local single-process development. Never exposes bot tokens or owner IDs.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._started_at: datetime | None = None
        self._last_poll_at: datetime | None = None
        self._last_error: str | None = None
        self._processed_updates: int = 0
        self._bot_username: str | None = None
        self._offset: int | None = None

    def snapshot(self) -> TelegramWorkerSnapshot:
        return TelegramWorkerSnapshot(
            running=self._task is not None and not self._task.done(),
            started_at=self._started_at,
            last_poll_at=self._last_poll_at,
            last_error=self._last_error,
            processed_updates=self._processed_updates,
            bot_username=self._bot_username,
        )

    async def start(self) -> None:
        if self._settings.environment == "test":
            return
        if not self._settings.telegram_polling_enabled:
            logger.info(
                "Telegram polling disabled via configuration.",
                extra={"event": "telegram.polling_disabled"},
            )
            return
        if not self._settings.is_telegram_configured:
            logger.info(
                "Telegram bot not configured; polling worker skipped.",
                extra={
                    "event": "telegram.polling_skipped_unconfigured",
                    "token_configured": bool(self._settings.telegram_bot_token),
                    "owner_configured": self._settings.parsed_telegram_owner_user_id is not None,
                },
            )
            return
        if not self._settings.is_database_configured:
            logger.info(
                "Database not configured; Telegram polling worker skipped.",
                extra={"event": "telegram.polling_skipped_no_db"},
            )
            return

        self._stop_event.clear()
        self._started_at = datetime.now(timezone.utc)
        self._last_error = None
        self._task = asyncio.create_task(self._poll_loop(), name="jobpilot-telegram-poller")
        logger.info("Telegram polling worker started.", extra={"event": "telegram.polling_started"})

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
        logger.info("Telegram polling worker stopped.", extra={"event": "telegram.polling_stopped"})

    async def _poll_loop(self) -> None:
        client = TelegramClient(
            self._settings.telegram_bot_token,
            base_url=self._settings.telegram_api_base_url,
            request_timeout=self._settings.telegram_request_timeout,
        )
        bot_service = TelegramBotService(
            self._settings,
            client,
            session_factory=lambda: db_manager.session_factory(),  # type: ignore[misc]
        )

        # Verify credentials and clear any stale webhook before long polling.
        try:
            me = await client.get_me()
            username = me.get("username")
            if isinstance(username, str) and username.strip():
                self._bot_username = username.strip()
            await client.delete_webhook(drop_pending_updates=False)
        except TelegramAuthError as exc:
            self._last_error = redact_sensitive_text(str(exc))
            logger.error(
                "Telegram bot authentication failed; stopping polling worker.",
                extra={"event": "telegram.auth_failed"},
            )
            return
        except TelegramApiError as exc:
            self._last_error = redact_sensitive_text(str(exc))
            logger.warning(
                "Telegram initial check failed; continuing to poll loop.",
                extra={"event": "telegram.init_warning", "error_type": type(exc).__name__},
            )

        backoff_seconds = 2.0
        while not self._stop_event.is_set():
            try:
                updates = await client.get_updates(
                    offset=self._offset,
                    timeout=self._settings.telegram_poll_timeout,
                    allowed_updates=["message"],
                )
                self._last_poll_at = datetime.now(timezone.utc)
                self._last_error = None
                backoff_seconds = 2.0

                for update in updates:
                    update_id = update.get("update_id")
                    if isinstance(update_id, int):
                        self._offset = update_id + 1
                    try:
                        await bot_service.process_update(update)
                        self._processed_updates += 1
                    except Exception as exc:
                        logger.warning(
                            "Telegram update processing failed.",
                            extra={
                                "event": "telegram.update_error",
                                "error_type": type(exc).__name__,
                            },
                        )

            except asyncio.CancelledError:
                break
            except TelegramAuthError as exc:
                self._last_error = redact_sensitive_text(str(exc))
                logger.error(
                    "Telegram authentication rejected during polling; stopping worker.",
                    extra={"event": "telegram.auth_failed"},
                )
                break
            except TelegramRateLimitError as exc:
                self._last_error = redact_sensitive_text(str(exc))
                sleep_for = float(exc.retry_after) if exc.retry_after is not None else backoff_seconds
                await asyncio.sleep(min(max(sleep_for, 1.0), 60.0))
                backoff_seconds = min(backoff_seconds * 2, 60.0)
            except TelegramApiError as exc:
                self._last_error = redact_sensitive_text(str(exc))
                logger.warning(
                    "Telegram poll error; backing off.",
                    extra={"event": "telegram.poll_error", "error_type": type(exc).__name__},
                )
                await asyncio.sleep(backoff_seconds)
                backoff_seconds = min(backoff_seconds * 2, 60.0)
            except Exception as exc:
                self._last_error = redact_sensitive_text(f"Unexpected error: {type(exc).__name__}")
                logger.warning(
                    "Unexpected Telegram polling error; backing off.",
                    extra={"event": "telegram.poll_unexpected_error", "error_type": type(exc).__name__},
                )
                await asyncio.sleep(backoff_seconds)
                backoff_seconds = min(backoff_seconds * 2, 60.0)
