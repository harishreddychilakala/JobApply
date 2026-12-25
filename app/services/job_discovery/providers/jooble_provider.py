"""Jooble official REST API provider."""

import re

import httpx

from app.services.job_discovery.base_provider import (
    BaseJobProvider,
    JobSearchParams,
    NormalizedJobData,
    ProviderNotConfiguredError,
    ProviderStatus,
)
from app.services.job_discovery.normalization_service import (
    infer_experience_level,
    normalize_employment_type,
    normalize_workplace_type,
    parse_iso_datetime,
    sanitize_description,
    validate_external_url,
)

_NUMBER_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)")


def _parse_salary_text(raw: object) -> tuple[float | None, float | None, str | None]:
    if not isinstance(raw, str) or not raw.strip():
        return None, None, None
    currency = None
    upper = raw.upper()
    if "$" in raw or "USD" in upper:
        currency = "USD"
    elif "€" in raw or "EUR" in upper:
        currency = "EUR"
    elif "£" in raw or "GBP" in upper:
        currency = "GBP"
    elif "₹" in raw or "INR" in upper:
        currency = "INR"

    nums = []
    for match in _NUMBER_RE.findall(raw):
        try:
            nums.append(float(match.replace(",", "")))
        except ValueError:
            continue
    if not nums:
        return None, None, currency
    if len(nums) == 1:
        return nums[0], nums[0], currency
    return min(nums[0], nums[1]), max(nums[0], nums[1]), currency


class JoobleProvider(BaseJobProvider):
    """Queries Jooble's documented POST /api/{api_key} endpoint."""

    source_name = "jooble"
    display_name = "Jooble"
    requires_credentials = True

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://jooble.org",
        timeout_seconds: int = 15,
        max_retries: int = 2,
        http_client: httpx.Client | None = None,
    ) -> None:
        super().__init__(timeout_seconds, max_retries, http_client)
        self._api_key = api_key.strip()
        self._base_url = (base_url or "https://jooble.org").strip().rstrip("/")

    def is_configured(self) -> bool:
        return bool(self._api_key)

    def get_status(self) -> ProviderStatus:
        configured = self.is_configured()
        return ProviderStatus(
            source=self.source_name,
            display_name=self.display_name,
            configured=configured,
            status="configured" if configured else "not_configured",
            requires_credentials=True,
            details=(
                f"Configured using endpoint {self._base_url}."
                if configured
                else "Set JOOBLE_API_KEY in backend/.env to enable Jooble."
            ),
        )

    def search_jobs(self, search_params: JobSearchParams) -> list[NormalizedJobData]:
        if not self.is_configured():
            raise ProviderNotConfiguredError("Jooble API key is not configured.")

        keywords = " ".join(search_params.keywords).strip() or "software engineer"
        location = search_params.locations[0].strip() if search_params.locations else ""
        url = f"{self._base_url}/api/{self._api_key}"

        body: dict[str, object] = {
            "keywords": keywords,
            "location": location,
            "page": 1,
            "ResultOnPage": max(1, min(search_params.max_results, 50)),
        }
        if search_params.salary_min is not None:
            body["salary"] = search_params.salary_min

        payload = self._request_json(
            "POST",
            url,
            json_body=body,
            headers={"Content-Type": "application/json"},
        )
        if not isinstance(payload, dict):
            return []
        raw_jobs = payload.get("jobs")
        if not isinstance(raw_jobs, list):
            return []

        results: list[NormalizedJobData] = []
        for item in raw_jobs[: search_params.max_results]:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            loc = str(item.get("location") or "").strip() or None
            sal_min, sal_max, sal_curr = _parse_salary_text(item.get("salary"))
            snippet = sanitize_description(item.get("snippet") or item.get("description"))

            results.append(
                NormalizedJobData(
                    source=self.source_name,
                    source_job_id=str(item.get("id")) if item.get("id") is not None else None,
                    title=title,
                    company_name=str(item.get("company") or "Unknown").strip(),
                    description=snippet,
                    location=loc,
                    country=None,
                    employment_type=normalize_employment_type(
                        str(item.get("type") or ""), title=title
                    ),
                    experience_level=infer_experience_level(title),
                    salary_min=sal_min,
                    salary_max=sal_max,
                    salary_currency=sal_curr,
                    workplace_type=normalize_workplace_type(location=loc, title=title),
                    application_url=validate_external_url(item.get("link")),
                    company_url=None,
                    posted_at=parse_iso_datetime(item.get("updated")),
                    raw_data={
                        "id": item.get("id"),
                        "salary": item.get("salary"),
                        "source": item.get("source"),
                    },
                )
            )
        return results
