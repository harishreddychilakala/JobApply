"""SmartRecruiters public Postings API provider."""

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
    validate_external_url,
)


class SmartRecruitersProvider(BaseJobProvider):
    """Fetches public postings from configured SmartRecruiters company career boards."""

    source_name = "smartrecruiters"
    display_name = "SmartRecruiters"
    requires_credentials = False

    def __init__(
        self,
        company_ids: list[str],
        timeout_seconds: int = 15,
        max_retries: int = 2,
        http_client: httpx.Client | None = None,
    ) -> None:
        super().__init__(timeout_seconds, max_retries, http_client)
        self._company_ids = [cid.strip() for cid in company_ids if cid.strip()]

    def is_configured(self) -> bool:
        return bool(self._company_ids)

    def get_status(self) -> ProviderStatus:
        configured = self.is_configured()
        return ProviderStatus(
            source=self.source_name,
            display_name=self.display_name,
            configured=configured,
            status="configured" if configured else "not_configured",
            requires_credentials=False,
            board_count=len(self._company_ids),
            details=(
                f"Configured with {len(self._company_ids)} company identifier(s)."
                if configured
                else "Set SMARTRECRUITERS_COMPANY_IDS (comma-separated) in backend/.env to enable."
            ),
        )

    def search_jobs(self, search_params: JobSearchParams) -> list[NormalizedJobData]:
        if not self.is_configured():
            raise ProviderNotConfiguredError("No SmartRecruiters company IDs are configured.")

        collected: list[NormalizedJobData] = []
        last_error: Exception | None = None
        limit = max(1, min(search_params.max_results, 100))
        keyword = search_params.keywords[0].strip() if search_params.keywords else ""

        for company_id in self._company_ids:
            url = f"https://api.smartrecruiters.com/v1/companies/{company_id}/postings"
            params: dict[str, object] = {"limit": limit, "offset": 0}
            if keyword:
                params["q"] = keyword

            try:
                payload = self._request_json("GET", url, params=params)
            except ProviderError as exc:
                last_error = exc
                continue

            if not isinstance(payload, dict):
                continue
            content = payload.get("content")
            if not isinstance(content, list):
                continue

            fallback_company = company_id.replace("-", " ").replace("_", " ").title()
            for item in content:
                if not isinstance(item, dict):
                    continue
                title = str(item.get("name") or "").strip()
                if not title:
                    continue
                loc_obj = item.get("location") if isinstance(item.get("location"), dict) else {}
                loc_parts = [
                    str(loc_obj.get(k) or "").strip()
                    for k in ("city", "region", "country")
                    if loc_obj.get(k)
                ]
                location = ", ".join(loc_parts) or None
                emp_obj = (
                    item.get("typeOfEmployment")
                    if isinstance(item.get("typeOfEmployment"), dict)
                    else {}
                )
                employment_type = normalize_employment_type(
                    str(emp_obj.get("label") or emp_obj.get("id") or ""), title=title
                )
                workplace_type = normalize_workplace_type(
                    is_remote=loc_obj.get("remote") if isinstance(loc_obj.get("remote"), bool) else None,
                    location=location,
                    title=title,
                )

                if not matches_search_filters(
                    title=title,
                    description=None,
                    location=location,
                    employment_type=employment_type,
                    workplace_type=workplace_type,
                    keywords=search_params.keywords,
                    preferred_locations=search_params.locations,
                    preferred_employment_types=search_params.employment_types,
                    preferred_workplace_types=search_params.workplace_types,
                ):
                    continue

                company_obj = item.get("company") if isinstance(item.get("company"), dict) else {}
                posting_id = str(item.get("id") or "").strip() or None
                app_url = (
                    f"https://jobs.smartrecruiters.com/{company_id}/{posting_id}"
                    if posting_id
                    else None
                )

                collected.append(
                    NormalizedJobData(
                        source=self.source_name,
                        source_job_id=f"{company_id}:{posting_id}" if posting_id else None,
                        title=title,
                        company_name=str(company_obj.get("name") or fallback_company).strip(),
                        description=None,
                        location=location,
                        country=str(loc_obj.get("country") or "").strip() or None,
                        employment_type=employment_type,
                        experience_level=infer_experience_level(title),
                        workplace_type=workplace_type,
                        application_url=validate_external_url(app_url),
                        company_url=f"https://careers.smartrecruiters.com/{company_id}",
                        posted_at=parse_iso_datetime(item.get("releasedDate")),
                        raw_data={
                            "company_id": company_id,
                            "id": posting_id,
                            "refNumber": item.get("refNumber"),
                            "department": item.get("department"),
                        },
                    )
                )
                if len(collected) >= search_params.max_results:
                    return collected

        if not collected and last_error is not None:
            raise last_error
        return collected
