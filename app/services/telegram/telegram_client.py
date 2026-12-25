"""Lightweight async client for the official Telegram Bot API."""

import logging
from typing import Any

import httpx

from app.core.logging import redact_sensitive_text

logger = logging.getLogger(__name__)

_MAX_MESSAGE_LENGTH = 4096


class TelegramApiError(Exception):
    """Base error raised when interacting with the Telegram Bot API."""


class TelegramNotConfiguredError(TelegramApiError):
    """Raised when TELEGRAM_BOT_TOKEN is missing."""


class TelegramAuthError(TelegramApiError):
    """Raised when Telegram rejects the bot token (HTTP 401/403)."""


class TelegramRateLimitError(TelegramApiError):
    """Raised when Telegram rate-limits requests (HTTP 429)."""

    def __init__(self, message: str, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class TelegramClient:
    """Async HTTP client wrapping the official Telegram Bot API without logging secrets."""

    def __init__(
        self,
        bot_token: str,
        *,
        base_url: str = "https://api.telegram.org",
        request_timeout: int = 35,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._bot_token = bot_token.strip()
        self._base_url = base_url.strip().rstrip("/") or "https://api.telegram.org"
        self._request_timeout = max(5, request_timeout)
        self._http_client = http_client

    def _build_url(self, method: str) -> str:
        if not self._bot_token:
            raise TelegramNotConfiguredError(
                "TELEGRAM_BOT_TOKEN is not configured in backend/.env."
            )
        safe_method = method.strip().lstrip("/")
        return f"{self._base_url}/bot{self._bot_token}/{safe_method}"

    async def _post(
        self,
        method: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout_seconds: float | None = None,
    ) -> Any:
        url = self._build_url(method)
        effective_timeout = timeout_seconds if timeout_seconds is not None else float(self._request_timeout)

        try:
            if self._http_client is not None:
                response = await self._http_client.post(
                    url,
                    json=payload or {},
                    timeout=effective_timeout,
                )
            else:
                async with httpx.AsyncClient(timeout=effective_timeout) as client:
                    response = await client.post(url, json=payload or {})
        except httpx.TimeoutException as exc:
            raise TelegramApiError(f"Telegram API method '{method}' timed out.") from exc
        except httpx.RequestError as exc:
            logger.warning(
                "Telegram Bot API network error.",
                extra={
                    "event": "telegram.network_error",
                    "method": method,
                    "error_type": type(exc).__name__,
                },
            )
            raise TelegramApiError(
                f"Telegram API network error ({type(exc).__name__})."
            ) from exc

        if response.status_code in (401, 403):
            raise TelegramAuthError(
                f"Telegram Bot API rejected credentials (HTTP {response.status_code})."
            )
        if response.status_code == 429:
            retry_after: int | None = None
            try:
                body = response.json()
                raw_retry = body.get("parameters", {}).get("retry_after")
                if isinstance(raw_retry, (int, float)) and raw_retry >= 0:
                    retry_after = int(raw_retry)
            except Exception:
                retry_after = None
            raise TelegramRateLimitError(
                "Telegram Bot API rate limit exceeded (HTTP 429).",
                retry_after=retry_after,
            )

        try:
            data = response.json()
        except ValueError as exc:
            raise TelegramApiError(
                f"Telegram Bot API returned non-JSON response (HTTP {response.status_code})."
            ) from exc

        if not isinstance(data, dict) or not data.get("ok"):
            desc = ""
            if isinstance(data, dict):
                raw_desc = data.get("description")
                if isinstance(raw_desc, str):
                    desc = redact_sensitive_text(raw_desc)[:200]
            if response.status_code >= 400 or not data.get("ok"):
                error_code = data.get("error_code") if isinstance(data, dict) else response.status_code
                if error_code in (401, 403):
                    raise TelegramAuthError("Telegram Bot API rejected bot authorization.")
                if error_code == 429:
                    retry_after = None
                    params = data.get("parameters") if isinstance(data, dict) else None
                    if isinstance(params, dict) and isinstance(params.get("retry_after"), (int, float)):
                        retry_after = int(params["retry_after"])
                    raise TelegramRateLimitError(
                        "Telegram Bot API rate limit exceeded.",
                        retry_after=retry_after,
                    )
                suffix = f": {desc}" if desc else ""
                raise TelegramApiError(
                    f"Telegram API method '{method}' failed (code {error_code}){suffix}"
                )

        return data.get("result")

    async def get_me(self) -> dict[str, Any]:
        """Verify bot credentials and return basic bot profile metadata."""
        result = await self._post("getMe", timeout_seconds=min(float(self._request_timeout), 15.0))
        return result if isinstance(result, dict) else {}

    async def delete_webhook(self, *, drop_pending_updates: bool = False) -> bool:
        """Ensure webhook mode is disabled before starting local long polling."""
        result = await self._post(
            "deleteWebhook",
            {"drop_pending_updates": drop_pending_updates},
            timeout_seconds=min(float(self._request_timeout), 15.0),
        )
        return bool(result)

    async def get_updates(
        self,
        *,
        offset: int | None = None,
        timeout: int = 25,
        allowed_updates: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Fetch incoming bot updates via official long polling."""
        poll_timeout = max(0, min(int(timeout), 50))
        payload: dict[str, Any] = {
            "timeout": poll_timeout,
            "allowed_updates": allowed_updates or ["message"],
        }
        if offset is not None:
            payload["offset"] = int(offset)

        result = await self._post(
            "getUpdates",
            payload,
            timeout_seconds=float(max(poll_timeout + 10, self._request_timeout)),
        )
        if not isinstance(result, list):
            return []
        return [item for item in result if isinstance(item, dict)]

    async def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        reply_to_message_id: int | None = None,
        disable_web_page_preview: bool = True,
    ) -> dict[str, Any]:
        """Send a plain-text reply message safely truncated to Telegram limits."""
        safe_text = (text or "").strip()
        if not safe_text:
            return {}
        if len(safe_text) > _MAX_MESSAGE_LENGTH:
            safe_text = safe_text[: _MAX_MESSAGE_LENGTH - 3] + "..."

        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": safe_text,
            "disable_web_page_preview": disable_web_page_preview,
        }
        if reply_to_message_id is not None:
            payload["reply_to_message_id"] = reply_to_message_id

        result = await self._post("sendMessage", payload, timeout_seconds=15.0)
        return result if isinstance(result, dict) else {}
