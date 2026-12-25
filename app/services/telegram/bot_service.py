"""Single-owner Telegram bot handler for commands and forwarded job ingestion."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
import logging
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.job import Job
from app.models.user import User
from app.services.job_discovery.base_provider import NormalizedJobData
from app.services.job_discovery.deduplication_service import upsert_discovered_jobs
from app.services.job_discovery.discovery_service import build_provider_registry
from app.services.job_discovery.normalization_service import (
    infer_experience_level,
    normalize_employment_type,
    normalize_workplace_type,
    sanitize_description,
    validate_external_url,
)
from app.services.telegram.job_extractor import (
    TelegramAiNotConfiguredError,
    TelegramExtractedJob,
    TelegramJobExtractionError,
    TelegramJobExtractor,
    extract_urls_from_message,
)
from app.services.telegram.telegram_client import TelegramApiError, TelegramClient

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TelegramProcessResult:
    """Outcome summary returned after handling one Telegram update."""

    status: str  # "command" | "saved_new" | "updated_duplicate" | "not_a_job" | "unauthorized" | "ignored" | "error"
    reply_sent: bool = False
    reply_text: str | None = None
    command: str | None = None
    job_title: str | None = None
    company_name: str | None = None


def _extract_command(text: str) -> str | None:
    stripped = (text or "").strip()
    if not stripped.startswith("/"):
        return None
    token = stripped.split(maxsplit=1)[0].lower()
    # Strip optional "@bot_username" suffix.
    return token.split("@", maxsplit=1)[0]


def _extract_forward_metadata(message: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """Capture safe forwarding provenance and optional stable source message ID."""
    meta: dict[str, Any] = {}
    source_id: str | None = None

    forward_origin = message.get("forward_origin")
    if isinstance(forward_origin, dict):
        origin_type = forward_origin.get("type")
        meta["forward_origin_type"] = origin_type
        origin_date = forward_origin.get("date")
        if isinstance(origin_date, (int, float)):
            meta["forward_date"] = int(origin_date)
        chat = forward_origin.get("chat")
        if isinstance(chat, dict):
            chat_id = chat.get("id")
            msg_id = forward_origin.get("message_id")
            title = chat.get("title")
            username = chat.get("username")
            if isinstance(title, str) and title.strip():
                meta["forward_chat_title"] = title.strip()[:120]
            if isinstance(username, str) and username.strip():
                meta["forward_chat_username"] = username.strip()[:80]
            if chat_id is not None and msg_id is not None:
                source_id = f"fwd:{chat_id}:{msg_id}"
        sender_name = forward_origin.get("sender_user_name")
        if isinstance(sender_name, str) and sender_name.strip():
            meta["forward_sender_name"] = sender_name.strip()[:120]
    else:
        legacy_chat = message.get("forward_from_chat")
        if isinstance(legacy_chat, dict):
            chat_id = legacy_chat.get("id")
            msg_id = message.get("forward_from_message_id")
            title = legacy_chat.get("title")
            if isinstance(title, str) and title.strip():
                meta["forward_chat_title"] = title.strip()[:120]
            if chat_id is not None and msg_id is not None:
                source_id = f"fwd:{chat_id}:{msg_id}"

    return meta, source_id


def _normalize_extracted_job(
    extracted: TelegramExtractedJob,
    *,
    message: dict[str, Any],
    raw_text: str,
    extracted_urls: list[str],
    model_name: str,
) -> NormalizedJobData:
    chat_id = (message.get("chat") or {}).get("id")
    message_id = message.get("message_id")
    forward_meta, forward_source_id = _extract_forward_metadata(message)

    source_job_id = forward_source_id or f"{chat_id}:{message_id}"
    title = (extracted.title or "").strip()[:300]
    company_name = (extracted.company_name or "Unknown").strip()[:255] or "Unknown"

    employment_type = normalize_employment_type(extracted.employment_type, title=title)
    workplace_type = normalize_workplace_type(
        extracted.workplace_type,
        location=extracted.location,
        title=title,
    )
    experience_level = (
        extracted.experience_level.strip().lower()[:60]
        if isinstance(extracted.experience_level, str) and extracted.experience_level.strip()
        else infer_experience_level(title)
    )

    candidate_app_url = validate_external_url(extracted.application_url)
    if candidate_app_url is None and extracted_urls:
        candidate_app_url = validate_external_url(extracted_urls[0])

    safe_company_url = validate_external_url(extracted.company_url)
    description = sanitize_description(extracted.description or raw_text)

    posted_at: datetime | None = None
    msg_date = forward_meta.get("forward_date") or message.get("date")
    if isinstance(msg_date, (int, float)):
        try:
            posted_at = datetime.fromtimestamp(float(msg_date), tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            posted_at = None

    raw_data: dict[str, Any] = {
        "telegram_chat_id": chat_id,
        "telegram_message_id": message_id,
        "extraction_model": model_name,
        "extracted_url_count": len(extracted_urls),
    }
    raw_data.update(forward_meta)

    salary_min = extracted.salary_min
    salary_max = extracted.salary_max
    if salary_min is not None and salary_max is not None and salary_min > salary_max:
        salary_min, salary_max = salary_max, salary_min

    return NormalizedJobData(
        source="telegram",
        source_job_id=source_job_id,
        title=title,
        company_name=company_name,
        description=description,
        location=extracted.location.strip()[:300] if extracted.location else None,
        country=extracted.country.strip()[:100] if extracted.country else None,
        employment_type=employment_type,
        experience_level=experience_level,
        salary_min=salary_min,
        salary_max=salary_max,
        salary_currency=(extracted.salary_currency.strip().upper()[:10] if extracted.salary_currency else None),
        workplace_type=workplace_type,
        application_url=candidate_app_url,
        company_url=safe_company_url,
        posted_at=posted_at,
        raw_data=raw_data,
    )


def _format_job_reply(normalized: NormalizedJobData, *, is_new: bool) -> str:
    heading = "Saved new job to JobPilot AI" if is_new else "Already in JobPilot AI (updated)"
    lines = [
        heading,
        f"Title: {normalized.title}",
        f"Company: {normalized.company_name}",
    ]
    if normalized.location:
        lines.append(f"Location: {normalized.location}")
    if normalized.workplace_type and normalized.workplace_type != "unknown":
        lines.append(f"Workplace: {normalized.workplace_type.title()}")
    if normalized.employment_type:
        lines.append(f"Type: {normalized.employment_type.replace('_', ' ').title()}")
    if normalized.application_url:
        lines.append(f"Link: {normalized.application_url}")
    return "\n".join(lines)


class TelegramBotService:
    """Processes single-owner Telegram updates safely without exposing secrets."""

    def __init__(
        self,
        settings: Settings,
        client: TelegramClient,
        *,
        job_extractor: TelegramJobExtractor | None = None,
        session_factory: Callable[[], Session] | None = None,
    ) -> None:
        self._settings = settings
        self._client = client
        self._extractor = job_extractor or TelegramJobExtractor(settings)
        self._session_factory = session_factory

    def _is_authorized_owner(self, message: dict[str, Any]) -> bool:
        expected_owner_id = self._settings.parsed_telegram_owner_user_id
        if expected_owner_id is None:
            return False
        sender = message.get("from")
        if not isinstance(sender, dict):
            return False
        if sender.get("is_bot") is True:
            return False
        sender_id = sender.get("id")
        return isinstance(sender_id, int) and sender_id == expected_owner_id

    async def _send_reply(
        self,
        chat_id: int,
        text: str,
        reply_to_message_id: int | None = None,
    ) -> bool:
        try:
            await self._client.send_message(
                chat_id,
                text,
                reply_to_message_id=reply_to_message_id,
            )
            return True
        except TelegramApiError as exc:
            logger.warning(
                "Failed to send Telegram reply.",
                extra={"event": "telegram.reply_failed", "error_type": type(exc).__name__},
            )
            return False

    def _get_owner_status_text(self) -> str:
        db_status = "not configured"
        total_jobs = 0
        telegram_jobs = 0

        if self._session_factory is not None:
            try:
                with self._session_factory() as db:
                    owner = db.scalar(select(User).where(User.is_active.is_(True)).limit(1))
                    if owner is not None:
                        db_status = "connected"
                        total_jobs = int(
                            db.scalar(select(func.count(Job.id)).where(Job.user_id == owner.id)) or 0
                        )
                        telegram_jobs = int(
                            db.scalar(
                                select(func.count(Job.id)).where(
                                    Job.user_id == owner.id,
                                    Job.source == "telegram",
                                )
                            )
                            or 0
                        )
                    else:
                        db_status = "connected (owner account not initialized)"
            except Exception as exc:
                logger.warning(
                    "Telegram /status database query failed.",
                    extra={"event": "telegram.status_db_error", "error_type": type(exc).__name__},
                )
                db_status = "unavailable"

        providers = build_provider_registry(self._settings)
        configured_providers = sum(1 for p in providers if p.is_configured())
        gemini_status = "configured" if self._settings.is_gemini_configured else "not configured"

        return "\n".join(
            [
                "JobPilot AI Status",
                f"Mode: Local long polling",
                f"Database: {db_status}",
                f"Gemini AI: {gemini_status}",
                f"Discovery providers configured: {configured_providers}/{len(providers)}",
                f"Stored jobs: {total_jobs}",
                f"Jobs from Telegram: {telegram_jobs}",
            ]
        )

    def _persist_normalized_job(self, normalized: NormalizedJobData) -> tuple[int, int]:
        if self._session_factory is None:
            raise RuntimeError("Database session factory is not available.")
        with self._session_factory() as db:
            owner = db.scalar(select(User).where(User.is_active.is_(True)).limit(1))
            if owner is None:
                raise RuntimeError("JobPilot AI owner account has not been initialized yet.")
            return upsert_discovered_jobs(db, owner.id, [normalized])

    async def process_update(self, update: dict[str, Any]) -> TelegramProcessResult:
        """Process a single Telegram Bot API update dict."""
        message = update.get("message")
        if not isinstance(message, dict):
            return TelegramProcessResult(status="ignored")

        chat = message.get("chat")
        chat_id = chat.get("id") if isinstance(chat, dict) else None
        message_id = message.get("message_id")
        if not isinstance(chat_id, int):
            return TelegramProcessResult(status="ignored")

        if not self._is_authorized_owner(message):
            logger.warning(
                "Rejected unauthorized Telegram update.",
                extra={"event": "telegram.unauthorized_sender"},
            )
            return TelegramProcessResult(status="unauthorized")

        raw_text = (message.get("text") or message.get("caption") or "").strip()
        if not raw_text:
            reply = "Please send or forward a text job posting so I can extract and save it."
            sent = await self._send_reply(chat_id, reply, message_id)
            return TelegramProcessResult(status="not_a_job", reply_sent=sent, reply_text=reply)

        command = _extract_command(raw_text)
        if command is not None:
            return await self._handle_command(command, chat_id, message_id)

        return await self._handle_job_message(message, raw_text, chat_id, message_id)

    async def _handle_command(
        self,
        command: str,
        chat_id: int,
        message_id: int | None,
    ) -> TelegramProcessResult:
        if command == "/start":
            reply = (
                "Welcome to JobPilot AI Bot.\n\n"
                "Forward or paste any job posting here and I will extract its details with Gemini, "
                "normalize and deduplicate it, and save it to your JobPilot AI database.\n\n"
                "Commands:\n"
                "/start - Welcome message\n"
                "/help - Usage instructions\n"
                "/status - System and job count status"
            )
        elif command == "/help":
            reply = (
                "JobPilot AI Bot Help\n\n"
                "- Forward a job post from any channel or chat to save it.\n"
                "- Or paste a job description / link directly.\n"
                "- Duplicates across Telegram and job providers are merged automatically.\n\n"
                "Commands:\n"
                "/start - Show introduction\n"
                "/help - Show this help message\n"
                "/status - Check database, Gemini, and job counts"
            )
        elif command == "/status":
            reply = await asyncio.to_thread(self._get_owner_status_text)
        else:
            reply = f"Unknown command {command}. Use /help to see available commands."

        sent = await self._send_reply(chat_id, reply, message_id)
        return TelegramProcessResult(
            status="command",
            reply_sent=sent,
            reply_text=reply,
            command=command,
        )

    async def _handle_job_message(
        self,
        message: dict[str, Any],
        raw_text: str,
        chat_id: int,
        message_id: int | None,
    ) -> TelegramProcessResult:
        extracted_urls = extract_urls_from_message(message)

        try:
            extracted = await asyncio.to_thread(
                self._extractor.extract_job,
                raw_text,
                extracted_urls=extracted_urls,
            )
        except TelegramAiNotConfiguredError:
            reply = "Gemini AI is not configured on the backend, so job extraction is currently unavailable."
            sent = await self._send_reply(chat_id, reply, message_id)
            return TelegramProcessResult(status="error", reply_sent=sent, reply_text=reply)
        except TelegramJobExtractionError as exc:
            reply = str(exc)
            sent = await self._send_reply(chat_id, reply, message_id)
            return TelegramProcessResult(status="error", reply_sent=sent, reply_text=reply)

        if not extracted.is_job_posting or not (extracted.title or "").strip():
            reply = (
                "This message does not look like a specific job posting, so nothing was saved.\n"
                "Forward a job description or use /help for tips."
            )
            sent = await self._send_reply(chat_id, reply, message_id)
            return TelegramProcessResult(status="not_a_job", reply_sent=sent, reply_text=reply)

        normalized = _normalize_extracted_job(
            extracted,
            message=message,
            raw_text=raw_text,
            extracted_urls=extracted_urls,
            model_name=self._extractor.model_name,
        )

        try:
            new_count, updated_count = await asyncio.to_thread(
                self._persist_normalized_job,
                normalized,
            )
        except RuntimeError as exc:
            reply = str(exc)
            sent = await self._send_reply(chat_id, reply, message_id)
            return TelegramProcessResult(status="error", reply_sent=sent, reply_text=reply)
        except Exception as exc:
            logger.warning(
                "Failed to persist Telegram job into database.",
                extra={"event": "telegram.persist_error", "error_type": type(exc).__name__},
            )
            reply = "Could not save this job to the database right now. Please try again later."
            sent = await self._send_reply(chat_id, reply, message_id)
            return TelegramProcessResult(status="error", reply_sent=sent, reply_text=reply)

        is_new = new_count > 0
        status_label = "saved_new" if is_new else "updated_duplicate"
        reply = _format_job_reply(normalized, is_new=is_new)
        sent = await self._send_reply(chat_id, reply, message_id)

        logger.info(
            "Processed Telegram job message.",
            extra={
                "event": "telegram.job_processed",
                "result_status": status_label,
                "new_count": new_count,
                "updated_count": updated_count,
            },
        )
        return TelegramProcessResult(
            status=status_label,
            reply_sent=sent,
            reply_text=reply,
            job_title=normalized.title,
            company_name=normalized.company_name,
        )
