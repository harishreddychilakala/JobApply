"""Greenhouse public Job Board API provider."""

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


class GreenhouseProvider(BaseJobProvider):
    """Fetches published jobs from configured Greenhouse public job boards."""

    source_name = "greenhouse"
    display_name = "Greenhouse Boards"
    requires_credentials = False

    def __init__(
        self,
        board_tokens: list[str],
        timeout_seconds: int = 15,
        max_retries: int = 2,
        http_client: httpx.Client | None = None,
    ) -> None:
        super().__init__(timeout_seconds, max_retries, http_client)
        self._board_tokens = [token.strip() for token in board_tokens if token.strip()]

    def is_configured(self) -> bool:
        return bool(self._board_tokens)

    def get_status(self) -> ProviderStatus:
        configured = self.is_configured()
        return ProviderStatus(
            source=self.source_name,
            display_name=self.display_name,
            configured=configured,
            status="configured" if configured else "not_configured",
            requires_credentials=False,
            board_count=len(self._board_tokens),
            details=(
                f"Configured with {len(self._board_tokens)} public board(s)."
                if configured
                else "Set GREENHOUSE_BOARD_TOKENS (comma-separated) in backend/.env to enable."
            ),
        )

    def search_jobs(self, search_params: JobSearchParams) -> list[NormalizedJobData]:
        if not self.is_configured():
            raise ProviderNotConfiguredError("No Greenhouse board tokens are configured.")

        collected: list[NormalizedJobData] = []
        last_error: Exception | None = None

        for board in self._board_tokens:
            url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs"
            try:
                payload = self._request_json("GET", url, params={"content": "true"})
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
                if not isinstance(item, dict):
                    continue
                title = str(item.get("title") or "").strip()
                if not title:
                    continue
                loc_obj = item.get("location") if isinstance(item.get("location"), dict) else {}
                location = str(loc_obj.get("name") or "").strip() or None
                description = sanitize_description(item.get("content"))
                employment_type = normalize_employment_type(title=title)
                workplace_type = normalize_workplace_type(location=location, title=title)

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

                collected.append(
                    NormalizedJobData(
                        source=self.source_name,
                        source_job_id=f"{board}:{item.get('id')}" if item.get("id") is not None else None,
                        title=title,
                        company_name=company_display,
                        description=description,
                        location=location,
                        country=None,
                        employment_type=employment_type,
                        experience_level=infer_experience_level(title),
                        workplace_type=workplace_type,
                        application_url=validate_external_url(item.get("absolute_url")),
                        company_url=f"https://boards.greenhouse.io/{board}",
                        posted_at=parse_iso_datetime(item.get("updated_at")),
                        raw_data={
                            "board_token": board,
                            "id": item.get("id"),
                            "requisition_id": item.get("requisition_id"),
                        },
                    )
                )
                if len(collected) >= search_params.max_results:
                    return collected

        if not collected and last_error is not None:
            raise last_error
        return collected
