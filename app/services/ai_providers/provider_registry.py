"""Registry of multi-model AI providers reporting honest configuration status."""

from app.core.config import Settings
from app.services.ai_providers.base_provider import BaseJobResearchProvider, ProviderHealth
from app.services.ai_providers.gemini_provider import GeminiResumeClassifier
from app.services.ai_providers.grok_provider import GrokWebSearchProvider
from app.services.ai_providers.groq_provider import GroqWebSearchProvider


def build_research_providers(settings: Settings) -> dict[str, BaseJobResearchProvider]:
    return {
        "grok": GrokWebSearchProvider(
            settings.xai_api_key,
            model=settings.xai_model,
            base_url=settings.xai_api_base_url,
            enabled=settings.xai_enabled,
            timeout_seconds=settings.ai_search_timeout_seconds,
        ),
        "groq": GroqWebSearchProvider(
            settings.groq_api_key,
            model=settings.groq_model,
            base_url=settings.groq_api_base_url,
            enabled=settings.groq_enabled,
            timeout_seconds=settings.ai_search_timeout_seconds,
        ),
    }


def get_all_provider_health(settings: Settings) -> list[ProviderHealth]:
    research = build_research_providers(settings)
    gemini = GeminiResumeClassifier(settings)
    return [
        research["grok"].get_health(),
        research["groq"].get_health(),
        gemini.get_health(),
    ]


def select_research_provider(
    settings: Settings,
    preferred: str = "auto",
) -> BaseJobResearchProvider | None:
    """Select an enabled, configured web-search provider (prefer Grok when configured, else Groq)."""
    providers = build_research_providers(settings)
    choice = (preferred or "auto").strip().lower()
    if choice in providers:
        return providers[choice] if providers[choice].is_configured() else None
    for key in ("grok", "groq"):
        if providers[key].is_configured():
            return providers[key]
    return None
