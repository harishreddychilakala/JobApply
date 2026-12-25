"""Public façade for the M13 Unified Autonomous Career Agent Orchestrator."""

from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.application import JobApplication
from app.models.autonomous_application import ApplicationAttempt
from app.models.career import CareerRoadmap, CareerTarget
from app.models.job import Job
from app.models.job_match import JobMatch
from app.models.unified_agent import AgentWorkflow, AgentWorkflowEvent, UserJobFeedback
from app.services.agent_orchestrator.agent_context import get_or_create_preference_snapshot
from app.services.agent_settings_service import get_or_create_agent_settings


def get_unified_agent_overview(db: Session, user_id: int) -> dict[str, Any]:
    agent_cfg = get_or_create_agent_settings(db, user_id)
    snap = get_or_create_preference_snapshot(db, user_id)

    workflows = list(
        db.scalars(
            select(AgentWorkflow)
            .where(AgentWorkflow.user_id == user_id)
            .order_by(AgentWorkflow.created_at.desc())
            .limit(20)
        ).all()
    )
    active_wf = next((w for w in workflows if w.status == "running"), None)
    last_wf = workflows[0] if workflows else None

    wf_counts = {
        "active": sum(1 for w in workflows if w.status == "running"),
        "waiting_for_input": sum(1 for w in workflows if w.status == "waiting_for_input"),
        "completed": sum(1 for w in workflows if w.status == "completed"),
        "failed": sum(1 for w in workflows if w.status == "failed"),
    }

    recent_events = list(
        db.scalars(
            select(AgentWorkflowEvent)
            .where(AgentWorkflowEvent.user_id == user_id)
            .order_by(AgentWorkflowEvent.created_at.desc())
            .limit(25)
        ).all()
    )

    jobs_count = int(db.scalar(select(func.count(Job.id)).where(Job.user_id == user_id)) or 0)
    shortlisted = int(
        db.scalar(
            select(func.count(UserJobFeedback.id)).where(
                UserJobFeedback.user_id == user_id, UserJobFeedback.action == "shortlisted"
            )
        )
        or 0
    )
    rejected = int(
        db.scalar(
            select(func.count(UserJobFeedback.id)).where(
                UserJobFeedback.user_id == user_id, UserJobFeedback.action == "rejected"
            )
        )
        or 0
    )
    best_matches = int(
        db.scalar(
            select(func.count(JobMatch.id)).where(
                JobMatch.user_id == user_id,
                JobMatch.is_latest.is_(True),
                JobMatch.overall_score >= 70.0,
            )
        )
        or 0
    )

    submitted = int(
        db.scalar(
            select(func.count(ApplicationAttempt.id)).where(
                ApplicationAttempt.user_id == user_id, ApplicationAttempt.state == "submitted"
            )
        )
        or 0
    )
    manual = int(
        db.scalar(
            select(func.count(ApplicationAttempt.id)).where(
                ApplicationAttempt.user_id == user_id,
                ApplicationAttempt.state == "manual_action_required",
            )
        )
        or 0
    )
    failed_attempts = int(
        db.scalar(
            select(func.count(ApplicationAttempt.id)).where(
                ApplicationAttempt.user_id == user_id, ApplicationAttempt.state == "failed"
            )
        )
        or 0
    )
    tracked_apps = int(
        db.scalar(select(func.count(JobApplication.id)).where(JobApplication.user_id == user_id)) or 0
    )

    active_targets = int(
        db.scalar(
            select(func.count(CareerTarget.id)).where(
                CareerTarget.user_id == user_id, CareerTarget.is_active.is_(True)
            )
        )
        or 0
    )
    roadmaps = list(db.scalars(select(CareerRoadmap).where(CareerRoadmap.user_id == user_id)).all())
    avg_rm = round(sum(r.progress_percent for r in roadmaps) / len(roadmaps), 1) if roadmaps else 0.0

    return {
        "agent": {
            "is_agent_enabled": agent_cfg.is_agent_enabled,
            "is_agent_paused": agent_cfg.is_agent_paused,
            "daily_application_limit": agent_cfg.daily_application_limit,
            "health_status": "paused" if agent_cfg.is_agent_paused else ("active" if agent_cfg.is_agent_enabled else "disabled_safe_default"),
            "current_workflow": {"id": str(active_wf.id), "type": active_wf.workflow_type} if active_wf else None,
            "last_execution_at": last_wf.created_at.isoformat() if last_wf else None,
        },
        "workflows": wf_counts,
        "opportunities": {
            "total_jobs": jobs_count,
            "high_matches": best_matches,
            "shortlisted": shortlisted,
            "rejected": rejected,
        },
        "applications": {
            "tracked_total": tracked_apps,
            "confirmed_submitted": submitted,
            "manual_action_required": manual,
            "failed_attempts": failed_attempts,
        },
        "career": {
            "active_targets": active_targets,
            "avg_roadmap_progress": avg_rm,
        },
        "preferences": {
            "daily_summary_enabled": snap.daily_summary_enabled,
            "summary_frequency_hours": snap.summary_frequency_hours,
            "feedback_enabled": snap.feedback_enabled,
            "learned_company_adjustments": snap.learned_company_adjustments,
            "learned_role_adjustments": snap.learned_role_adjustments,
        },
        "recent_activity": [
            {
                "id": str(e.id),
                "workflow_id": str(e.workflow_id),
                "event_type": e.event_type,
                "stage": e.stage,
                "status": e.status,
                "message": e.message,
                "created_at": e.created_at.isoformat(),
            }
            for e in recent_events
        ],
    }
