"""Adzuna official REST API provider."""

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

_ADZUNA_CURRENCY_BY_COUNTRY = {
    "us": "USD",
    "gb": "GBP",
    "in": "INR",
    "ca": "CAD",
    "au": "AUD",
    "de": "EUR",
    "fr": "EUR",
    "nl": "EUR",
    "sg": "SGD",
}


class AdzunaProvider(BaseJobProvider):
    """Queries Adzuna's official /v1/api/jobs/{country}/search/{page} endpoint."""

    source_name = "adzuna"
    display_name = "Adzuna"
    requires_credentials = True

    def __init__(
        self,
        app_id: str,
        app_key: str,
        default_country: str = "us",
        timeout_seconds: int = 15,
        max_retries: int = 2,
        http_client: httpx.Client | None = None,
    ) -> None:
        super().__init__(timeout_seconds, max_retries, http_client)
        self._app_id = app_id.strip()
        self._app_key = app_key.strip()
        self._default_country = (default_country or "us").strip().lower()[:2]

    def is_configured(self) -> bool:
        return bool(self._app_id and self._app_key)

    def get_status(self) -> ProviderStatus:
        configured = self.is_configured()
        return ProviderStatus(
            source=self.source_name,
            display_name=self.display_name,
            configured=configured,
            status="configured" if configured else "not_configured",
            requires_credentials=True,
            details=(
                f"Configured for country '{self._default_country.upper()}'."
                if configured
                else "Set ADZUNA_APP_ID and ADZUNA_APP_KEY in backend/.env to enable Adzuna."
            ),
        )

    def search_jobs(self, search_params: JobSearchParams) -> list[NormalizedJobData]:
        if not self.is_configured():
            raise ProviderNotConfiguredError("Adzuna credentials are not configured.")

        country = (search_params.country or self._default_country or "us").lower()[:2]
        per_page = max(1, min(search_params.max_results, 50))
        keyword = " ".join(search_params.keywords).strip() or "software engineer"
        location = search_params.locations[0].strip() if search_params.locations else ""

        jobs: list[NormalizedJobData] = []
        pages_needed = max(1, min(2, (search_params.max_results + per_page - 1) // per_page))

        for page in range(1, pages_needed + 1):
            url = f"https://api.adzuna.com/v1/api/jobs/{country}/search/{page}"
            params: dict[str, object] = {
                "app_id": self._app_id,
                "app_key": self._app_key,
                "what": keyword,
                "results_per_page": per_page,
                "content-type": "application/json",
                "sort_by": "date",
            }
            if location and location.lower() != "remote":
                params["where"] = location
            if search_params.salary_min is not None:
                params["salary_min"] = search_params.salary_min
            if search_params.salary_max is not None:
                params["salary_max"] = search_params.salary_max

            emp_lower = {e.lower() for e in search_params.employment_types}
            if "full_time" in emp_lower or "full-time" in emp_lower:
                params["full_time"] = 1

            payload = self._request_json("GET", url, params=params)
            if not isinstance(payload, dict):
                break
            results = payload.get("results")
            if not isinstance(results, list) or not results:
                break

            currency = _ADZUNA_CURRENCY_BY_COUNTRY.get(country, "USD")
            for item in results:
                if not isinstance(item, dict):
                    continue
                title = str(item.get("title") or "").strip()
                if not title:
                    continue
                company_obj = item.get("company") if isinstance(item.get("company"), dict) else {}
                location_obj = item.get("location") if isinstance(item.get("location"), dict) else {}
                area = location_obj.get("area") if isinstance(location_obj.get("area"), list) else []
                display_location = str(location_obj.get("display_name") or "").strip() or None
                description = sanitize_description(item.get("description"))
                raw_contract = item.get("contract_type") or item.get("contract_time")

                jobs.append(
                    NormalizedJobData(
                        source=self.source_name,
                        source_job_id=str(item.get("id")) if item.get("id") is not None else None,
                        title=title,
                        company_name=str(company_obj.get("display_name") or "Unknown").strip(),
                        description=description,
                        location=display_location,
                        country=str(area[0]).strip() if area else country.upper(),
                        employment_type=normalize_employment_type(
                            str(raw_contract) if raw_contract else None, title=title
                        ),
                        experience_level=infer_experience_level(title),
                        salary_min=(
                            float(item["salary_min"])
                            if isinstance(item.get("salary_min"), (int, float))
                            else None
                        ),
                        salary_max=(
                            float(item["salary_max"])
                            if isinstance(item.get("salary_max"), (int, float))
                            else None
                        ),
                        salary_currency=currency,
                        workplace_type=normalize_workplace_type(
                            location=display_location, title=title
                        ),
                        application_url=validate_external_url(item.get("redirect_url")),
                        company_url=None,
                        posted_at=parse_iso_datetime(item.get("created")),
                        raw_data={
                            "id": item.get("id"),
                            "salary_is_predicted": item.get("salary_is_predicted"),
                            "category": item.get("category"),
                        },
                    )
                )
                if len(jobs) >= search_params.max_results:
                    return jobs

        return jobs
