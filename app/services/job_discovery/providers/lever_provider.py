"""Lever public Postings API provider."""

import httpx

from app.services.job_discovery.base_provider import (
    BaseJobProvider,
    JobSearchParams,
    NormalizedJobData,
    ProviderError,
    ProviderNotConfiguredError,
    ProviderStatus,
)
from app.services.job_discovery.normalization_service import (
    infer_experience_level,
    matches_search_filters,
    normalize_employment_type,
    normalize_workplace_type,
    parse_iso_datetime,
    sanitize_description,
    validate_external_url,
)


class LeverProvider(BaseJobProvider):
    """Fetches published jobs from configured Lever public posting sites."""

    source_name = "lever"
    display_name = "Lever Postings"
    requires_credentials = False

    def __init__(
        self,
        site_tokens: list[str],
        timeout_seconds: int = 15,
        max_retries: int = 2,
        http_client: httpx.Client | None = None,
    ) -> None:
        super().__init__(timeout_seconds, max_retries, http_client)
        self._site_tokens = [token.strip() for token in site_tokens if token.strip()]

    def is_configured(self) -> bool:
        return bool(self._site_tokens)

    def get_status(self) -> ProviderStatus:
        configured = self.is_configured()
        return ProviderStatus(
            source=self.source_name,
            display_name=self.display_name,
            configured=configured,
            status="configured" if configured else "not_configured",
            requires_credentials=False,
            board_count=len(self._site_tokens),
            details=(
                f"Configured with {len(self._site_tokens)} public site(s)."
                if configured
                else "Set LEVER_SITE_TOKENS (comma-separated) in backend/.env to enable."
            ),
        )

    def search_jobs(self, search_params: JobSearchParams) -> list[NormalizedJobData]:
        if not self.is_configured():
            raise ProviderNotConfiguredError("No Lever site tokens are configured.")

        collected: list[NormalizedJobData] = []
        last_error: Exception | None = None
        limit = max(1, min(search_params.max_results, 100))

        for site in self._site_tokens:
            url = f"https://api.lever.co/v0/postings/{site}"
            try:
                payload = self._request_json(
                    "GET", url, params={"mode": "json", "limit": limit, "skip": 0}
                )
            except ProviderError as exc:
                last_error = exc
                continue

            if not isinstance(payload, list):
                continue

            company_display = site.replace("-", " ").replace("_", " ").title()
            for item in payload:
                if not isinstance(item, dict):
                    continue
                title = str(item.get("text") or "").strip()
                if not title:
                    continue
                categories = item.get("categories") if isinstance(item.get("categories"), dict) else {}
                location = str(categories.get("location") or "").strip() or None
                commitment = str(categories.get("commitment") or "").strip() or None
                description = sanitize_description(
                    item.get("descriptionPlain")
                    or item.get("description")
                    or item.get("descriptionHtml")
                )
                employment_type = normalize_employment_type(commitment, title=title)
                workplace_type = normalize_workplace_type(
                    str(item.get("workplaceType") or ""),
                    location=location,
                    title=title,
                )

                if not matches_search_filters(
                    title=title,
                    description=description,
                    location=location,
                    employment_type=employment_type,
                    workplace_type=workplace_type,
                    keywords=search_params.keywords,
                    preferred_locations=search_params.locations,
                    preferred_employment_types=search_params.employment_types,
                    preferred_workplace_types=search_params.workplace_types,
                ):
                    continue

                salary_obj = item.get("salary") if isinstance(item.get("salary"), dict) else {}
                sal_min = (
                    float(salary_obj["min"])
                    if isinstance(salary_obj.get("min"), (int, float))
                    else None
                )
                sal_max = (
                    float(salary_obj["max"])
                    if isinstance(salary_obj.get("max"), (int, float))
                    else None
                )
                sal_curr = (
                    str(salary_obj.get("currency")).upper()
                    if salary_obj.get("currency")
                    else None
                )

                collected.append(
                    NormalizedJobData(
                        source=self.source_name,
                        source_job_id=f"{site}:{item.get('id')}" if item.get("id") else None,
                        title=title,
                        company_name=company_display,
                        description=description,
                        location=location,
                        country=str(item.get("country") or "").strip() or None,
                        employment_type=employment_type,
                        experience_level=infer_experience_level(title),
                        salary_min=sal_min,
                        salary_max=sal_max,
                        salary_currency=sal_curr,
                        workplace_type=workplace_type,
                        application_url=validate_external_url(
                            item.get("applyUrl") or item.get("hostedUrl")
                        ),
                        company_url=f"https://jobs.lever.co/{site}",
                        posted_at=parse_iso_datetime(item.get("createdAt")),
                        raw_data={
                            "site": site,
                            "id": item.get("id"),
                            "team": categories.get("team"),
                            "department": categories.get("department"),
                        },
                    )
                )
                if len(collected) >= search_params.max_results:
                    return collected

        if not collected and last_error is not None:
            raise last_error
        return collected
