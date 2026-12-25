"""Evidence-based Gemini skill gap analyzer with content-hash caching."""

import json
from typing import Any
from uuid import UUID

from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.career import SkillGapAnalysis
from app.services.career_intelligence.career_profile import CandidateCareerContext
from app.services.career_intelligence.market_analyzer import compute_skill_demand


class SkillGapItem(BaseModel):
    skill: str
    priority: str = "medium"  # high | medium | optional
    evidence_or_reason: str = ""
    learning_resources: list[str] = Field(default_factory=list)
    project_idea: str | None = None
    estimated_effort: str | None = None


class SkillGapLLMOutput(BaseModel):
    demonstrated_skills: list[SkillGapItem] = Field(default_factory=list)
    partially_demonstrated_skills: list[SkillGapItem] = Field(default_factory=list)
    missing_skills: list[SkillGapItem] = Field(default_factory=list)
    summary: str = ""


_SYSTEM_PROMPT = """You are a rigorous technical career advisor.
Compare ONLY the verified candidate profile against the target role and observed job-market skill demand.
RULES:
1. NEVER mark a skill as demonstrated unless supported by verified projects, experience, certifications, or explicit resume evidence.
2. Distinguish clearly between demonstrated, partially_demonstrated, and missing skills.
3. Classify missing skills by priority: high, medium, or optional.
4. Provide actionable learning resources, a concrete practice/project suggestion, and realistic estimated effort.
5. Do NOT guarantee employment. Output strictly valid JSON matching the schema.
"""


def analyze_skill_gaps(
    db: Session,
    user_id: int,
    ctx: CandidateCareerContext,
    settings: Settings,
    *,
    target_role: str,
    target_id: UUID | None = None,
    force_refresh: bool = False,
) -> tuple[SkillGapAnalysis, bool]:
    """Return (SkillGapAnalysis, cache_hit)."""
    c_hash = ctx.content_hash(target_role)
    if not force_refresh:
        cached = db.scalar(
            select(SkillGapAnalysis)
            .where(SkillGapAnalysis.user_id == user_id, SkillGapAnalysis.content_hash == c_hash)
            .order_by(SkillGapAnalysis.created_at.desc())
            .limit(1)
        )
        if cached is not None:
            return cached, True

    if not settings.is_gemini_configured:
        raise RuntimeError("GEMINI_API_KEY is not configured.")

    demand = compute_skill_demand(db, user_id, target_role=target_role, save_snapshot=False)
    top_market_skills = [
        {"skill": s["skill"], "mentioned_in_pct": s["percentage"], "count": s["count"]}
        for s in demand["skills"][:15]
    ]

    prompt = (
        f"Target role: {target_role}\n"
        f"Observed job-market skills (sample_size={demand['sample_size']}): {json.dumps(top_market_skills)}\n"
        f"Verified candidate data:\n{json.dumps(ctx.to_prompt_dict(), ensure_ascii=False)}"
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
                temperature=0.1,
                response_mime_type="application/json",
                response_schema=SkillGapLLMOutput,
            ),
        )
    except genai_errors.APIError as exc:
        raise RuntimeError(f"Gemini skill-gap analysis failed ({type(exc).__name__}).") from exc

    raw = (getattr(response, "text", None) or "").strip()
    if not raw:
        raise RuntimeError("Gemini returned an empty skill-gap analysis.")
    try:
        parsed = SkillGapLLMOutput.model_validate_json(raw)
    except ValidationError as exc:
        raise RuntimeError("Gemini skill-gap output failed schema validation.") from exc

    row = SkillGapAnalysis(
        user_id=user_id,
        target_id=target_id,
        target_role=target_role[:200],
        content_hash=c_hash,
        demonstrated_skills=[s.model_dump() for s in parsed.demonstrated_skills],
        partially_demonstrated_skills=[s.model_dump() for s in parsed.partially_demonstrated_skills],
        missing_skills=[s.model_dump() for s in parsed.missing_skills],
        summary=parsed.summary,
        generation_model=settings.gemini_model,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row, False
