"""Server-side atomic daily application limit enforcement with in-flight reservations."""

from dataclasses import dataclass
from datetime import datetime, time, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.agent_settings import AgentSettings
from app.models.autonomous_application import ApplicationAttempt

RESERVED_IN_FLIGHT_STATES = ("ready_to_submit", "submitting")


@dataclass(frozen=True)
class DailyLimitStatus:
    daily_limit: int
    submitted_today: int
    reserved_in_flight: int
    remaining: int
    limit_reached: bool


def _utc_day_bounds(now: datetime | None = None) -> tuple[datetime, datetime]:
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    start = datetime.combine(current.date(), time.min, tzinfo=timezone.utc)
    end = datetime.combine(current.date(), time.max, tzinfo=timezone.utc)
    return start, end


def get_daily_limit_status(
    db: Session,
    user_id: int,
    agent_settings: AgentSettings,
    *,
    now: datetime | None = None,
    exclude_attempt_id=None,
) -> DailyLimitStatus:
    """Count confirmed submissions today + active in-flight reservations server-side.

    Prepared, failed, cancelled, and manual_action_required attempts do NOT consume quota.
    """
    start_utc, end_utc = _utc_day_bounds(now)
    limit = max(1, int(agent_settings.daily_application_limit or 10))

    submitted_query = select(func.count(ApplicationAttempt.id)).where(
        ApplicationAttempt.user_id == user_id,
        ApplicationAttempt.state == "submitted",
        ApplicationAttempt.submitted_at.is_not(None),
        ApplicationAttempt.submitted_at >= start_utc,
        ApplicationAttempt.submitted_at <= end_utc,
    )
    reserved_query = select(func.count(ApplicationAttempt.id)).where(
        ApplicationAttempt.user_id == user_id,
        ApplicationAttempt.state.in_(RESERVED_IN_FLIGHT_STATES),
    )
    if exclude_attempt_id is not None:
        reserved_query = reserved_query.where(ApplicationAttempt.id != exclude_attempt_id)

    submitted_today = int(db.scalar(submitted_query) or 0)
    reserved_in_flight = int(db.scalar(reserved_query) or 0)
    used = submitted_today + reserved_in_flight
    remaining = max(0, limit - used)

    return DailyLimitStatus(
        daily_limit=limit,
        submitted_today=submitted_today,
        reserved_in_flight=reserved_in_flight,
        remaining=remaining,
        limit_reached=remaining <= 0,
    )
