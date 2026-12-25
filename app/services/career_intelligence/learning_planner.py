"""Personal learning tracker service (status transitions never auto-claim mastery)."""

from datetime import date
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.career import LearningActivity, LearningGoal

STATUS_PROGRESS_DEFAULTS = {
    "not_started": 0.0,
    "learning": 25.0,
    "practicing": 50.0,
    "project_implementation": 75.0,
    "completed": 100.0,
}


def create_learning_goal(
    db: Session,
    user_id: int,
    *,
    skill_name: str,
    title: str,
    roadmap_id: UUID | None = None,
    status: str = "not_started",
    resources: list[str] | None = None,
    linked_project: str | None = None,
    notes: str | None = None,
    target_date: date | None = None,
) -> LearningGoal:
    safe_status = status if status in STATUS_PROGRESS_DEFAULTS else "not_started"
    goal = LearningGoal(
        user_id=user_id,
        roadmap_id=roadmap_id,
        skill_name=skill_name.strip()[:120],
        title=title.strip()[:250],
        status=safe_status,
        completion_percent=STATUS_PROGRESS_DEFAULTS[safe_status],
        resources=list(resources or []),
        linked_project=linked_project,
        notes=notes,
        target_date=target_date,
        manual_proficiency_confirmed=False,  # Mastery requires explicit manual confirmation!
    )
    db.add(goal)
    db.commit()
    db.refresh(goal)
    return goal


def update_learning_goal(
    db: Session,
    user_id: int,
    goal_id: UUID,
    updates: dict,
) -> LearningGoal | None:
    goal = db.scalar(
        select(LearningGoal).where(LearningGoal.id == goal_id, LearningGoal.user_id == user_id).limit(1)
    )
    if goal is None:
        return None
    for key in (
        "skill_name",
        "title",
        "status",
        "completion_percent",
        "resources",
        "linked_project",
        "notes",
        "manual_proficiency_confirmed",
        "target_date",
    ):
        if key in updates and updates[key] is not None:
            setattr(goal, key, updates[key])
    if "status" in updates and "completion_percent" not in updates and updates["status"] in STATUS_PROGRESS_DEFAULTS:
        goal.completion_percent = STATUS_PROGRESS_DEFAULTS[updates["status"]]
    db.commit()
    db.refresh(goal)
    return goal


def log_learning_activity(
    db: Session,
    user_id: int,
    goal_id: UUID,
    *,
    activity_type: str,
    description: str,
    notes: str | None = None,
) -> LearningActivity | None:
    goal = db.scalar(
        select(LearningGoal).where(LearningGoal.id == goal_id, LearningGoal.user_id == user_id).limit(1)
    )
    if goal is None:
        return None
    act = LearningActivity(
        goal_id=goal.id,
        user_id=user_id,
        activity_type=activity_type.strip()[:50] or "exercise",
        description=description.strip(),
        notes=notes,
    )
    db.add(act)
    db.commit()
    db.refresh(act)
    return act
