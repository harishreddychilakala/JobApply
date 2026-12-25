"""Authenticated Milestone 11 Multi-Model AI Job Search & SSE progress API routes."""

import asyncio
import json
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.core.config import Settings, get_settings
from app.database.session import db_manager, get_db
from app.models.ai_search import AIProviderUsage, AISearchEvent, AISearchSession
from app.models.resume import Resume, ResumeExtraction
from app.models.user import User
from app.services.ai_providers.ai_orchestrator import (
    build_initial_stages,
    execute_ai_search_session,
)
from app.services.ai_providers.gemini_provider import GeminiResumeClassifier
from app.services.ai_providers.provider_registry import get_all_provider_health

router = APIRouter(prefix="/ai-search", tags=["Multi-Model AI Search"])


class StartAISearchRequest(BaseModel):
    roles: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=list)
    work_modes: list[str] = Field(default_factory=list)
    employment_types: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    target_companies: list[str] = Field(default_factory=list)
    experience_level: str | None = None
    include_internships: bool = True
    include_fresher: bool = True
    max_results: int = Field(default=10, ge=1, le=25)
    preferred_provider: str = "auto"  # "auto" | "grok" | "groq"


def _serialize_session(s: AISearchSession, *, include_events: bool = True) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": str(s.id),
        "status": s.status,
        "search_provider": s.search_provider,
        "current_stage": s.current_stage,
        "search_criteria": s.search_criteria,
        "stages": s.stages,
        "discovered_count": s.discovered_count,
        "new_jobs_count": s.new_jobs_count,
        "duplicate_count": s.duplicate_count,
        "matched_count": s.matched_count,
        "result_job_ids": s.result_job_ids,
        "result_summaries": s.result_summaries,
        "error_message": s.error_message,
        "started_at": s.started_at.isoformat() if s.started_at else None,
        "completed_at": s.completed_at.isoformat() if s.completed_at else None,
        "created_at": s.created_at.isoformat(),
    }
    if include_events:
        data["events"] = [
            {
                "id": str(e.id),
                "sequence": e.sequence,
                "stage": e.stage,
                "event_type": e.event_type,
                "status": e.status,
                "message": e.message,
                "payload": e.payload,
                "created_at": e.created_at.isoformat(),
            }
            for e in s.events
        ]
    return data


async def _run_session_in_background(session_id: UUID, user_id: int, settings: Settings) -> None:
    if db_manager.session_factory is None:
        return
    with db_manager.session_factory() as db:
        await execute_ai_search_session(db, session_id, user_id, settings)


@router.get("/providers")
def read_ai_providers(
    _current_user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    return {
        "providers": [
            {
                "provider": p.provider,
                "display_name": p.display_name,
                "role": p.role,
                "enabled": p.enabled,
                "configured": p.configured,
                "model": p.model,
                "status": p.status,
                "notes": p.notes,
            }
            for p in get_all_provider_health(settings)
        ]
    }


@router.get("/usage")
def read_ai_usage(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    rows = db.execute(
        select(
            AIProviderUsage.provider,
            AIProviderUsage.model,
            func.count(AIProviderUsage.id),
            func.avg(AIProviderUsage.latency_ms),
            func.sum(func.coalesce(AIProviderUsage.input_tokens, 0)),
            func.sum(func.coalesce(AIProviderUsage.output_tokens, 0)),
        )
        .where(AIProviderUsage.user_id == current_user.id)
        .group_by(AIProviderUsage.provider, AIProviderUsage.model)
    ).all()
    return {
        "usage": [
            {
                "provider": r[0],
                "model": r[1],
                "calls": int(r[2]),
                "avg_latency_ms": round(float(r[3] or 0.0), 1),
                "input_tokens": int(r[4] or 0),
                "output_tokens": int(r[5] or 0),
            }
            for r in rows
        ]
    }


@router.post("/sessions", status_code=status.HTTP_201_CREATED)
async def create_search_session(
    payload: StartAISearchRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    session = AISearchSession(
        user_id=current_user.id,
        status="pending",
        search_criteria=payload.model_dump(),
        stages=build_initial_stages(),
    )
    db.add(session)
    db.commit()
    db.refresh(session)

    if settings.environment != "test":
        asyncio.create_task(_run_session_in_background(session.id, current_user.id, settings))

    return _serialize_session(session, include_events=True)


@router.get("/sessions")
def list_search_sessions(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    sessions = list(
        db.scalars(
            select(AISearchSession)
            .where(AISearchSession.user_id == current_user.id)
            .order_by(AISearchSession.created_at.desc())
            .limit(20)
        ).all()
    )
    return {"sessions": [_serialize_session(s, include_events=False) for s in sessions]}


@router.get("/sessions/{session_id}")
def get_search_session(
    session_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    session = db.scalar(
        select(AISearchSession)
        .where(AISearchSession.id == session_id, AISearchSession.user_id == current_user.id)
        .limit(1)
    )
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Search session not found.")
    return _serialize_session(session, include_events=True)


@router.post("/sessions/{session_id}/cancel")
def cancel_search_session(
    session_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    session = db.scalar(
        select(AISearchSession)
        .where(AISearchSession.id == session_id, AISearchSession.user_id == current_user.id)
        .limit(1)
    )
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Search session not found.")
    if session.status in {"pending", "running"}:
        session.status = "cancelled"
        db.commit()
        db.refresh(session)
    return _serialize_session(session, include_events=True)


@router.get("/sessions/{session_id}/stream")
async def stream_search_events(
    session_id: UUID,
    after_sequence: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    """Server-Sent Events stream delivering real persisted search progress events."""
    session = db.scalar(
        select(AISearchSession)
        .where(AISearchSession.id == session_id, AISearchSession.user_id == current_user.id)
        .limit(1)
    )
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Search session not found.")
    # Release the request-scoped pooled connection before opening the long-lived SSE stream.
    db.close()

    async def event_generator():
        last_seq = after_sequence
        ticks = 0
        while ticks < 180:
            ticks += 1
            factory = db_manager.session_factory
            if factory is None:
                break
            with factory() as poll_db:
                cur = poll_db.scalar(
                    select(AISearchSession).where(AISearchSession.id == session_id).limit(1)
                )
                if cur is None:
                    break
                events = list(
                    poll_db.scalars(
                        select(AISearchEvent)
                        .where(
                            AISearchEvent.session_id == session_id,
                            AISearchEvent.sequence > last_seq,
                        )
                        .order_by(AISearchEvent.sequence.asc())
                    ).all()
                )
                for e in events:
                    last_seq = e.sequence
                    data = {
                        "sequence": e.sequence,
                        "stage": e.stage,
                        "event_type": e.event_type,
                        "status": e.status,
                        "message": e.message,
                        "payload": e.payload,
                        "created_at": e.created_at.isoformat(),
                    }
                    yield f"id: {e.sequence}\nevent: progress\ndata: {json.dumps(data)}\n\n"

                if cur.status in {"completed", "partial_failure", "failed", "cancelled"}:
                    summary = {"status": cur.status, "session_id": str(cur.id)}
                    yield f"event: done\ndata: {json.dumps(summary)}\n\n"
                    break

            await asyncio.sleep(0.8)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/classify-resume")
def classify_confirmed_master_resume(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    master = db.scalar(
        select(Resume)
        .where(Resume.user_id == current_user.id, Resume.is_master_resume.is_(True))
        .limit(1)
    )
    if master is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No active master resume found. Upload and confirm one in Resume Studio.",
        )
    ext = db.scalar(
        select(ResumeExtraction)
        .where(
            ResumeExtraction.resume_id == master.id,
            ResumeExtraction.extraction_status == "confirmed",
        )
        .limit(1)
    )
    if ext is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Master resume extraction is not yet confirmed.",
        )
    classifier = GeminiResumeClassifier(settings)
    classification, usage, cache_hit = classifier.classify_resume(
        ext.extracted_profile, db=db, user_id=current_user.id, resume_id=master.id
    )
    return {
        "cache_hit": cache_hit,
        "model": usage.model,
        "latency_ms": usage.latency_ms,
        "classification": classification.model_dump(),
    }
