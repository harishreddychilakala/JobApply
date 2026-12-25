"""Common provider interface, DTOs, exceptions, and safe HTTP retry helper."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
import logging
import time
from typing import Any

import httpx

logger = logging.getLogger(__name__)


class ProviderError(Exception):
    """Base error raised by job discovery providers."""


class ProviderNotConfiguredError(ProviderError):
    """Raised when a provider lacks required credentials or board identifiers."""


class ProviderAuthError(ProviderError):
    """Raised when a provider rejects credentials (HTTP 401/403)."""


class ProviderRateLimitError(ProviderError):
    """Raised when a provider rate-limits requests (HTTP 429)."""


class ProviderTimeoutError(ProviderError):
    """Raised when a provider request times out."""


@dataclass(frozen=True)
class JobSearchParams:
    """Normalized provider-independent search parameters."""

    keywords: list[str] = field(default_factory=list)
    locations: list[str] = field(default_factory=list)
    employment_types: list[str] = field(default_factory=list)
    workplace_types: list[str] = field(default_factory=list)
    experience_level: str | None = None
    salary_min: int | None = None
    salary_max: int | None = None
    country: str = "us"
    max_results: int = 50


@dataclass(frozen=True)
class NormalizedJobData:
    """Provider-independent normalized job posting ready for deduplication & persistence."""

    source: str
    source_job_id: str | None
    title: str
    company_name: str
    description: str | None = None
    location: str | None = None
    country: str | None = None
    employment_type: str | None = None
    experience_level: str | None = None
    salary_min: float | None = None
    salary_max: float | None = None
    salary_currency: str | None = None
    workplace_type: str = "unknown"
    application_url: str | None = None
    company_url: str | None = None
    posted_at: datetime | None = None
    raw_data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ProviderStatus:
    """Honest configuration and availability status for a job discovery provider."""

    source: str
    display_name: str
    configured: bool
    status: str  # "configured" | "not_configured"
    requires_credentials: bool
    details: str
    board_count: int = 0


class BaseJobProvider(ABC):
    """Abstract contract every permitted job-source provider must implement."""

    source_name: str = ""
    display_name: str = ""
    requires_credentials: bool = False

    def __init__(
        self,
        timeout_seconds: int = 15,
        max_retries: int = 2,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._timeout_seconds = timeout_seconds
        self._max_retries = max_retries
        self._http_client = http_client

    @abstractmethod
    def is_configured(self) -> bool:
        """Return True only when required credentials or public board IDs are present."""

    @abstractmethod
    def get_status(self) -> ProviderStatus:
        """Return honest configuration status without exposing secrets."""

    @abstractmethod
    def search_jobs(self, search_params: JobSearchParams) -> list[NormalizedJobData]:
        """Fetch and normalize jobs from this provider."""

    def _request_json(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        """Execute an HTTP request with bounded retries for transient errors and safe logging."""
        attempts = self._max_retries + 1
        last_error: Exception | None = None

        for attempt in range(attempts):
            try:
                if self._http_client is not None:
                    response = self._http_client.request(
                        method,
                        url,
                        params=params,
                        json=json_body,
                        headers=headers,
                        timeout=self._timeout_seconds,
                    )
                else:
                    with httpx.Client(timeout=self._timeout_seconds) as client:
                        response = client.request(
                            method,
                            url,
                            params=params,
                            json=json_body,
                            headers=headers,
                        )

                if response.status_code in (401, 403):
                    raise ProviderAuthError(
                        f"{self.display_name} rejected authentication or access (HTTP {response.status_code})."
                    )
                if response.status_code == 429:
                    if attempt < attempts - 1:
                        time.sleep(min(2.0**attempt, 4.0))
                        continue
                    raise ProviderRateLimitError(
                        f"{self.display_name} rate limit exceeded (HTTP 429)."
                    )
                if 500 <= response.status_code < 600:
                    if attempt < attempts - 1:
                        time.sleep(min(1.5**attempt, 3.0))
                        continue
                    raise ProviderError(
                        f"{self.display_name} returned server error HTTP {response.status_code}."
                    )
                if response.status_code >= 400:
                    raise ProviderError(
                        f"{self.display_name} returned HTTP {response.status_code}."
                    )

                try:
                    return response.json()
                except ValueError as exc:
                    raise ProviderError(
                        f"{self.display_name} returned invalid JSON."
                    ) from exc

            except (ProviderAuthError, ProviderRateLimitError, ProviderError):
                raise
            except httpx.TimeoutException as exc:
                last_error = exc
                if attempt < attempts - 1:
                    time.sleep(min(1.0 * (attempt + 1), 2.0))
                    continue
                raise ProviderTimeoutError(
                    f"{self.display_name} request timed out after {self._timeout_seconds}s."
                ) from exc
            except httpx.RequestError as exc:
                last_error = exc
                if attempt < attempts - 1:
                    time.sleep(min(1.0 * (attempt + 1), 2.0))
                    continue
                logger.warning(
                    "Job provider network failure.",
                    extra={
                        "event": "jobs.provider_network_error",
                        "source": self.source_name,
                        "error_type": type(exc).__name__,
                    },
                )
                raise ProviderError(
                    f"{self.display_name} could not be reached ({type(exc).__name__})."
                ) from exc

        raise ProviderError(f"{self.display_name} request failed: {type(last_error).__name__}")
