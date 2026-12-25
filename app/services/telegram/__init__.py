"""Telegram Bot API integration package for JobPilot AI."""

from app.services.telegram.bot_service import TelegramBotService, TelegramProcessResult
from app.services.telegram.job_extractor import (
    TelegramAiNotConfiguredError,
    TelegramExtractedJob,
    TelegramJobExtractionError,
    TelegramJobExtractor,
)
from app.services.telegram.polling_worker import TelegramPollingWorker
from app.services.telegram.telegram_client import (
    TelegramApiError,
    TelegramAuthError,
    TelegramClient,
    TelegramNotConfiguredError,
    TelegramRateLimitError,
)

__all__ = [
    "TelegramAiNotConfiguredError",
    "TelegramApiError",
    "TelegramAuthError",
    "TelegramBotService",
    "TelegramClient",
    "TelegramExtractedJob",
    "TelegramJobExtractionError",
    "TelegramJobExtractor",
    "TelegramNotConfiguredError",
    "TelegramPollingWorker",
    "TelegramProcessResult",
    "TelegramRateLimitError",
]
