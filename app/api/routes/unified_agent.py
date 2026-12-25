"""Authenticated Milestone 13 Unified Autonomous Career Agent API routes."""

import asyncio
import json
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.core.config import Settings, get_settings
from app.database.session import db_manager, get_db
from app.models.unified_agent import (
    AgentWorkflow,
    AgentWorkflowEvent,
    UserJobFeedback,
    WORKFLOW_TYPES,
)
from app.models.user import User
from app.services.agent_orchestrator.agent_context import get_or_create_preference_snapshot
from app.services.agent_orchestrator.feedback_processor import (
    record_job_feedback,
    reset_learned_preferences,
)
from app.services.agent_orchestrator.orchestrator import get_unified_agent_overview
from app.services.agent_orchestrator.workflow_engine import execute_workflow
from app.services.agent_orchestrator.workflow_state import emit_workflow_event
from app.services.agent_settings_service import get_or_create_agent_settings

router = APIRouter(prefix="/agent", tags=["Unified Career Agent"])


class CreateWorkflowRequest(BaseModel):
    workflow_type: str = Field(default="discover_jobs")
    input_params: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = None


class FeedbackCreateRequest(BaseModel):
    job_id: UUID
    action: str
    rejection_reason: str | None = None
    notes: str | None = None


class AgentPrefsUpdateRequest(BaseModel):
    daily_summary_enabled: bool = True
    summary_frequency_hours: int = Field(default=24, ge=1, le=168)
    feedback_enabled: bool = True


def _serialize_workflow(w: AgentWorkflow, *, include_events: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": str(w.id),
        "workflow_type": w.workflow_type,
        "status": w.status,
        "current_stage": w.current_stage,
        "input_params": w.input_params,
        "result_summary": w.result_summary,
        "error_message": w.error_message,
        "started_at": w.started_at.isoformat() if w.started_at else None,
        "completed_at": w.completed_at.isoformat() if w.completed_at else None,
        "created_at": w.created_at.isoformat(),
    }
    if include_events:
        out["events"] = [
            {
                "id": str(e.id),
                "sequence": e.sequence,
                "event_type": e.event_type,
                "stage": e.stage,
                "status": e.status,
                "message": e.message,
                "related_entity_id": e.related_entity_id,
                "created_at": e.created_at.isoformat(),
            }
            for e in w.events
        ]
    return out


async def _run_wf_bg(wf_id: UUID, user_id: int, settings: Settings) -> None:
    if db_manager.session_factory is None:
        return
    with db_manager.session_factory() as db:
        user = db.scalar(select(User).where(User.id == user_id).limit(1))
        wf = db.scalar(select(AgentWorkflow).where(AgentWorkflow.id == wf_id).limit(1))
        if user and wf:
            await execute_workflow(db, user, wf, settings)


@router.get("/overview")
def read_overview(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    return get_unified_agent_overview(db, current_user.id)


@router.post("/start")
def start_agent(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    cfg = get_or_create_agent_settings(db, current_user.id)
    cfg.is_agent_enabled = True
    cfg.is_agent_paused = False
    db.commit()
    return {"is_agent_enabled": True, "is_agent_paused": False}


@router.post("/pause")
def pause_agent(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    cfg = get_or_create_agent_settings(db, current_user.id)
    cfg.is_agent_paused = True
    db.commit()
    return {"is_agent_enabled": cfg.is_agent_enabled, "is_agent_paused": True}


@router.post("/resume")
def resume_agent(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    cfg = get_or_create_agent_settings(db, current_user.id)
    cfg.is_agent_paused = False
    db.commit()
    return {"is_agent_enabled": cfg.is_agent_enabled, "is_agent_paused": False}


@router.post("/stop")
def stop_current_workflow(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    cfg = get_or_create_agent_settings(db, current_user.id)
    cfg.is_agent_paused = True
    running = list(
        db.scalars(
            select(AgentWorkflow).where(AgentWorkflow.user_id == current_user.id, AgentWorkflow.status == "running")
        ).all()
    )
    for wf in running:
        wf.status = "cancelled"
        emit_workflow_event(db, wf, "workflow_cancelled", "Stopped safely by owner.", status="warning")
    db.commit()
    return {"stopped_count": len(running), "is_agent_paused": True}


@router.get("/workflows")
def list_workflows(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = list(
        db.scalars(
            select(AgentWorkflow)
            .where(AgentWorkflow.user_id == current_user.id)
            .order_by(AgentWorkflow.created_at.desc())
            .limit(30)
        ).all()
    )
    return [_serialize_workflow(w, include_events=False) for w in rows]


@router.post("/workflows", status_code=status.HTTP_201_CREATED)
async def create_workflow(
    payload: CreateWorkflowRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    if payload.workflow_type not in WORKFLOW_TYPES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Invalid workflow_type. Allowed: {', '.join(WORKFLOW_TYPES)}",
        )
    if payload.idempotency_key:
        existing = db.scalar(
            select(AgentWorkflow).where(
                AgentWorkflow.user_id == current_user.id,
                AgentWorkflow.idempotency_key == payload.idempotency_key,
            )
        )
        if existing is not None:
            return _serialize_workflow(existing, include_events=True)

    wf = AgentWorkflow(
        user_id=current_user.id,
        workflow_type=payload.workflow_type,
        status="pending",
        input_params=payload.input_params,
        idempotency_key=payload.idempotency_key,
    )
    db.add(wf)
    db.commit()
    db.refresh(wf)

    if settings.environment != "test":
        asyncio.create_task(_run_wf_bg(wf.id, current_user.id, settings))
    return _serialize_workflow(wf, include_events=True)


@router.get("/workflows/{workflow_id}")
def get_workflow(
    workflow_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    wf = db.scalar(select(AgentWorkflow).where(AgentWorkflow.id == workflow_id, AgentWorkflow.user_id == current_user.id).limit(1))
    if wf is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workflow not found.")
    return _serialize_workflow(wf, include_events=True)


@router.post("/workflows/{workflow_id}/cancel")
def cancel_workflow(
    workflow_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    wf = db.scalar(select(AgentWorkflow).where(AgentWorkflow.id == workflow_id, AgentWorkflow.user_id == current_user.id).limit(1))
    if wf is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workflow not found.")
    if wf.status in {"pending", "running", "waiting_for_input"}:
        wf.status = "cancelled"
        emit_workflow_event(db, wf, "workflow_cancelled", "Cancelled by owner.", status="warning")
        db.commit()
        db.refresh(wf)
    return _serialize_workflow(wf, include_events=True)


@router.post("/workflows/{workflow_id}/retry")
async def retry_workflow(
    workflow_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    wf = db.scalar(select(AgentWorkflow).where(AgentWorkflow.id == workflow_id, AgentWorkflow.user_id == current_user.id).limit(1))
    if wf is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workflow not found.")
    if wf.workflow_type in {"prepare_application", "end_to_end"} and wf.status == "waiting_for_input":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Uncertain or review-pending application workflow cannot be blindly retried. Verify status in /autonomous-applications.",
        )
    if wf.status not in {"failed", "cancelled"}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Cannot retry workflow in state '{wf.status}'.")
    wf.status = "pending"
    wf.error_message = None
    db.commit()
    if settings.environment != "test":
        asyncio.create_task(_run_wf_bg(wf.id, current_user.id, settings))
    db.refresh(wf)
    return _serialize_workflow(wf, include_events=True)


@router.get("/activity")
def list_activity(
    limit: int = Query(default=50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    rows = list(
        db.scalars(
            select(AgentWorkflowEvent)
            .where(AgentWorkflowEvent.user_id == current_user.id)
            .order_by(AgentWorkflowEvent.created_at.desc())
            .limit(limit)
        ).all()
    )
    return [
        {
            "id": str(e.id),
            "workflow_id": str(e.workflow_id),
            "sequence": e.sequence,
            "event_type": e.event_type,
            "stage": e.stage,
            "status": e.status,
            "message": e.message,
            "related_entity_id": e.related_entity_id,
            "created_at": e.created_at.isoformat(),
        }
        for e in rows
    ]


@router.get("/activity/stream")
async def stream_activity(
    current_user: User = Depends(get_current_user),
) -> StreamingResponse:
    """SSE stream emitting newly persisted central agent activity events."""
    user_id = current_user.id

    async def gen():
        seen: set[str] = set()
        for _ in range(120):
            factory = db_manager.session_factory
            if factory is None:
                break
            with factory() as poll_db:
                rows = list(
                    poll_db.scalars(
                        select(AgentWorkflowEvent)
                        .where(AgentWorkflowEvent.user_id == user_id)
                        .order_by(AgentWorkflowEvent.created_at.desc())
                        .limit(20)
                    ).all()
                )
                for e in reversed(rows):
                    eid = str(e.id)
                    if eid not in seen:
                        seen.add(eid)
                        payload = {
                            "id": eid,
                            "workflow_id": str(e.workflow_id),
                            "event_type": e.event_type,
                            "stage": e.stage,
                            "status": e.status,
                            "message": e.message,
                            "created_at": e.created_at.isoformat(),
                        }
                        yield f"event: activity\ndata: {json.dumps(payload)}\n\n"
            await asyncio.sleep(1.5)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/feedback")
def list_feedback(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = list(
        db.scalars(
            select(UserJobFeedback)
            .where(UserJobFeedback.user_id == current_user.id)
            .order_by(UserJobFeedback.created_at.desc())
            .limit(100)
        ).all()
    )
    return [
        {
            "id": str(f.id),
            "job_id": str(f.job_id),
            "action": f.action,
            "rejection_reason": f.rejection_reason,
            "notes": f.notes,
            "created_at": f.created_at.isoformat(),
        }
        for f in rows
    ]


@router.post("/feedback", status_code=status.HTTP_201_CREATED)
def submit_feedback(
    payload: FeedbackCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        fb, info = record_job_feedback(
            db, current_user.id, payload.job_id, payload.action,
            rejection_reason=payload.rejection_reason, notes=payload.notes,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return {"id": str(fb.id), "action": fb.action, "job_id": str(fb.job_id), **info}


@router.post("/feedback/reset")
def reset_feedback_adjustments(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return reset_learned_preferences(db, current_user.id)


@router.get("/preferences")
def read_preferences(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    snap = get_or_create_preference_snapshot(db, current_user.id)
    return {
        "daily_summary_enabled": snap.daily_summary_enabled,
        "summary_frequency_hours": snap.summary_frequency_hours,
        "feedback_enabled": snap.feedback_enabled,
        "learned_company_adjustments": snap.learned_company_adjustments,
        "learned_role_adjustments": snap.learned_role_adjustments,
        "last_summary_at": snap.last_summary_at.isoformat() if snap.last_summary_at else None,
    }


@router.put("/preferences")
def save_preferences(
    payload: AgentPrefsUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    snap = get_or_create_preference_snapshot(db, current_user.id)
    snap.daily_summary_enabled = payload.daily_summary_enabled
    snap.summary_frequency_hours = payload.summary_frequency_hours
    snap.feedback_enabled = payload.feedback_enabled
    db.commit()
    db.refresh(snap)
    return read_preferences(current_user, db)
