"""Centralized notification service with DB-backed queue, preferences, dedup, and Telegram delivery."""

import asyncio
from datetime import datetime, timedelta, timezone
import logging
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.logging import redact_sensitive_text
from app.models.notification import (
    Notification,
    NotificationDelivery,
    NotificationPreference,
)
from app.services.telegram.telegram_client import (
    TelegramApiError,
    TelegramAuthError,
    TelegramClient,
    TelegramRateLimitError,
)

logger = logging.getLogger(__name__)

_DELIVERY_LOCK = asyncio.Lock()

EVENT_CATEGORY_MAP: dict[str, str] = {
    "new_matching_job": "job",
    "high_quality_match": "job",
    "resume_tailoring_completed": "application",
    "application_ready_for_review": "application",
    "application_manual_action_required": "application",
    "application_submitted": "application",
    "application_submission_failed": "failure_security",
    "application_status_verification_required": "failure_security",
    "daily_limit_reached": "application",
    "job_discovery_failed": "failure_security",
    "telegram_ingestion_failed": "failure_security",
    "worker_execution_failed": "failure_security",
    "security_auth_event": "failure_security",
}


def _sanitize_text(raw: str, max_len: int) -> str:
    cleaned = redact_sensitive_text((raw or "").strip())
    return cleaned[:max_len]


def get_or_create_notification_preferences(
    db: Session,
    user_id: int,
) -> NotificationPreference:
    prefs = db.scalar(
        select(NotificationPreference).where(NotificationPreference.user_id == user_id).limit(1)
    )
    if prefs is None:
        prefs = NotificationPreference(
            user_id=user_id,
            in_app_enabled=True,
            telegram_enabled=True,
            new_job_alerts=True,
            application_alerts=True,
            failure_security_alerts=True,
            min_match_score_alert=75.0,
        )
        db.add(prefs)
        db.commit()
        db.refresh(prefs)
    return prefs


def is_event_enabled(
    prefs: NotificationPreference,
    event_type: str,
    *,
    match_score: float | None = None,
) -> bool:
    category = EVENT_CATEGORY_MAP.get(event_type, "application")
    if category == "job":
        if not prefs.new_job_alerts:
            return False
        if match_score is not None and match_score < float(prefs.min_match_score_alert):
            return False
        return True
    if category == "failure_security":
        return bool(prefs.failure_security_alerts)
    return bool(prefs.application_alerts)


def create_notification(
    db: Session,
    user_id: int,
    settings: Settings,
    *,
    event_type: str,
    title: str,
    message: str,
    severity: str = "info",
    related_job_id: UUID | None = None,
    related_application_id: UUID | None = None,
    dedup_key: str | None = None,
    match_score: float | None = None,
    metadata: dict[str, Any] | None = None,
    safe_telegram_link: str | None = None,
) -> Notification | None:
    """Persist a notification and enqueue per-channel delivery rows safely.

    Never raises to break core application execution. Enforces preferences and dedup_key.
    """
    if not settings.notifications_enabled:
        return None

    try:
        prefs = get_or_create_notification_preferences(db, user_id)
        if not is_event_enabled(prefs, event_type, match_score=match_score):
            return None

        clean_dedup = dedup_key.strip()[:128] if dedup_key else None
        if clean_dedup:
            existing = db.scalar(
                select(Notification)
                .where(Notification.user_id == user_id, Notification.dedup_key == clean_dedup)
                .limit(1)
            )
            if existing is not None:
                return existing

        safe_severity = severity if severity in {"info", "success", "warning", "error", "critical"} else "info"
        safe_meta = dict(metadata or {})
        if safe_telegram_link and safe_telegram_link.lower().startswith(("http://", "https://")):
            safe_meta["external_url"] = safe_telegram_link[:500]

        notif = Notification(
            user_id=user_id,
            event_type=event_type[:60],
            title=_sanitize_text(title, 250),
            message=_sanitize_text(message, 2000),
            severity=safe_severity,
            related_job_id=related_job_id,
            related_application_id=related_application_id,
            dedup_key=clean_dedup,
            metadata_json=safe_meta,
        )
        db.add(notif)
        db.flush()

        now = datetime.now(timezone.utc)
        # In-app delivery row.
        if prefs.in_app_enabled:
            db.add(
                NotificationDelivery(
                    notification_id=notif.id,
                    user_id=user_id,
                    channel="in_app",
                    status="sent",
                    attempt_count=1,
                    max_attempts=1,
                    sent_at=now,
                )
            )
        else:
            db.add(
                NotificationDelivery(
                    notification_id=notif.id,
                    user_id=user_id,
                    channel="in_app",
                    status="skipped",
                    attempt_count=0,
                    max_attempts=1,
                    last_error="In-app notifications disabled by owner preference.",
                )
            )

        # Telegram delivery row (never crashes if Telegram is unconfigured).
        if not prefs.telegram_enabled:
            tg_status = "skipped"
            tg_err = "Telegram notifications disabled by owner preference."
        elif not settings.is_telegram_configured:
            tg_status = "skipped"
            tg_err = "Telegram bot is not configured."
        else:
            tg_status = "pending"
            tg_err = None

        db.add(
            NotificationDelivery(
                notification_id=notif.id,
                user_id=user_id,
                channel="telegram",
                status=tg_status,
                attempt_count=0,
                max_attempts=max(1, int(settings.notification_max_retries)),
                last_error=tg_err,
                next_retry_at=now if tg_status == "pending" else None,
            )
        )
        db.commit()
        db.refresh(notif)
        return notif
    except IntegrityError:
        db.rollback()
        return None
    except Exception as exc:
        db.rollback()
        logger.warning(
            "Notification creation failed safely without impacting caller.",
            extra={"event": "notifications.create_failed", "error_type": type(exc).__name__},
        )
        return None


def _format_telegram_message(notif: Notification) -> str:
    """Format concise, secret-free Telegram alert (never sends resume bodies or answers)."""
    icon = {
        "success": "[OK]",
        "warning": "[WARN]",
        "error": "[ERROR]",
        "critical": "[CRITICAL]",
    }.get(notif.severity, "[INFO]")
    lines = [
        f"{icon} JobPilot AI — {notif.title}",
        notif.message[:800],
    ]
    ext_url = (notif.metadata_json or {}).get("external_url")
    if isinstance(ext_url, str) and ext_url.lower().startswith(("http://", "https://")):
        lines.append(f"Link: {ext_url}")
    return "\n".join(lines)


async def deliver_pending_telegram_notifications(
    db: Session,
    settings: Settings,
    *,
    telegram_client: TelegramClient | None = None,
    batch_size: int = 20,
) -> dict[str, int]:
    """Process pending owner-only Telegram deliveries with bounded retries and safe backoff."""
    stats = {"processed": 0, "sent": 0, "failed": 0, "retried": 0, "skipped": 0}
    if not settings.is_telegram_configured or settings.parsed_telegram_owner_user_id is None:
        return stats

    owner_tg_id = settings.parsed_telegram_owner_user_id
    client = telegram_client or TelegramClient(
        settings.telegram_bot_token,
        base_url=settings.telegram_api_base_url,
        request_timeout=min(settings.telegram_request_timeout, 20),
    )

    async with _DELIVERY_LOCK:
        now = datetime.now(timezone.utc)
        pending = list(
            db.scalars(
                select(NotificationDelivery)
                .where(
                    NotificationDelivery.channel == "telegram",
                    NotificationDelivery.status == "pending",
                    (
                        NotificationDelivery.next_retry_at.is_(None)
                        | (NotificationDelivery.next_retry_at <= now)
                    ),
                )
                .order_by(NotificationDelivery.created_at.asc())
                .limit(batch_size)
            ).all()
        )

        for delivery in pending:
            stats["processed"] += 1
            notif = db.scalar(
                select(Notification).where(Notification.id == delivery.notification_id).limit(1)
            )
            if notif is None:
                delivery.status = "skipped"
                delivery.last_error = "Parent notification no longer exists."
                stats["skipped"] += 1
                db.commit()
                continue

            prefs = get_or_create_notification_preferences(db, delivery.user_id)
            if not prefs.telegram_enabled:
                delivery.status = "skipped"
                delivery.last_error = "Telegram notifications disabled by owner."
                stats["skipped"] += 1
                db.commit()
                continue

            delivery.attempt_count += 1
            text = _format_telegram_message(notif)

            try:
                await client.send_message(owner_tg_id, text)
                delivery.status = "sent"
                delivery.sent_at = datetime.now(timezone.utc)
                delivery.last_error = None
                delivery.next_retry_at = None
                stats["sent"] += 1
            except TelegramAuthError as exc:
                delivery.status = "failed"
                delivery.last_error = redact_sensitive_text(str(exc))[:500]
                delivery.next_retry_at = None
                stats["failed"] += 1
            except (TelegramRateLimitError, TelegramApiError, Exception) as exc:
                safe_err = redact_sensitive_text(str(exc))[:500]
                delivery.last_error = safe_err
                if delivery.attempt_count >= delivery.max_attempts:
                    delivery.status = "failed"
                    delivery.next_retry_at = None
                    stats["failed"] += 1
                else:
                    delay_seconds = (
                        int(exc.retry_after)
                        if isinstance(exc, TelegramRateLimitError) and exc.retry_after
                        else min(30 * (2 ** (delivery.attempt_count - 1)), 600)
                    )
                    delivery.next_retry_at = datetime.now(timezone.utc) + timedelta(seconds=delay_seconds)
                    stats["retried"] += 1

            db.commit()

    return stats


def get_unread_count(db: Session, user_id: int) -> int:
    return int(
        db.scalar(
            select(func.count(Notification.id)).where(
                Notification.user_id == user_id,
                Notification.is_read.is_(False),
            )
        )
        or 0
    )


def mark_notification_read(db: Session, user_id: int, notification_id: UUID) -> Notification | None:
    notif = db.scalar(
        select(Notification)
        .where(Notification.id == notification_id, Notification.user_id == user_id)
        .limit(1)
    )
    if notif is None:
        return None
    if not notif.is_read:
        notif.is_read = True
        notif.read_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(notif)
    return notif


def mark_all_notifications_read(db: Session, user_id: int) -> int:
    unread = list(
        db.scalars(
            select(Notification).where(
                Notification.user_id == user_id,
                Notification.is_read.is_(False),
            )
        ).all()
    )
    now = datetime.now(timezone.utc)
    for item in unread:
        item.is_read = True
        item.read_at = now
    db.commit()
    return len(unread)
