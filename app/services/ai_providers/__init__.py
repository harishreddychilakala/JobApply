"""Multi-model AI providers package (Milestone 11)."""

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
    ResumeClassification,
)
from app.services.ai_providers.gemini_provider import GeminiResumeClassifier
from app.services.ai_providers.grok_provider import GrokWebSearchProvider
from app.services.ai_providers.groq_provider import GroqWebSearchProvider
from app.services.ai_providers.provider_registry import (
    build_research_providers,
    get_all_provider_health,
    select_research_provider,
)

__all__ = [
    "AIProviderAuthError",
    "AIProviderError",
    "AIProviderNotConfiguredError",
    "AIProviderRateLimitError",
    "AIProviderTimeoutError",
    "AIUsageMetrics",
    "BaseJobResearchProvider",
    "GeminiResumeClassifier",
    "GrokWebSearchProvider",
    "GroqWebSearchProvider",
    "JobResearchQuery",
    "ProviderHealth",
    "ResearchResult",
    "ResearchedJob",
    "ResumeClassification",
    "build_research_providers",
    "get_all_provider_health",
    "select_research_provider",
]
