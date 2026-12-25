"""Official xAI Grok Responses API provider using the built-in server-side web_search tool."""

import logging
import time
from typing import Any

import httpx
from pydantic import ValidationError

from app.core.logging import redact_sensitive_text
from app.services.ai_providers.base_provider import (
    AIProviderAuthError,
    AIProviderError,
    AIProviderNotConfiguredError,
    AIProviderRateLimitError,
    AIProviderTimeoutError,
    AIUsageMetrics,
    BaseJobResearchProvider,
    JobResearchQuery,
    ProviderHealth,
    ResearchResult,
    ResearchedJob,
    build_research_prompt,
    extract_json_object,
)

logger = logging.getLogger(__name__)


def _extract_responses_text_and_citations(data: dict[str, Any]) -> tuple[str, list[str]]:
    """Extract text output and citation URLs from xAI /v1/responses payload."""
    text_parts: list[str] = []
    citations: list[str] = []
    seen_urls: set[str] = set()

    if isinstance(data.get("output_text"), str) and data["output_text"].strip():
        text_parts.append(data["output_text"].strip())

    for item in data.get("output") or []:
        if not isinstance(item, dict):
            continue
        for content in item.get("content") or []:
            if not isinstance(content, dict):
                continue
            if isinstance(content.get("text"), str) and content["text"].strip():
                text_parts.append(content["text"].strip())
            for ann in content.get("annotations") or []:
                if isinstance(ann, dict) and isinstance(ann.get("url"), str):
                    url = ann["url"].strip()
                    if url.lower().startswith(("http://", "https://")) and url not in seen_urls:
                        seen_urls.add(url)
                        citations.append(url)

    for raw_url in data.get("citations") or []:
        if isinstance(raw_url, str) and raw_url.lower().startswith(("http://", "https://")) and raw_url not in seen_urls:
            seen_urls.add(raw_url)
            citations.append(raw_url)

    return "\n".join(text_parts), citations[:40]


class GrokWebSearchProvider(BaseJobResearchProvider):
    """Calls POST https://api.x.ai/v1/responses with built-in server-side web_search tool."""

    provider_name = "grok"
    display_name = "xAI Grok (Web Search)"

    def __init__(
        self,
        api_key: str,
        *,
        model: str = "grok-4.7",
        base_url: str = "https://api.x.ai/v1",
        enabled: bool = True,
        timeout_seconds: int = 60,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = api_key.strip()
        self._model = model.strip() or "grok-4.7"
        self._base_url = base_url.strip().rstrip("/") or "https://api.x.ai/v1"
        self._enabled = enabled
        self._timeout_seconds = max(10, timeout_seconds)
        self._http_client = http_client

    def is_configured(self) -> bool:
        return bool(self._enabled and self._api_key)

    def get_health(self) -> ProviderHealth:
        if not self._enabled:
            status = "disabled"
            notes = "xAI Grok provider disabled via XAI_ENABLED=false."
        elif not self._api_key:
            status = "not_configured"
            notes = "Set XAI_API_KEY (starts with xai-) in backend/.env to enable xAI Grok web search."
        else:
            status = "ready"
            notes = "Official xAI Responses API configured with built-in web_search tool."
        return ProviderHealth(
            provider=self.provider_name,
            display_name=self.display_name,
            role="Online job research & web discovery",
            enabled=self._enabled,
            configured=bool(self._api_key),
            model=self._model,
            status=status,
            notes=notes,
        )

    async def search_jobs_online(self, query: JobResearchQuery) -> ResearchResult:
        if not self.is_configured():
            raise AIProviderNotConfiguredError(
                "xAI Grok is not configured or disabled. Set XAI_API_KEY in backend/.env."
            )

        prompt = build_research_prompt(query)
        url = f"{self._base_url}/responses"
        payload = {
            "model": self._model,
            "input": prompt,
            "tools": [{"type": "web_search"}],
        }
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

        started = time.perf_counter()
        try:
            if self._http_client is not None:
                response = await self._http_client.post(
                    url, json=payload, headers=headers, timeout=self._timeout_seconds
                )
            else:
                async with httpx.AsyncClient(timeout=self._timeout_seconds) as client:
                    response = await client.post(url, json=payload, headers=headers)
        except httpx.TimeoutException as exc:
            raise AIProviderTimeoutError("xAI Grok web search timed out.") from exc
        except httpx.RequestError as exc:
            raise AIProviderError(f"xAI Grok network error ({type(exc).__name__}).") from exc

        latency_ms = round((time.perf_counter() - started) * 1000, 2)

        if response.status_code in (401, 403):
            raise AIProviderAuthError(f"xAI Grok rejected API credentials (HTTP {response.status_code}).")
        if response.status_code == 429:
            raise AIProviderRateLimitError("xAI Grok rate limit exceeded (HTTP 429).")
        if response.status_code >= 400:
            raise AIProviderError(f"xAI Grok returned HTTP {response.status_code}.")

        try:
            data = response.json()
        except ValueError as exc:
            raise AIProviderError("xAI Grok returned invalid JSON.") from exc

        raw_text, citations = _extract_responses_text_and_citations(data)
        parsed = extract_json_object(raw_text)
        raw_jobs = parsed.get("jobs") if isinstance(parsed, dict) else None
        if not isinstance(raw_jobs, list):
            raise AIProviderError("xAI Grok did not return a valid structured jobs array.")

        jobs: list[ResearchedJob] = []
        rejected = 0
        for item in raw_jobs[: query.max_results]:
            if not isinstance(item, dict):
                rejected += 1
                continue
            try:
                jobs.append(ResearchedJob.model_validate(item))
            except ValidationError:
                rejected += 1

        usage_raw = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        usage = AIUsageMetrics(
            provider=self.provider_name,
            model=self._model,
            operation="web_job_search",
            latency_ms=latency_ms,
            input_tokens=usage_raw.get("input_tokens") or usage_raw.get("prompt_tokens"),
            output_tokens=usage_raw.get("output_tokens") or usage_raw.get("completion_tokens"),
            success=True,
        )
        return ResearchResult(
            provider=self.provider_name,
            model=self._model,
            jobs=jobs,
            citations=citations,
            rejected_count=rejected,
            usage=usage,
            raw_summary=redact_sensitive_text(raw_text)[:500],
        )
