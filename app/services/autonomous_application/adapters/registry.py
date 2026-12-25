"""Official Ashby and SmartRecruiters authorized adapters plus honest manual fallback."""

from typing import Any

import httpx

from app.core.config import Settings
from app.services.autonomous_application.adapters.base_adapter import (
    AdapterCapability,
    BaseApplicationAdapter,
    SubmissionAuthError,
    SubmissionError,
    SubmissionPayload,
    SubmissionResult,
    SubmissionTimeoutError,
)
from app.services.autonomous_application.adapters.greenhouse_adapter import GreenhouseApplicationAdapter
from app.services.autonomous_application.adapters.lever_adapter import LeverApplicationAdapter


class AshbyApplicationAdapter(BaseApplicationAdapter):
    """Submits via POST https://api.ashbyhq.com/applicationForm.submit (Basic Auth, candidatesWrite)."""

    source_name = "ashby"
    display_name = "Ashby"

    def __init__(
        self,
        api_key: str = "",
        *,
        timeout_seconds: int = 30,
        http_client: httpx.Client | None = None,
    ) -> None:
        super().__init__(timeout_seconds=timeout_seconds, http_client=http_client)
        self._api_key = api_key.strip()

    def is_authorized(self) -> bool:
        return bool(self._api_key)

    def get_capability(self) -> AdapterCapability:
        return AdapterCapability(
            source=self.source_name,
            display_name=self.display_name,
            authorized=self.is_authorized(),
            submission_mode="authorized_api" if self.is_authorized() else "manual_only",
            auth_requirement="Employer-issued Ashby API Key with candidatesWrite permission (HTTP Basic Auth)",
            notes=(
                "Authorized write API configured via ASHBY_SUBMISSION_API_KEY."
                if self.is_authorized()
                else "Read-only public job board is enabled for discovery only. Applications require manual submission on Ashby."
            ),
        )

    def submit_application(self, payload: SubmissionPayload) -> SubmissionResult:
        if not self.is_authorized():
            raise SubmissionAuthError("Ashby submission API key is not configured.")
        if not payload.source_job_id:
            raise SubmissionError("Missing Ashby jobPostingId for authorized submission.")

        field_submissions: list[dict[str, Any]] = [
            {"path": "_systemfield_name", "value": payload.candidate_name},
            {"path": "_systemfield_email", "value": payload.candidate_email},
        ]
        for key, value in payload.answers.items():
            field_submissions.append({"path": key, "value": value})

        try:
            with self._client_context() as client:
                response = client.post(
                    "https://api.ashbyhq.com/applicationForm.submit",
                    auth=(self._api_key, ""),
                    json={
                        "jobPostingId": payload.source_job_id,
                        "applicationForm": {"fieldSubmissions": field_submissions},
                    },
                    headers={"Idempotency-Key": payload.idempotency_key},
                    timeout=self._timeout_seconds,
                )
        except httpx.TimeoutException as exc:
            raise SubmissionTimeoutError(
                "Ashby submission timed out. Outcome is uncertain; verify status before retrying."
            ) from exc
        except httpx.RequestError as exc:
            raise SubmissionError(f"Ashby network error ({type(exc).__name__}).") from exc

        if response.status_code in (401, 403):
            raise SubmissionAuthError(f"Ashby rejected submission credentials (HTTP {response.status_code}).")
        if response.status_code >= 400:
            raise SubmissionError(f"Ashby rejected submission (HTTP {response.status_code}).")

        data = response.json() if response.content else {}
        if isinstance(data, dict) and data.get("success") is False:
            raise SubmissionError("Ashby returned success=false for application submission.")

        results = data.get("results", {}) if isinstance(data, dict) else {}
        confirmation_id = str(results.get("submittedApplicationId")) if isinstance(results, dict) and results.get("submittedApplicationId") else None
        return SubmissionResult(
            submitted=True,
            confirmation_id=confirmation_id,
            status_message="Application submitted via authorized Ashby API.",
            raw_response={"http_status": response.status_code, "confirmed": True},
        )


class SmartRecruitersApplicationAdapter(BaseApplicationAdapter):
    """Submits via POST https://api.smartrecruiters.com/postings/{uuid}/candidates (OAuth/API key)."""

    source_name = "smartrecruiters"
    display_name = "SmartRecruiters"

    def __init__(
        self,
        api_key: str = "",
        *,
        timeout_seconds: int = 30,
        http_client: httpx.Client | None = None,
    ) -> None:
        super().__init__(timeout_seconds=timeout_seconds, http_client=http_client)
        self._api_key = api_key.strip()

    def is_authorized(self) -> bool:
        return bool(self._api_key)

    def get_capability(self) -> AdapterCapability:
        return AdapterCapability(
            source=self.source_name,
            display_name=self.display_name,
            authorized=self.is_authorized(),
            submission_mode="authorized_api" if self.is_authorized() else "manual_only",
            auth_requirement="Employer-issued SmartRecruiters OAuth 2.0 token (candidate_applications_manage scope) or API key",
            notes=(
                "Authorized write API configured via SMARTRECRUITERS_SUBMISSION_API_KEY."
                if self.is_authorized()
                else "Read-only public postings API is enabled for discovery only. Applications require manual submission on SmartRecruiters."
            ),
        )

    def submit_application(self, payload: SubmissionPayload) -> SubmissionResult:
        if not self.is_authorized():
            raise SubmissionAuthError("SmartRecruiters submission credential is not configured.")
        if not payload.source_job_id:
            raise SubmissionError("Missing SmartRecruiters posting UUID for authorized submission.")

        parts = (payload.candidate_name or "Candidate").strip().split(maxsplit=1)
        first_name = parts[0]
        last_name = parts[1] if len(parts) > 1 else "-"

        body: dict[str, Any] = {
            "firstName": first_name,
            "lastName": last_name,
            "email": payload.candidate_email,
        }
        if payload.candidate_phone:
            body["phoneNumber"] = payload.candidate_phone

        url = f"https://api.smartrecruiters.com/postings/{payload.source_job_id}/candidates"
        try:
            with self._client_context() as client:
                response = client.post(
                    url,
                    json=body,
                    headers={
                        "Authorization": f"Bearer {self._api_key}",
                        "Idempotency-Key": payload.idempotency_key,
                    },
                    timeout=self._timeout_seconds,
                )
        except httpx.TimeoutException as exc:
            raise SubmissionTimeoutError(
                "SmartRecruiters submission timed out. Outcome is uncertain; verify status before retrying."
            ) from exc
        except httpx.RequestError as exc:
            raise SubmissionError(f"SmartRecruiters network error ({type(exc).__name__}).") from exc

        if response.status_code in (401, 403):
            raise SubmissionAuthError(
                f"SmartRecruiters rejected submission credentials (HTTP {response.status_code})."
            )
        if response.status_code >= 400:
            raise SubmissionError(f"SmartRecruiters rejected submission (HTTP {response.status_code}).")

        data = response.json() if response.content else {}
        confirmation_id = str(data.get("id")) if isinstance(data, dict) and data.get("id") else None
        return SubmissionResult(
            submitted=True,
            confirmation_id=confirmation_id,
            status_message="Application submitted via authorized SmartRecruiters API.",
            raw_response={"http_status": response.status_code, "confirmed": True},
        )


class ManualOnlyAdapter(BaseApplicationAdapter):
    """Honest fallback for aggregators/sources without authorized submission APIs."""

    def __init__(self, source_name: str, display_name: str, notes: str) -> None:
        super().__init__()
        self.source_name = source_name
        self.display_name = display_name
        self._notes = notes

    def is_authorized(self) -> bool:
        return False

    def get_capability(self) -> AdapterCapability:
        return AdapterCapability(
            source=self.source_name,
            display_name=self.display_name,
            authorized=False,
            submission_mode="manual_only",
            auth_requirement="No authorized submission API available",
            notes=self._notes,
        )

    def submit_application(self, payload: SubmissionPayload) -> SubmissionResult:
        raise SubmissionError(
            f"{self.display_name} does not provide an authorized submission API; manual completion required."
        )


def build_adapter_registry(settings: Settings) -> dict[str, BaseApplicationAdapter]:
    """Construct all application submission adapters reflecting real authorization status."""
    timeout = settings.application_submission_timeout
    adapters: list[BaseApplicationAdapter] = [
        GreenhouseApplicationAdapter(settings.greenhouse_submission_api_key, timeout_seconds=timeout),
        LeverApplicationAdapter(
            settings.lever_submission_api_key,
            base_url=settings.lever_api_base_url,
            timeout_seconds=timeout,
        ),
        AshbyApplicationAdapter(settings.ashby_submission_api_key, timeout_seconds=timeout),
        SmartRecruitersApplicationAdapter(
            settings.smartrecruiters_submission_api_key,
            timeout_seconds=timeout,
        ),
        ManualOnlyAdapter(
            "adzuna",
            "Adzuna",
            "Aggregator only; redirects to employer website. Manual completion required.",
        ),
        ManualOnlyAdapter(
            "jooble",
            "Jooble",
            "Aggregator only; redirects to employer website. Manual completion required.",
        ),
        ManualOnlyAdapter(
            "telegram",
            "Telegram (Forwarded)",
            "Forwarded message ingestion only; apply manually via the original link.",
        ),
    ]
    return {adapter.source_name: adapter for adapter in adapters}


def get_adapter_for_source(
    registry: dict[str, BaseApplicationAdapter],
    source: str,
) -> BaseApplicationAdapter:
    key = (source or "").strip().lower()
    if key in registry:
        return registry[key]
    return ManualOnlyAdapter(
        key or "unknown",
        (source or "Unknown").title(),
        "No authorized submission integration exists for this source. Manual completion required.",
    )
