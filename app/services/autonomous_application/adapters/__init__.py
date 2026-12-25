"""Authorized ATS application submission adapters package."""

from app.services.autonomous_application.adapters.base_adapter import (
    AdapterCapability,
    ApplicationFormQuestion,
    BaseApplicationAdapter,
    SubmissionAuthError,
    SubmissionError,
    SubmissionPayload,
    SubmissionResult,
    SubmissionTimeoutError,
)
from app.services.autonomous_application.adapters.registry import (
    build_adapter_registry,
    get_adapter_for_source,
)

__all__ = [
    "AdapterCapability",
    "ApplicationFormQuestion",
    "BaseApplicationAdapter",
    "SubmissionAuthError",
    "SubmissionError",
    "SubmissionPayload",
    "SubmissionResult",
    "SubmissionTimeoutError",
    "build_adapter_registry",
    "get_adapter_for_source",
]
