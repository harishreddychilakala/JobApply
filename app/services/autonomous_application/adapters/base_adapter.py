"""Base interface and DTOs for authorized ATS application submission adapters."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

import httpx


class SubmissionError(Exception):
    """Raised when an authorized submission fails deterministically."""


class SubmissionAuthError(SubmissionError):
    """Raised when an employer-authorized API key or OAuth token is rejected."""


class SubmissionTimeoutError(SubmissionError):
    """Raised when submission times out with an UNCERTAIN outcome (blocks blind retries!)."""


@dataclass(frozen=True)
class AdapterCapability:
    """Honest disclosure of whether automated submission is permitted & configured."""

    source: str
    display_name: str
    authorized: bool
    submission_mode: str  # "authorized_api" | "manual_only"
    auth_requirement: str
    notes: str


@dataclass(frozen=True)
class ApplicationFormQuestion:
    """Structured question fetched from an authorized ATS form definition."""

    question_key: str
    question_text: str
    category: str = "other"
    is_required: bool = True
    is_sensitive: bool = False
    options: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class SubmissionPayload:
    """Verified, idempotent application submission package."""

    idempotency_key: str
    source_job_id: str | None
    application_url: str | None
    candidate_name: str
    candidate_email: str
    candidate_phone: str | None
    answers: dict[str, str]
    resume_filename: str | None = None
    resume_pdf_bytes: bytes | None = None
    linkedin_url: str | None = None
    github_url: str | None = None
    portfolio_url: str | None = None
    raw_job_data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SubmissionResult:
    """Confirmed outcome returned by an authorized application adapter."""

    submitted: bool
    confirmation_id: str | None = None
    status_message: str = ""
    raw_response: dict[str, Any] = field(default_factory=dict)


class BaseApplicationAdapter(ABC):
    """Provider-independent contract for permitted application submission integrations."""

    source_name: str = ""
    display_name: str = ""

    def __init__(
        self,
        *,
        timeout_seconds: int = 30,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._timeout_seconds = max(5, timeout_seconds)
        self._http_client = http_client

    @abstractmethod
    def is_authorized(self) -> bool:
        """Return True ONLY when an employer-issued write credential is configured."""

    @abstractmethod
    def get_capability(self) -> AdapterCapability:
        """Return honest authorization metadata without exposing secrets."""

    def fetch_questions(self, source_job_id: str | None, raw_job_data: dict[str, Any]) -> list[ApplicationFormQuestion]:
        """Return employer form questions when available via permitted API."""
        return []

    @abstractmethod
    def submit_application(self, payload: SubmissionPayload) -> SubmissionResult:
        """Submit via authorized API ONLY. Never scrape forms or bypass anti-bot controls."""

    def _client_context(self):
        if self._http_client is not None:
            return _BorrowedClient(self._http_client)
        return httpx.Client(timeout=self._timeout_seconds)


class _BorrowedClient:
    def __init__(self, client: httpx.Client) -> None:
        self._client = client

    def __enter__(self) -> httpx.Client:
        return self._client

    def __exit__(self, *_args: object) -> None:
        return None
