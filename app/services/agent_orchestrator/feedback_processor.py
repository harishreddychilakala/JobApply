"""Personalized owner feedback loop with bounded, inspectable, resettable adjustments."""

from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.job import Job
from app.models.unified_agent import UserJobFeedback
from app.services.agent_orchestrator.agent_context import get_or_create_preference_snapshot

_MAX_ADJUSTMENT = 10.0
_MIN_ADJUSTMENT = -10.0


def _clamp(val: float) -> float:
    return round(max(_MIN_ADJUSTMENT, min(_MAX_ADJUSTMENT, val)), 2)


def record_job_feedback(
    db: Session,
    user_id: int,
    job_id: UUID,
    action: str,
    *,
    rejection_reason: str | None = None,
    notes: str | None = None,
) -> tuple[UserJobFeedback, dict[str, Any]]:
    """Persist feedback and apply bounded, transparent ranking adjustments (never alters confirmed prefs)."""
    job = db.scalar(select(Job).where(Job.id == job_id, Job.user_id == user_id).limit(1))
    if job is None:
        raise LookupError("Job not found.")

    fb = UserJobFeedback(
        user_id=user_id,
        job_id=job_id,
        action=action,
        rejection_reason=rejection_reason,
        notes=notes,
    )
    db.add(fb)

    snap = get_or_create_preference_snapshot(db, user_id)
    adjustment_note = "No automatic preference adjustment applied."

    if snap.feedback_enabled:
        comp_key = (job.company_name or "").strip().casefold()
        role_key = (job.title or "").strip().casefold()[:80]
        comp_adj = dict(snap.learned_company_adjustments or {})
        role_adj = dict(snap.learned_role_adjustments or {})

        if action in {"shortlisted", "interview_received", "offer_received"}:
            delta = 4.0 if action == "offer_received" else (3.0 if action == "interview_received" else 2.0)
            if comp_key:
                comp_adj[comp_key] = _clamp(float(comp_adj.get(comp_key, 0.0)) + delta)
            if role_key:
                role_adj[role_key] = _clamp(float(role_adj.get(role_key, 0.0)) + (delta / 2.0))
            adjustment_note = f"Positive boost (+{delta}) recorded for company '{job.company_name}'."
        elif action == "rejected":
            # Never treat every rejection as proof a skill is unwanted!
            if rejection_reason == "company_preference" and comp_key:
                comp_adj[comp_key] = _clamp(float(comp_adj.get(comp_key, 0.0)) - 4.0)
                adjustment_note = f"Company penalty (-4.0) recorded for '{job.company_name}' (reason: company_preference)."
            elif rejection_reason == "wrong_role" and role_key:
                role_adj[role_key] = _clamp(float(role_adj.get(role_key, 0.0)) - 3.0)
                adjustment_note = f"Role penalty (-3.0) recorded for '{job.title}' (reason: wrong_role)."
            else:
                adjustment_note = (
                    f"Recorded rejection ({rejection_reason or 'unspecified'}) without penalizing skills or altering confirmed preferences."
                )

        snap.learned_company_adjustments = comp_adj
        snap.learned_role_adjustments = role_adj

    db.commit()
    db.refresh(fb)
    return fb, {"explanation": adjustment_note}


def reset_learned_preferences(db: Session, user_id: int) -> dict[str, Any]:
    snap = get_or_create_preference_snapshot(db, user_id)
    snap.learned_company_adjustments = {}
    snap.learned_role_adjustments = {}
    db.commit()
    return {"reset": True, "learned_company_adjustments": {}, "learned_role_adjustments": {}}
