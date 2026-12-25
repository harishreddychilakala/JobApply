"""Unified read-only context assembled across M2, M3, M9, M12, and M13."""

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.agent_settings import AgentSettings
from app.models.career import CareerTarget
from app.models.unified_agent import AgentPreferenceSnapshot
from app.services.agent_settings_service import get_or_create_agent_settings
from app.services.career_intelligence.career_profile import (
    CandidateCareerContext,
    build_candidate_career_context,
)


def get_or_create_preference_snapshot(db: Session, user_id: int) -> AgentPreferenceSnapshot:
    snap = db.scalar(
        select(AgentPreferenceSnapshot).where(AgentPreferenceSnapshot.user_id == user_id).limit(1)
    )
    if snap is None:
        snap = AgentPreferenceSnapshot(user_id=user_id)
        db.add(snap)
        db.commit()
        db.refresh(snap)
    return snap


@dataclass(frozen=True)
class UnifiedAgentContext:
    user_id: int
    agent_settings: AgentSettings
    career_context: CandidateCareerContext
    preference_snapshot: AgentPreferenceSnapshot
    active_target_roles: list[str] = field(default_factory=list)


def build_unified_agent_context(db: Session, user_id: int) -> UnifiedAgentContext:
    agent_cfg = get_or_create_agent_settings(db, user_id)
    career_ctx = build_candidate_career_context(db, user_id)
    snap = get_or_create_preference_snapshot(db, user_id)
    targets = list(
        db.scalars(
            select(CareerTarget)
            .where(CareerTarget.user_id == user_id, CareerTarget.is_active.is_(True))
            .order_by(CareerTarget.priority.asc())
        ).all()
    )
    return UnifiedAgentContext(
        user_id=user_id,
        agent_settings=agent_cfg,
        career_context=career_ctx,
        preference_snapshot=snap,
        active_target_roles=[t.role_name for t in targets],
    )
