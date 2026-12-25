"""Milestone 9 Autonomous AI Job Application Engine package."""

from app.services.autonomous_application.daily_limit import DailyLimitStatus, get_daily_limit_status
from app.services.autonomous_application.eligibility_gate import (
    EligibilityDecision,
    evaluate_job_eligibility,
    is_within_active_window,
)
from app.services.autonomous_application.execution_engine import (
    make_idempotency_key,
    process_attempt,
    retry_attempt_safely,
    run_autonomous_batch,
    submit_user_answers,
)
from app.services.autonomous_application.state_machine import (
    InvalidStateTransitionError,
    VALID_TRANSITIONS,
    transition_attempt,
)

__all__ = [
    "DailyLimitStatus",
    "EligibilityDecision",
    "InvalidStateTransitionError",
    "VALID_TRANSITIONS",
    "evaluate_job_eligibility",
    "get_daily_limit_status",
    "is_within_active_window",
    "make_idempotency_key",
    "process_attempt",
    "retry_attempt_safely",
    "run_autonomous_batch",
    "submit_user_answers",
    "transition_attempt",
]
