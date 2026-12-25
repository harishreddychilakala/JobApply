"""Official Lever Postings API submission adapter (employer-key required)."""

import re
from typing import Any

import httpx

from app.services.autonomous_application.adapters.base_adapter import (
    AdapterCapability,
    BaseApplicationAdapter,
    SubmissionAuthError,
    SubmissionError,
    SubmissionPayload,
    SubmissionResult,
    SubmissionTimeoutError,
)

_LEVER_URL_RE = re.compile(r"jobs\.lever\.co/([A-Za-z0-9_.-]+)/([A-Za-z0-9-]+)", re.IGNORECASE)


def _extract_site_and_posting_id(payload: SubmissionPayload) -> tuple[str | None, str | None]:
    site = payload.raw_job_data.get("site_token") if isinstance(payload.raw_job_data, dict) else None
    if isinstance(site, str) and site.strip() and payload.source_job_id:
        return site.strip(), str(payload.source_job_id)
    if payload.application_url:
        match = _LEVER_URL_RE.search(payload.application_url)
        if match:
            return match.group(1), match.group(2)
    return None, None


class LeverApplicationAdapter(BaseApplicationAdapter):
    """Submits via POST api.lever.co/v0/postings/{site}/{posting_id}?key=API_KEY.

    Requires an employer-issued Lever Postings API Key (LEVER_SUBMISSION_API_KEY).
    """

    source_name = "lever"
    display_name = "Lever"

    def __init__(
        self,
        api_key: str = "",
        *,
        base_url: str = "https://api.lever.co",
        timeout_seconds: int = 30,
        http_client: httpx.Client | None = None,
    ) -> None:
        super().__init__(timeout_seconds=timeout_seconds, http_client=http_client)
        self._api_key = api_key.strip()
        self._base_url = base_url.strip().rstrip("/") or "https://api.lever.co"

    def is_authorized(self) -> bool:
        return bool(self._api_key)

    def get_capability(self) -> AdapterCapability:
        return AdapterCapability(
            source=self.source_name,
            display_name=self.display_name,
            authorized=self.is_authorized(),
            submission_mode="authorized_api" if self.is_authorized() else "manual_only",
            auth_requirement="Employer-issued Lever Postings API Key (?key=API_KEY)",
            notes=(
                "Authorized write API configured via LEVER_SUBMISSION_API_KEY."
                if self.is_authorized()
                else "Read-only public postings API is enabled for discovery only. Applications require manual submission on Lever."
            ),
        )

    def submit_application(self, payload: SubmissionPayload) -> SubmissionResult:
        if not self.is_authorized():
            raise SubmissionAuthError("Lever submission API key is not configured.")

        site, posting_id = _extract_site_and_posting_id(payload)
        if not site or not posting_id:
            raise SubmissionError("Missing Lever site_token or posting_id for authorized submission.")

        body: dict[str, Any] = {
            "name": payload.candidate_name,
            "email": payload.candidate_email,
        }
        if payload.candidate_phone:
            body["phone"] = payload.candidate_phone
        urls: dict[str, str] = {}
        if payload.linkedin_url:
            urls["LinkedIn"] = payload.linkedin_url
        if payload.github_url:
            urls["GitHub"] = payload.github_url
        if payload.portfolio_url:
            urls["Portfolio"] = payload.portfolio_url
        if urls:
            body["urls"] = urls
        if payload.answers:
            body["comments"] = "\n".join(f"{k}: {v}" for k, v in payload.answers.items())

        url = f"{self._base_url}/v0/postings/{site}/{posting_id}"
        try:
            with self._client_context() as client:
                response = client.post(
                    url,
                    params={"key": self._api_key},
                    json=body,
                    headers={"Idempotency-Key": payload.idempotency_key},
                    timeout=self._timeout_seconds,
                )
        except httpx.TimeoutException as exc:
            raise SubmissionTimeoutError(
                "Lever submission timed out. Outcome is uncertain; verify status before retrying."
            ) from exc
        except httpx.RequestError as exc:
            raise SubmissionError(f"Lever network error ({type(exc).__name__}).") from exc

        if response.status_code in (401, 403):
            raise SubmissionAuthError(f"Lever rejected submission credentials (HTTP {response.status_code}).")
        if response.status_code >= 400:
            raise SubmissionError(f"Lever rejected submission (HTTP {response.status_code}).")

        data = response.json() if response.content else {}
        confirmation_id = str(data.get("applicationId")) if isinstance(data, dict) and data.get("applicationId") else None
        return SubmissionResult(
            submitted=True,
            confirmation_id=confirmation_id,
            status_message="Application submitted via authorized Lever Postings API.",
            raw_response={"http_status": response.status_code, "confirmed": True},
        )
