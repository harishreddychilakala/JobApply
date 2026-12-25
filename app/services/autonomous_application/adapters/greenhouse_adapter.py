"""Official Greenhouse Job Board API submission adapter (employer-key required)."""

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

_BOARD_URL_RE = re.compile(r"greenhouse\.io/(?:embed/job_app\?for=|)?([A-Za-z0-9_-]+)/jobs/(\d+)", re.IGNORECASE)


def _split_name(full_name: str) -> tuple[str, str]:
    parts = (full_name or "").strip().split(maxsplit=1)
    if not parts:
        return "Candidate", "Applicant"
    if len(parts) == 1:
        return parts[0], "-"
    return parts[0], parts[1]


def _extract_board_and_job_id(payload: SubmissionPayload) -> tuple[str | None, str | None]:
    board = payload.raw_job_data.get("board_token") if isinstance(payload.raw_job_data, dict) else None
    job_id = payload.source_job_id
    if isinstance(board, str) and board.strip() and job_id and str(job_id).isdigit():
        return board.strip(), str(job_id)
    if payload.application_url:
        match = _BOARD_URL_RE.search(payload.application_url)
        if match:
            return match.group(1), match.group(2)
    return None, None


class GreenhouseApplicationAdapter(BaseApplicationAdapter):
    """Submits via POST boards-api.greenhouse.io/v1/boards/{board}/jobs/{id} with Basic Auth.

    Requires an employer-issued Job Board API Key (GREENHOUSE_SUBMISSION_API_KEY).
    Public job discovery endpoints do NOT permit unauthenticated application submission.
    """

    source_name = "greenhouse"
    display_name = "Greenhouse"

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
            auth_requirement="Employer-issued Greenhouse Job Board API Key (HTTP Basic Auth, blank password)",
            notes=(
                "Authorized write API configured via GREENHOUSE_SUBMISSION_API_KEY."
                if self.is_authorized()
                else "Read-only public board API is enabled for discovery only. Applications require manual submission on Greenhouse."
            ),
        )

    def submit_application(self, payload: SubmissionPayload) -> SubmissionResult:
        if not self.is_authorized():
            raise SubmissionAuthError("Greenhouse submission API key is not configured.")

        board_token, job_id = _extract_board_and_job_id(payload)
        if not board_token or not job_id:
            raise SubmissionError("Missing Greenhouse board_token or numeric job_id for authorized submission.")

        first_name, last_name = _split_name(payload.candidate_name)
        form_data: dict[str, Any] = {
            "first_name": first_name,
            "last_name": last_name,
            "email": payload.candidate_email,
        }
        if payload.candidate_phone:
            form_data["phone"] = payload.candidate_phone
        for key, value in payload.answers.items():
            form_data[key] = value

        files = None
        if payload.resume_pdf_bytes and payload.resume_filename:
            files = {"resume": (payload.resume_filename, payload.resume_pdf_bytes, "application/pdf")}

        url = f"https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs/{job_id}"
        try:
            with self._client_context() as client:
                response = client.post(
                    url,
                    data=form_data,
                    files=files,
                    auth=(self._api_key, ""),
                    headers={"Idempotency-Key": payload.idempotency_key},
                    timeout=self._timeout_seconds,
                )
        except httpx.TimeoutException as exc:
            raise SubmissionTimeoutError(
                "Greenhouse submission timed out. Outcome is uncertain; verify status before retrying."
            ) from exc
        except httpx.RequestError as exc:
            raise SubmissionError(f"Greenhouse network error ({type(exc).__name__}).") from exc

        if response.status_code in (401, 403):
            raise SubmissionAuthError(f"Greenhouse rejected submission credentials (HTTP {response.status_code}).")
        if response.status_code >= 400:
            raise SubmissionError(f"Greenhouse rejected submission (HTTP {response.status_code}).")

        data = response.json() if response.content else {}
        confirmation_id = str(data.get("id")) if isinstance(data, dict) and data.get("id") else None
        return SubmissionResult(
            submitted=True,
            confirmation_id=confirmation_id,
            status_message="Application submitted via authorized Greenhouse Job Board API.",
            raw_response={"http_status": response.status_code, "confirmed": True},
        )
