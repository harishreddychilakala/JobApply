"""Persistent workflow state transitions, checkpoints, and secret-free event emission."""

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.logging import redact_sensitive_text
from app.models.unified_agent import (
    AgentWorkflow,
    AgentWorkflowCheckpoint,
    AgentWorkflowEvent,
)

TERMINAL_WORKFLOW_STATUSES = frozenset({"completed", "partially_completed", "failed", "cancelled"})


def emit_workflow_event(
    db: Session,
    workflow: AgentWorkflow,
    event_type: str,
    message: str,
    *,
    stage: str | None = None,
    status: str = "info",
    related_entity_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> AgentWorkflowEvent:
    """Append an immutable, redacted event to the central activity timeline."""
    seq = int(
        db.scalar(
            select(func.coalesce(func.max(AgentWorkflowEvent.sequence), 0)).where(
                AgentWorkflowEvent.workflow_id == workflow.id
            )
        )
        or 0
    ) + 1
    evt = AgentWorkflowEvent(
        workflow_id=workflow.id,
        user_id=workflow.user_id,
        sequence=seq,
        event_type=event_type[:60],
        stage=(stage or workflow.current_stage)[:80],
        status=status[:30],
        message=redact_sensitive_text(message)[:1000],
        related_entity_id=str(related_entity_id)[:120] if related_entity_id else None,
        metadata_json=metadata or {},
    )
    db.add(evt)
    db.commit()
    return evt


def save_checkpoint(
    db: Session,
    workflow: AgentWorkflow,
    stage_key: str,
    data: dict[str, Any] | None = None,
    *,
    is_safe_to_resume: bool = True,
) -> AgentWorkflowCheckpoint:
    workflow.current_stage = stage_key[:80]
    workflow.updated_at = datetime.now(timezone.utc)
    cp = AgentWorkflowCheckpoint(
        workflow_id=workflow.id,
        stage_key=stage_key[:80],
        checkpoint_data=data or {},
        is_safe_to_resume=is_safe_to_resume,
    )
    db.add(cp)
    db.commit()
    return cp
