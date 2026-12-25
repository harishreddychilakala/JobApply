"""Ashby public Job Board Posting API provider."""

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


def _extract_ashby_salary(comp: object) -> tuple[float | None, float | None, str | None]:
    if not isinstance(comp, dict):
        return None, None, None
    tiers = comp.get("compensationTiers")
    if not isinstance(tiers, list):
        return None, None, None
    for tier in tiers:
        if not isinstance(tier, dict):
            continue
        components = tier.get("components")
        if not isinstance(components, list):
            continue
        for component in components:
            if not isinstance(component, dict):
                continue
            if str(component.get("compensationType") or "").lower() == "salary":
                min_v = component.get("minValue")
                max_v = component.get("maxValue")
                curr = component.get("currencyCode")
                return (
                    float(min_v) if isinstance(min_v, (int, float)) else None,
                    float(max_v) if isinstance(max_v, (int, float)) else None,
                    str(curr).upper() if curr else None,
                )
    return None, None, None


class AshbyProvider(BaseJobProvider):
    """Fetches published jobs from configured Ashby public job boards."""

    source_name = "ashby"
    display_name = "Ashby Boards"
    requires_credentials = False

    def __init__(
        self,
        board_names: list[str],
        timeout_seconds: int = 15,
        max_retries: int = 2,
        http_client: httpx.Client | None = None,
    ) -> None:
        super().__init__(timeout_seconds, max_retries, http_client)
        self._board_names = [name.strip() for name in board_names if name.strip()]

    def is_configured(self) -> bool:
        return bool(self._board_names)

    def get_status(self) -> ProviderStatus:
        configured = self.is_configured()
        return ProviderStatus(
            source=self.source_name,
            display_name=self.display_name,
            configured=configured,
            status="configured" if configured else "not_configured",
            requires_credentials=False,
            board_count=len(self._board_names),
            details=(
                f"Configured with {len(self._board_names)} public board(s)."
                if configured
                else "Set ASHBY_BOARD_NAMES (comma-separated) in backend/.env to enable."
            ),
        )

    def search_jobs(self, search_params: JobSearchParams) -> list[NormalizedJobData]:
        if not self.is_configured():
            raise ProviderNotConfiguredError("No Ashby board names are configured.")

        collected: list[NormalizedJobData] = []
        last_error: Exception | None = None

        for board in self._board_names:
            url = f"https://api.ashbyhq.com/posting-api/job-board/{board}"
            try:
                payload = self._request_json(
                    "GET", url, params={"includeCompensation": "true"}
                )
            except ProviderError as exc:
                last_error = exc
                continue

            if not isinstance(payload, dict):
                continue
            raw_jobs = payload.get("jobs")
            if not isinstance(raw_jobs, list):
                continue

            company_display = board.replace("-", " ").replace("_", " ").title()
            for item in raw_jobs:
                if not isinstance(item, dict) or item.get("isListed") is False:
                    continue
                title = str(item.get("title") or "").strip()
                if not title:
                    continue
                location = str(item.get("location") or "").strip() or None
                description = sanitize_description(
                    item.get("descriptionPlain") or item.get("descriptionHtml")
                )
                employment_type = normalize_employment_type(
                    str(item.get("employmentType") or ""), title=title
                )
                workplace_type = normalize_workplace_type(
                    str(item.get("workplaceType") or ""),
                    is_remote=item.get("isRemote") if isinstance(item.get("isRemote"), bool) else None,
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

                address = item.get("address") if isinstance(item.get("address"), dict) else {}
                sal_min, sal_max, sal_curr = _extract_ashby_salary(item.get("compensation"))

                collected.append(
                    NormalizedJobData(
                        source=self.source_name,
                        source_job_id=f"{board}:{item.get('id')}" if item.get("id") else None,
                        title=title,
                        company_name=company_display,
                        description=description,
                        location=location,
                        country=str(address.get("addressCountry") or "").strip() or None,
                        employment_type=employment_type,
                        experience_level=infer_experience_level(title),
                        salary_min=sal_min,
                        salary_max=sal_max,
                        salary_currency=sal_curr,
                        workplace_type=workplace_type,
                        application_url=validate_external_url(
                            item.get("applyUrl") or item.get("jobUrl")
                        ),
                        company_url=f"https://jobs.ashbyhq.com/{board}",
                        posted_at=parse_iso_datetime(item.get("publishedAt")),
                        raw_data={
                            "board": board,
                            "id": item.get("id"),
                            "department": item.get("department"),
                            "team": item.get("team"),
                        },
                    )
                )
                if len(collected) >= search_params.max_results:
                    return collected

        if not collected and last_error is not None:
            raise last_error
        return collected
