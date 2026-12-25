"""Safe startup recovery for interrupted workflows (NEVER auto-resumes uncertain submissions)."""

from datetime import datetime, timezone
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.unified_agent import AgentWorkflow
from app.services.agent_orchestrator.workflow_state import emit_workflow_event

logger = logging.getLogger(__name__)


def recover_interrupted_workflows(db: Session) -> dict[str, int]:
    """Safely close out workflows left 'running' across a backend restart."""
    running = list(
        db.scalars(select(AgentWorkflow).where(AgentWorkflow.status == "running")).all()
    )
    recovered = 0
    flagged_manual = 0

    for wf in running:
        last_cp = wf.checkpoints[-1] if wf.checkpoints else None
        unsafe = (last_cp is not None and not last_cp.is_safe_to_resume) or wf.workflow_type in {
            "prepare_application",
            "end_to_end",
        }
        now = datetime.now(timezone.utc)
        if unsafe:
            wf.status = "waiting_for_input"
            wf.error_message = (
                "Interrupted during restart. Automatic submission retry is blocked; review state before continuing."
            )
            emit_workflow_event(
                db,
                wf,
                "workflow_recovered",
                "Interrupted workflow paused for manual verification (never auto-retried).",
                status="warning",
            )
            flagged_manual += 1
        else:
            wf.status = "failed"
            wf.completed_at = now
            wf.error_message = "Interrupted by backend restart. Safe to retry manually."
            emit_workflow_event(
                db,
                wf,
                "workflow_recovered",
                "Interrupted read-only workflow marked failed after restart (safe to retry).",
                status="warning",
            )
            recovered += 1

    db.commit()
    if recovered or flagged_manual:
        logger.info(
            "Recovered interrupted agent workflows on startup.",
            extra={
                "event": "agent.workflows_recovered",
                "failed_safe": recovered,
                "waiting_manual": flagged_manual,
            },
        )
    return {"recovered_safe": recovered, "flagged_for_review": flagged_manual}
