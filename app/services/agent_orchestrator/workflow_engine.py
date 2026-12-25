"""Workflow execution engine delegating strictly to existing M4–M12 services."""

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.logging import redact_sensitive_text
from app.models.application import JobApplication
from app.models.autonomous_application import ApplicationAttempt
from app.models.career import CareerRoadmap, InterviewSession
from app.models.job import Job
from app.models.job_match import JobMatch
from app.models.unified_agent import AgentWorkflow, UserJobFeedback
from app.models.user import User
from app.services.agent_orchestrator.agent_context import build_unified_agent_context
from app.services.agent_orchestrator.decision_engine import compute_adjusted_rank_score
from app.services.agent_orchestrator.workflow_state import emit_workflow_event, save_checkpoint
from app.services.autonomous_application.execution_engine import run_autonomous_batch
from app.services.career_intelligence.company_research import research_company_online
from app.services.career_intelligence.interview_generator import generate_interview_session
from app.services.career_intelligence.roadmap_generator import generate_career_roadmap
from app.services.job_discovery.discovery_service import (
    build_provider_registry,
    build_search_params_from_user,
    run_discovery,
)
from app.services.job_matching.matching_service import run_matching_batch
from app.services.notifications.notification_service import create_notification


def build_daily_career_summary(db: Session, user_id: int, settings: Settings) -> dict[str, Any]:
    """Generate an honest daily summary from real M4–M12 tables and dispatch via M10."""
    jobs_count = int(db.scalar(select(func.count(Job.id)).where(Job.user_id == user_id)) or 0)
    matches = list(
        db.scalars(
            select(JobMatch)
            .where(JobMatch.user_id == user_id, JobMatch.is_latest.is_(True))
            .order_by(JobMatch.overall_score.desc())
            .limit(3)
        ).all()
    )
    shortlisted = int(
        db.scalar(
            select(func.count(UserJobFeedback.id)).where(
                UserJobFeedback.user_id == user_id,
                UserJobFeedback.action == "shortlisted",
            )
        )
        or 0
    )
    submitted = int(
        db.scalar(
            select(func.count(ApplicationAttempt.id)).where(
                ApplicationAttempt.user_id == user_id,
                ApplicationAttempt.state == "submitted",
            )
        )
        or 0
    )
    manual_action = int(
        db.scalar(
            select(func.count(ApplicationAttempt.id)).where(
                ApplicationAttempt.user_id == user_id,
                ApplicationAttempt.state == "manual_action_required",
            )
        )
        or 0
    )
    prepared = int(
        db.scalar(
            select(func.count(ApplicationAttempt.id)).where(
                ApplicationAttempt.user_id == user_id,
                ApplicationAttempt.state.in_(("awaiting_user_input", "ready_to_submit", "manual_action_required")),
            )
        )
        or 0
    )
    apps_total = int(db.scalar(select(func.count(JobApplication.id)).where(JobApplication.user_id == user_id)) or 0)
    interviews = int(db.scalar(select(func.count(InterviewSession.id)).where(InterviewSession.user_id == user_id)) or 0)
    roadmaps = list(db.scalars(select(CareerRoadmap).where(CareerRoadmap.user_id == user_id)).all())
    avg_rm = round(sum(r.progress_percent for r in roadmaps) / len(roadmaps), 1) if roadmaps else 0.0

    summary = {
        "jobs_discovered": jobs_count,
        "best_match_scores": [round(float(m.overall_score), 1) for m in matches],
        "jobs_shortlisted": shortlisted,
        "applications_tracked": apps_total,
        "applications_prepared": prepared,
        "applications_submitted_confirmed": submitted,
        "applications_manual_action": manual_action,
        "interview_sessions": interviews,
        "avg_roadmap_progress_percent": avg_rm,
    }
    msg = (
        f"Jobs: {jobs_count} | Shortlisted: {shortlisted} | "
        f"Submitted (confirmed): {submitted} | Manual action: {manual_action} | "
        f"Roadmap progress: {avg_rm}%"
    )
    create_notification(
        db,
        user_id,
        settings,
        event_type="new_matching_job",
        title="Daily Career Summary",
        message=msg,
        severity="info",
        dedup_key=f"daily_summary:{datetime.now(timezone.utc).date().isoformat()}",
    )
    return summary


async def execute_workflow(
    db: Session,
    user: User,
    workflow: AgentWorkflow,
    settings: Settings,
) -> AgentWorkflow:
    """Coordinate existing M4–M12 modules according to workflow.workflow_type."""
    ctx = build_unified_agent_context(db, user.id)
    params = dict(workflow.input_params or {})
    workflow.status = "running"
    workflow.started_at = datetime.now(timezone.utc)
    db.commit()

    emit_workflow_event(
        db,
        workflow,
        "workflow_started",
        f"Started workflow '{workflow.workflow_type}'.",
        stage="start",
        status="active",
    )

    try:
        wf_type = workflow.workflow_type

        if wf_type == "discover_jobs":
            # Career-target aware keyword fallback without expanding to unrelated roles.
            kw = params.get("keyword") or (ctx.active_target_roles[0] if ctx.active_target_roles else None)
            providers = build_provider_registry(settings)
            sp = build_search_params_from_user(db, user.id, settings, keyword_override=kw)
            save_checkpoint(db, workflow, "discovery", {"keyword": kw})
            run = run_discovery(db, user.id, providers, sp, trigger_type="manual")
            workflow.result_summary = {
                "discovery_run_id": str(run.id),
                "total_discovered": run.total_discovered,
                "new_jobs": run.new_jobs_count,
                "updated_jobs": run.updated_jobs_count,
                "status": run.status,
            }
            emit_workflow_event(
                db,
                workflow,
                "jobs_discovered",
                f"M4 discovery finished: {run.total_discovered} fetched, {run.new_jobs_count} new.",
                related_entity_id=str(run.id),
                status="completed",
            )
            workflow.status = "completed" if run.status != "failed" else "partially_completed"

        elif wf_type == "evaluate_opportunities":
            save_checkpoint(db, workflow, "matching", {})
            if not ctx.career_context.has_confirmed_resume:
                workflow.status = "waiting_for_input"
                workflow.result_summary = {"message": "Upload and confirm a master resume in Resume Studio first."}
                emit_workflow_event(
                    db,
                    workflow,
                    "manual_review_requested",
                    "Waiting for confirmed master resume before matching.",
                    status="warning",
                )
            else:
                res = await run_matching_batch(db, user.id, settings, max_jobs=int(params.get("max_jobs", 10)))
                top_matches = list(
                    db.scalars(
                        select(JobMatch)
                        .where(JobMatch.user_id == user.id, JobMatch.is_latest.is_(True))
                        .order_by(JobMatch.overall_score.desc())
                        .limit(5)
                    ).all()
                )
                ranked = []
                for m in top_matches:
                    j = db.scalar(select(Job).where(Job.id == m.job_id).limit(1))
                    if j is not None:
                        ranked.append(
                            {
                                "job_id": str(j.id),
                                "title": j.title,
                                "company": j.company_name,
                                **compute_adjusted_rank_score(
                                    j, m.overall_score, m.eligibility_status, ctx.active_target_roles, ctx.preference_snapshot
                                ),
                            }
                        )
                workflow.result_summary = {"evaluated": res.get("evaluated", 0), "ranked_top": ranked}
                emit_workflow_event(db, workflow, "matching_completed", f"Ranked {len(ranked)} top opportunity(ies).", status="completed")
                workflow.status = "completed"

        elif wf_type == "prepare_application":
            # Strictly respect M9 default-disabled autonomous rule!
            prepare_only = bool(params.get("prepare_only", not ctx.agent_settings.is_agent_enabled))
            save_checkpoint(db, workflow, "application_prep", {"prepare_only": prepare_only}, is_safe_to_resume=False)
            run = run_autonomous_batch(
                db,
                user,
                settings,
                prepare_only=prepare_only,
                max_jobs=int(params.get("max_jobs", 5)),
            )
            workflow.result_summary = {
                "agent_run_id": str(run.id),
                "prepare_only": prepare_only,
                "submitted": run.submitted_count,
                "manual_action": run.manual_action_count,
                "awaiting_input": run.awaiting_input_count,
                "failed": run.failed_count,
            }
            emit_workflow_event(
                db,
                workflow,
                "application_prepared",
                f"M9 run finished: {run.submitted_count} submitted, {run.manual_action_count} manual action, {run.awaiting_input_count} awaiting review.",
                related_entity_id=str(run.id),
                status="completed",
            )
            workflow.status = "waiting_for_input" if run.awaiting_input_count > 0 else "completed"

        elif wf_type == "research_company":
            company = str(params.get("company_name") or "").strip()
            if not company:
                raise ValueError("company_name parameter is required for research_company workflow.")
            rec, hit = await research_company_online(db, user.id, company, settings, target_role=params.get("target_role"))
            workflow.result_summary = {"company_id": str(rec.id), "company_name": rec.company_name, "cache_hit": hit}
            emit_workflow_event(db, workflow, "company_researched", f"Researched company '{rec.company_name}'.", related_entity_id=str(rec.id), status="completed")
            workflow.status = "completed"

        elif wf_type == "prepare_interview":
            role = str(params.get("target_role") or (ctx.active_target_roles[0] if ctx.active_target_roles else "Software Engineer"))
            sess = generate_interview_session(db, user.id, ctx.career_context, settings, target_role=role, session_mode="prep_pack")
            workflow.result_summary = {"interview_session_id": str(sess.id), "target_role": sess.target_role}
            emit_workflow_event(db, workflow, "interview_prep_generated", f"Generated interview prep for '{role}'.", related_entity_id=str(sess.id), status="completed")
            workflow.status = "completed"

        elif wf_type == "improve_roadmap":
            role = str(params.get("target_role") or (ctx.active_target_roles[0] if ctx.active_target_roles else "Backend Developer"))
            rm = generate_career_roadmap(db, user.id, ctx.career_context, settings, target_role=role)
            workflow.result_summary = {"roadmap_id": str(rm.id), "target_role": rm.target_role, "version": rm.version_number}
            emit_workflow_event(db, workflow, "roadmap_generated", f"Generated roadmap v{rm.version_number} for '{role}'.", related_entity_id=str(rm.id), status="completed")
            workflow.status = "completed"

        elif wf_type == "daily_summary":
            summary = build_daily_career_summary(db, user.id, settings)
            ctx.preference_snapshot.last_summary_at = datetime.now(timezone.utc)
            db.commit()
            workflow.result_summary = summary
            emit_workflow_event(db, workflow, "daily_summary_sent", "Generated and queued daily career summary notification.", status="completed")
            workflow.status = "completed"

        elif wf_type == "end_to_end":
            # Safe end-to-end orchestration: Discover -> Match/Rank -> Notify -> Prepare Application (prepare_only unless explicitly enabled).
            kw = params.get("keyword") or (ctx.active_target_roles[0] if ctx.active_target_roles else None)
            providers = build_provider_registry(settings)
            sp = build_search_params_from_user(db, user.id, settings, keyword_override=kw)
            disc = run_discovery(db, user.id, providers, sp, trigger_type="manual")
            save_checkpoint(db, workflow, "discovered", {"new_jobs": disc.new_jobs_count})
            emit_workflow_event(db, workflow, "jobs_discovered", f"Discovered {disc.total_discovered} job(s), {disc.new_jobs_count} new.", status="completed")

            prep_only = not (ctx.agent_settings.is_agent_enabled and not ctx.agent_settings.is_agent_paused)
            save_checkpoint(db, workflow, "preparing_applications", {"prepare_only": prep_only}, is_safe_to_resume=False)
            app_run = run_autonomous_batch(db, user, settings, prepare_only=prep_only, max_jobs=3)

            workflow.result_summary = {
                "discovered": disc.total_discovered,
                "new_jobs": disc.new_jobs_count,
                "prepared_manual": app_run.manual_action_count,
                "awaiting_input": app_run.awaiting_input_count,
                "submitted": app_run.submitted_count,
            }
            emit_workflow_event(
                db,
                workflow,
                "application_prepared",
                f"End-to-end workflow finished ({disc.new_jobs_count} new jobs, {app_run.submitted_count} submitted, {app_run.manual_action_count} manual).",
                status="completed",
            )
            workflow.status = "waiting_for_input" if app_run.awaiting_input_count > 0 else "completed"

        workflow.completed_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(workflow)
        return workflow

    except Exception as exc:
        err = redact_sensitive_text(str(exc))[:500]
        workflow.status = "failed"
        workflow.error_message = err
        workflow.completed_at = datetime.now(timezone.utc)
        db.commit()
        emit_workflow_event(db, workflow, "workflow_failed", f"Workflow failed: {err}", status="error")
        create_notification(
            db,
            user.id,
            settings,
            event_type="worker_execution_failed",
            title=f"Agent workflow failed ({workflow.workflow_type})",
            message=err,
            severity="error",
        )
        db.refresh(workflow)
        return workflow
