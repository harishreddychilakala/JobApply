"""Controlled 11-state execution machine with immutable transition logging."""

from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.models.autonomous_application import ApplicationAttempt, ApplicationExecutionLog

VALID_TRANSITIONS: dict[str, frozenset[str]] = {
    "queued": frozenset({"eligibility_check", "cancelled"}),
    "eligibility_check": frozenset(
        {"resume_preparation", "manual_action_required", "failed", "cancelled"}
    ),
    "resume_preparation": frozenset(
        {"question_extraction", "manual_action_required", "failed", "cancelled"}
    ),
    "question_extraction": frozenset(
        {"awaiting_user_input", "ready_to_submit", "manual_action_required", "failed", "cancelled"}
    ),
    "awaiting_user_input": frozenset(
        {"ready_to_submit", "manual_action_required", "cancelled"}
    ),
    "ready_to_submit": frozenset(
        {"submitting", "manual_action_required", "failed", "cancelled"}
    ),
    "submitting": frozenset({"submitted", "failed", "manual_action_required"}),
    "submitted": frozenset(),
    "failed": frozenset({"queued", "ready_to_submit", "manual_action_required", "cancelled"}),
    "manual_action_required": frozenset({"ready_to_submit", "cancelled", "submitted"}),
    "cancelled": frozenset(),
}

TERMINAL_STATES = frozenset({"submitted", "cancelled"})


class InvalidStateTransitionError(Exception):
    """Raised when attempting an illegal state machine transition."""


def transition_attempt(
    db: Session,
    attempt: ApplicationAttempt,
    to_state: str,
    message: str,
    *,
    event_type: str = "state_transition",
    metadata: dict[str, Any] | None = None,
) -> ApplicationExecutionLog:
    """Validate and apply a state transition, appending an immutable audit log entry."""
    current = attempt.state
    allowed = VALID_TRANSITIONS.get(current, frozenset())
    if to_state != current and to_state not in allowed:
        raise InvalidStateTransitionError(
            f"Cannot transition application attempt from '{current}' to '{to_state}'."
        )

    now = datetime.now(timezone.utc)
    attempt.state = to_state
    attempt.updated_at = now
    if to_state == "eligibility_check" and attempt.started_at is None:
        attempt.started_at = now
    if to_state == "submitted":
        attempt.submitted_at = now

    log_entry = ApplicationExecutionLog(
        attempt_id=attempt.id,
        agent_run_id=attempt.agent_run_id,
        from_state=current,
        to_state=to_state,
        event_type=event_type,
        message=message[:2000],
        metadata_json=metadata or {},
    )
    db.add(log_entry)
    db.flush()
    return log_entry
