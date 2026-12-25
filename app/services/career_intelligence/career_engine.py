"""Centralized Career Intelligence dashboard overview aggregator."""

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.career import (
    CareerRoadmap,
    CareerTarget,
    CompanyResearch,
    InterviewSession,
    LearningGoal,
    SkillGapAnalysis,
)
from app.services.career_intelligence.career_profile import build_candidate_career_context


def get_career_overview(db: Session, user_id: int) -> dict[str, Any]:
    ctx = build_candidate_career_context(db, user_id)

    targets = list(
        db.scalars(select(CareerTarget).where(CareerTarget.user_id == user_id, CareerTarget.is_active.is_(True))).all()
    )
    roadmaps = list(
        db.scalars(select(CareerRoadmap).where(CareerRoadmap.user_id == user_id).order_by(CareerRoadmap.updated_at.desc())).all()
    )
    avg_roadmap_pct = (
        round(sum(r.progress_percent for r in roadmaps) / len(roadmaps), 1)
        if roadmaps
        else 0.0
    )

    latest_gap = db.scalar(
        select(SkillGapAnalysis)
        .where(SkillGapAnalysis.user_id == user_id)
        .order_by(SkillGapAnalysis.created_at.desc())
        .limit(1)
    )
    learning_goals = list(db.scalars(select(LearningGoal).where(LearningGoal.user_id == user_id)).all())
    in_progress = sum(1 for g in learning_goals if g.status in {"learning", "practicing", "project_implementation"})

    mock_completed = int(
        db.scalar(
            select(func.count(InterviewSession.id)).where(
                InterviewSession.user_id == user_id,
                InterviewSession.session_mode == "mock_interview",
                InterviewSession.status == "completed",
            )
        )
        or 0
    )
    saved_companies = int(
        db.scalar(
            select(func.count(CompanyResearch.id)).where(
                CompanyResearch.user_id == user_id,
                CompanyResearch.is_saved.is_(True),
            )
        )
        or 0
    )

    return {
        "has_confirmed_resume": ctx.has_confirmed_resume,
        "metrics": {
            "active_career_targets": len(targets),
            "avg_roadmap_completion_percent": avg_roadmap_pct,
            "skills_demonstrated": len(latest_gap.demonstrated_skills) if latest_gap else len(ctx.skills),
            "skills_in_progress": in_progress,
            "identified_skill_gaps": len(latest_gap.missing_skills) if latest_gap else 0,
            "mock_interviews_completed": mock_completed,
            "saved_target_companies": saved_companies,
        },
        "metric_note": (
            "Preparation metrics reflect completed milestones, confirmed resume skills, and tracked learning activities — "
            "they are NOT a prediction or guarantee of employer selection."
        ),
        "active_targets": [{"id": str(t.id), "role_name": t.role_name, "priority": t.priority} for t in targets[:6]],
        "recent_roadmaps": [
            {
                "id": str(r.id),
                "target_role": r.target_role,
                "version_number": r.version_number,
                "status": r.status,
                "progress_percent": r.progress_percent,
            }
            for r in roadmaps[:5]
        ],
    }
