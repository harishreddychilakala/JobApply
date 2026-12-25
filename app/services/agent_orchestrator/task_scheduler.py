"""Lightweight daily-summary scheduling helper (never auto-submits applications)."""

from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.models.unified_agent import AgentPreferenceSnapshot


def is_daily_summary_due(snap: AgentPreferenceSnapshot, now: datetime | None = None) -> bool:
    if not snap.daily_summary_enabled:
        return False
    if snap.last_summary_at is None:
        return True
    last = snap.last_summary_at
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    hours = max(1, int(snap.summary_frequency_hours or 24))
    return (now or datetime.now(timezone.utc)) - last >= timedelta(hours=hours)
