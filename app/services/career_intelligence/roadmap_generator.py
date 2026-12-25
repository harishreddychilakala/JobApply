"""Versioned 6-phase AI career roadmap generator using Gemini structured output."""

from datetime import datetime, timezone
import json
from typing import Any
from uuid import UUID

from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.career import CareerRoadmap, CareerRoadmapMilestone
from app.services.career_intelligence.career_profile import CandidateCareerContext

_VALID_PHASES = ("foundation", "intermediate", "advanced", "projects", "interview_prep", "job_readiness")


class GeneratedMilestone(BaseModel):
    phase: str = "foundation"
    title: str
    description: str = ""
    skills_covered: list[str] = Field(default_factory=list)
    exercises: list[str] = Field(default_factory=list)
    estimated_period: str | None = None


class GeneratedRoadmapPayload(BaseModel):
    current_assessment: str = ""
    required_skills: list[str] = Field(default_factory=list)
    existing_strengths: list[str] = Field(default_factory=list)
    skill_gaps: list[str] = Field(default_factory=list)
    recommended_projects: list[dict[str, Any]] = Field(default_factory=list)
    suggested_certifications: list[str] = Field(default_factory=list)
    milestones: list[GeneratedMilestone] = Field(default_factory=list)


_SYSTEM_PROMPT = """You are a practical engineering career mentor building a realistic, phased roadmap.
RULES:
1. Base the roadmap strictly on the candidate's verified profile/resume — NEVER invent past experience or claim unverified mastery.
2. Cover all 6 phases using exact phase keys: foundation, intermediate, advanced, projects, interview_prep, job_readiness.
3. Recommend concrete, hands-on exercises and portfolio projects.
4. NEVER guarantee employment, salaries, or fixed job outcomes.
5. Output strictly valid JSON matching the requested schema.
"""


def recompute_roadmap_progress(roadmap: CareerRoadmap) -> float:
    total = len(roadmap.milestones)
    if total == 0:
        roadmap.progress_percent = 0.0
        return 0.0
    done = sum(1 for m in roadmap.milestones if m.is_completed)
    pct = round((done / total) * 100.0, 1)
    roadmap.progress_percent = pct
    if done == total and roadmap.status == "active":
        roadmap.status = "completed"
    return pct


def generate_career_roadmap(
    db: Session,
    user_id: int,
    ctx: CandidateCareerContext,
    settings: Settings,
    *,
    target_role: str,
    target_id: UUID | None = None,
    timeline_months: int = 6,
) -> CareerRoadmap:
    if not settings.is_gemini_configured:
        raise RuntimeError("GEMINI_API_KEY is not configured.")

    prompt = (
        f"Target role: {target_role}\n"
        f"Target timeline: {timeline_months} months\n"
        f"Verified candidate context:\n{json.dumps(ctx.to_prompt_dict(), ensure_ascii=False)}\n"
        "Generate 6-12 realistic milestones spanning foundation, intermediate, advanced, projects, interview_prep, and job_readiness."
    )
    try:
        client = genai.Client(
            api_key=settings.gemini_api_key,
            http_options=types.HttpOptions(timeout=settings.ai_request_timeout * 1000),
        )
        response = client.models.generate_content(
            model=settings.gemini_model,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=_SYSTEM_PROMPT,
                temperature=0.2,
                response_mime_type="application/json",
                response_schema=GeneratedRoadmapPayload,
            ),
        )
    except genai_errors.APIError as exc:
        raise RuntimeError(f"Gemini roadmap generation failed ({type(exc).__name__}).") from exc

    raw = (getattr(response, "text", None) or "").strip()
    if not raw:
        raise RuntimeError("Gemini returned an empty roadmap.")
    try:
        parsed = GeneratedRoadmapPayload.model_validate_json(raw)
    except ValidationError as exc:
        raise RuntimeError("Gemini roadmap output failed schema validation.") from exc

    max_ver = int(
        db.scalar(
            select(func.coalesce(func.max(CareerRoadmap.version_number), 0)).where(
                CareerRoadmap.user_id == user_id,
                CareerRoadmap.target_role == target_role,
            )
        )
        or 0
    )

    roadmap = CareerRoadmap(
        user_id=user_id,
        target_id=target_id,
        target_role=target_role[:200],
        version_number=max_ver + 1,
        status="active",
        current_assessment=parsed.current_assessment,
        required_skills=parsed.required_skills,
        existing_strengths=parsed.existing_strengths,
        skill_gaps=parsed.skill_gaps,
        recommended_projects=parsed.recommended_projects,
        suggested_certifications=parsed.suggested_certifications,
        progress_percent=0.0,
        generation_model=settings.gemini_model,
        source_content_hash=ctx.content_hash(target_role),
    )
    db.add(roadmap)
    db.flush()

    for idx, m in enumerate(parsed.milestones):
        safe_phase = m.phase.strip().lower() if m.phase.strip().lower() in _VALID_PHASES else "foundation"
        db.add(
            CareerRoadmapMilestone(
                roadmap_id=roadmap.id,
                phase=safe_phase,
                order_index=idx,
                title=m.title[:250],
                description=m.description,
                skills_covered=m.skills_covered,
                exercises=m.exercises,
                estimated_period=m.estimated_period[:80] if m.estimated_period else None,
            )
        )

    db.commit()
    db.refresh(roadmap)
    return roadmap


def toggle_milestone_completion(
    db: Session,
    user_id: int,
    roadmap_id: UUID,
    milestone_id: UUID,
    completed: bool,
) -> CareerRoadmap | None:
    roadmap = db.scalar(
        select(CareerRoadmap).where(CareerRoadmap.id == roadmap_id, CareerRoadmap.user_id == user_id).limit(1)
    )
    if roadmap is None:
        return None
    target = next((m for m in roadmap.milestones if m.id == milestone_id), None)
    if target is None:
        return None
    target.is_completed = completed
    target.completed_at = datetime.now(timezone.utc) if completed else None
    recompute_roadmap_progress(roadmap)
    db.commit()
    db.refresh(roadmap)
    return roadmap
