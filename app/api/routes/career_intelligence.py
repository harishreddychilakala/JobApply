"""Authenticated API routes for Milestone 12 Career Intelligence & Strategic Job Preparation."""

from datetime import date
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.core.config import Settings, get_settings
from app.database.session import get_db
from app.models.career import (
    CareerRoadmap,
    CareerTarget,
    CompanyResearch,
    InterviewSession,
    LearningGoal,
    SkillGapAnalysis,
)
from app.models.user import User
from app.services.career_intelligence.career_engine import get_career_overview
from app.services.career_intelligence.career_profile import (
    build_candidate_career_context,
    get_or_create_career_profile,
)
from app.services.career_intelligence.company_research import research_company_online
from app.services.career_intelligence.interview_generator import (
    generate_interview_session,
    submit_mock_answer,
)
from app.services.career_intelligence.learning_planner import (
    create_learning_goal,
    log_learning_activity,
    update_learning_goal,
)
from app.services.career_intelligence.market_analyzer import compute_skill_demand
from app.services.career_intelligence.roadmap_generator import (
    generate_career_roadmap,
    toggle_milestone_completion,
)
from app.services.career_intelligence.skill_gap_analyzer import analyze_skill_gaps

router = APIRouter(prefix="/career", tags=["Career Intelligence"])


class CareerProfileUpdate(BaseModel):
    long_term_goals: str | None = None
    preferred_industries: list[str] = Field(default_factory=list)
    target_timeline_months: int = Field(default=6, ge=1, le=60)
    include_internships: bool = True
    include_fresher: bool = True


class CareerTargetCreate(BaseModel):
    role_name: str = Field(min_length=2, max_length=200)
    category: str | None = None
    priority: int = Field(default=1, ge=1, le=10)
    target_timeline_months: int = Field(default=6, ge=1, le=60)
    is_active: bool = True
    notes: str | None = None


class RoadmapGenerateRequest(BaseModel):
    target_role: str = Field(min_length=2, max_length=200)
    target_id: UUID | None = None
    timeline_months: int = Field(default=6, ge=1, le=36)


class RoadmapUpdateRequest(BaseModel):
    status: str | None = None  # active | paused | completed | archived


class MilestoneCompleteRequest(BaseModel):
    completed: bool = True


class SkillAnalyzeRequest(BaseModel):
    target_role: str = Field(min_length=2, max_length=200)
    target_id: UUID | None = None
    force_refresh: bool = False


class CompanyResearchRequest(BaseModel):
    company_name: str = Field(min_length=1, max_length=255)
    target_role: str | None = None
    force_refresh: bool = False


class CompanySaveRequest(BaseModel):
    is_saved: bool = True
    is_target: bool = False


class InterviewGenerateRequest(BaseModel):
    target_role: str = Field(min_length=2, max_length=200)
    job_id: UUID | None = None
    session_mode: str = "prep_pack"  # prep_pack | mock_interview
    question_count: int = Field(default=6, ge=3, le=15)


class InterviewAnswerSubmitRequest(BaseModel):
    question_id: UUID
    answer_text: str = Field(min_length=5, max_length=5000)


class LearningGoalCreate(BaseModel):
    skill_name: str = Field(min_length=1, max_length=120)
    title: str = Field(min_length=2, max_length=250)
    roadmap_id: UUID | None = None
    status: str = "not_started"
    resources: list[str] = Field(default_factory=list)
    linked_project: str | None = None
    notes: str | None = None
    target_date: date | None = None


class LearningGoalUpdate(BaseModel):
    skill_name: str | None = None
    title: str | None = None
    status: str | None = None
    completion_percent: float | None = Field(default=None, ge=0, le=100)
    resources: list[str] | None = None
    linked_project: str | None = None
    notes: str | None = None
    manual_proficiency_confirmed: bool | None = None
    target_date: date | None = None


class LearningActivityCreate(BaseModel):
    goal_id: UUID
    activity_type: str = "exercise"
    description: str = Field(min_length=2, max_length=2000)
    notes: str | None = None


def _serialize_roadmap(r: CareerRoadmap) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "target_id": str(r.target_id) if r.target_id else None,
        "target_role": r.target_role,
        "version_number": r.version_number,
        "status": r.status,
        "current_assessment": r.current_assessment,
        "required_skills": r.required_skills,
        "existing_strengths": r.existing_strengths,
        "skill_gaps": r.skill_gaps,
        "recommended_projects": r.recommended_projects,
        "suggested_certifications": r.suggested_certifications,
        "progress_percent": r.progress_percent,
        "generation_model": r.generation_model,
        "created_at": r.created_at.isoformat(),
        "milestones": [
            {
                "id": str(m.id),
                "phase": m.phase,
                "order_index": m.order_index,
                "title": m.title,
                "description": m.description,
                "skills_covered": m.skills_covered,
                "exercises": m.exercises,
                "estimated_period": m.estimated_period,
                "is_completed": m.is_completed,
                "completed_at": m.completed_at.isoformat() if m.completed_at else None,
            }
            for m in r.milestones
        ],
    }


def _serialize_company(c: CompanyResearch) -> dict[str, Any]:
    return {
        "id": str(c.id),
        "company_name": c.company_name,
        "overview": c.overview,
        "industry": c.industry,
        "career_page_url": c.career_page_url,
        "engineering_teams": c.engineering_teams,
        "technologies": c.technologies,
        "internship_opportunities": c.internship_opportunities,
        "entry_level_opportunities": c.entry_level_opportunities,
        "hiring_locations": c.hiring_locations,
        "interview_notes": c.interview_notes,
        "interview_notes_disclaimer": "Unverified public community information — confirm directly with employer.",
        "source_urls": c.source_urls,
        "research_provider": c.research_provider,
        "is_saved": c.is_saved,
        "is_target": c.is_target,
        "researched_at": c.researched_at.isoformat(),
    }


def _serialize_interview_session(s: InterviewSession) -> dict[str, Any]:
    return {
        "id": str(s.id),
        "job_id": str(s.job_id) if s.job_id else None,
        "target_role": s.target_role,
        "session_mode": s.session_mode,
        "status": s.status,
        "current_question_index": s.current_question_index,
        "overall_feedback": s.overall_feedback,
        "generation_model": s.generation_model,
        "created_at": s.created_at.isoformat(),
        "questions": [
            {
                "id": str(q.id),
                "category": q.category,
                "difficulty": q.difficulty,
                "topic": q.topic,
                "question_text": q.question_text,
                "suggested_structure": q.suggested_structure,
                "evaluation_criteria": q.evaluation_criteria,
                "follow_up_questions": q.follow_up_questions,
                "order_index": q.order_index,
                "answer": (
                    {
                        "id": str(q.answer.id),
                        "answer_text": q.answer.answer_text,
                        "submitted_at": q.answer.submitted_at.isoformat(),
                        "feedback": (
                            {
                                "technical_score": q.answer.feedback.technical_score,
                                "clarity_score": q.answer.feedback.clarity_score,
                                "structure_score": q.answer.feedback.structure_score,
                                "relevance_score": q.answer.feedback.relevance_score,
                                "depth_score": q.answer.feedback.depth_score,
                                "communication_score": q.answer.feedback.communication_score,
                                "strengths": q.answer.feedback.strengths,
                                "missing_points": q.answer.feedback.missing_points,
                                "improvement_suggestions": q.answer.feedback.improvement_suggestions,
                                "suggested_answer_structure": q.answer.feedback.suggested_answer_structure,
                            }
                            if q.answer.feedback
                            else None
                        ),
                    }
                    if q.answer
                    else None
                ),
            }
            for q in s.questions
        ],
    }


def _serialize_goal(g: LearningGoal) -> dict[str, Any]:
    return {
        "id": str(g.id),
        "roadmap_id": str(g.roadmap_id) if g.roadmap_id else None,
        "skill_name": g.skill_name,
        "title": g.title,
        "status": g.status,
        "completion_percent": g.completion_percent,
        "resources": g.resources,
        "linked_project": g.linked_project,
        "notes": g.notes,
        "manual_proficiency_confirmed": g.manual_proficiency_confirmed,
        "target_date": g.target_date.isoformat() if g.target_date else None,
        "activities": [
            {
                "id": str(a.id),
                "activity_type": a.activity_type,
                "description": a.description,
                "notes": a.notes,
                "completed_at": a.completed_at.isoformat(),
            }
            for a in g.activities
        ],
    }


@router.get("/overview")
def read_overview(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    return get_career_overview(db, current_user.id)


@router.get("/profile")
def read_career_profile(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    prof = get_or_create_career_profile(db, current_user.id)
    ctx = build_candidate_career_context(db, current_user.id)
    return {
        "long_term_goals": prof.long_term_goals,
        "preferred_industries": prof.preferred_industries,
        "target_timeline_months": prof.target_timeline_months,
        "include_internships": prof.include_internships,
        "include_fresher": prof.include_fresher,
        "has_confirmed_resume": ctx.has_confirmed_resume,
        "confirmed_skills_count": len(ctx.skills),
        "education": ctx.education,
        "graduation_year": ctx.graduation_year,
    }


@router.put("/profile")
def save_career_profile(
    payload: CareerProfileUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    prof = get_or_create_career_profile(db, current_user.id)
    for k, v in payload.model_dump().items():
        setattr(prof, k, v)
    db.commit()
    db.refresh(prof)
    return read_career_profile(current_user, db)


@router.get("/targets")
def list_targets(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = list(
        db.scalars(select(CareerTarget).where(CareerTarget.user_id == current_user.id).order_by(CareerTarget.priority.asc())).all()
    )
    return [
        {
            "id": str(t.id),
            "role_name": t.role_name,
            "category": t.category,
            "priority": t.priority,
            "target_timeline_months": t.target_timeline_months,
            "is_active": t.is_active,
            "notes": t.notes,
        }
        for t in rows
    ]


@router.post("/targets", status_code=status.HTTP_201_CREATED)
def create_target(
    payload: CareerTargetCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    existing = db.scalar(
        select(CareerTarget).where(CareerTarget.user_id == current_user.id, CareerTarget.role_name == payload.role_name.strip()).limit(1)
    )
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Target role already exists.")
    t = CareerTarget(user_id=current_user.id, **payload.model_dump())
    t.role_name = t.role_name.strip()
    db.add(t)
    db.commit()
    db.refresh(t)
    return {"id": str(t.id), "role_name": t.role_name, "category": t.category, "priority": t.priority, "is_active": t.is_active}


@router.put("/targets/{target_id}")
def update_target(
    target_id: UUID,
    payload: CareerTargetCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    t = db.scalar(select(CareerTarget).where(CareerTarget.id == target_id, CareerTarget.user_id == current_user.id).limit(1))
    if t is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Career target not found.")
    for k, v in payload.model_dump().items():
        setattr(t, k, v)
    db.commit()
    db.refresh(t)
    return {"id": str(t.id), "role_name": t.role_name, "category": t.category, "priority": t.priority, "is_active": t.is_active}


@router.delete("/targets/{target_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_target(
    target_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    t = db.scalar(select(CareerTarget).where(CareerTarget.id == target_id, CareerTarget.user_id == current_user.id).limit(1))
    if t is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Career target not found.")
    db.delete(t)
    db.commit()


# --- Roadmaps ---
@router.post("/roadmaps/generate", status_code=status.HTTP_201_CREATED)
def generate_roadmap(
    payload: RoadmapGenerateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    ctx = build_candidate_career_context(db, current_user.id)
    try:
        rm = generate_career_roadmap(
            db, current_user.id, ctx, settings,
            target_role=payload.target_role,
            target_id=payload.target_id,
            timeline_months=payload.timeline_months,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    return _serialize_roadmap(rm)


@router.get("/roadmaps")
def list_roadmaps(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = list(
        db.scalars(select(CareerRoadmap).where(CareerRoadmap.user_id == current_user.id).order_by(CareerRoadmap.created_at.desc())).all()
    )
    return [_serialize_roadmap(r) for r in rows]


@router.get("/roadmaps/{roadmap_id}")
def get_roadmap(roadmap_id: UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    r = db.scalar(select(CareerRoadmap).where(CareerRoadmap.id == roadmap_id, CareerRoadmap.user_id == current_user.id).limit(1))
    if r is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Roadmap not found.")
    return _serialize_roadmap(r)


@router.put("/roadmaps/{roadmap_id}")
def update_roadmap(
    roadmap_id: UUID,
    payload: RoadmapUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    r = db.scalar(select(CareerRoadmap).where(CareerRoadmap.id == roadmap_id, CareerRoadmap.user_id == current_user.id).limit(1))
    if r is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Roadmap not found.")
    if payload.status in {"active", "paused", "completed", "archived"}:
        r.status = payload.status
    db.commit()
    db.refresh(r)
    return _serialize_roadmap(r)


@router.post("/roadmaps/{roadmap_id}/milestones/{milestone_id}/complete")
def complete_milestone(
    roadmap_id: UUID,
    milestone_id: UUID,
    payload: MilestoneCompleteRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    done = payload.completed if payload is not None else True
    rm = toggle_milestone_completion(db, current_user.id, roadmap_id, milestone_id, done)
    if rm is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Roadmap or milestone not found.")
    return _serialize_roadmap(rm)


# --- Skill Intelligence ---
@router.post("/skills/analyze")
def run_skill_gap_analysis(
    payload: SkillAnalyzeRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    ctx = build_candidate_career_context(db, current_user.id)
    try:
        analysis, cache_hit = analyze_skill_gaps(
            db, current_user.id, ctx, settings,
            target_role=payload.target_role,
            target_id=payload.target_id,
            force_refresh=payload.force_refresh,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    return {
        "id": str(analysis.id),
        "target_role": analysis.target_role,
        "cache_hit": cache_hit,
        "demonstrated_skills": analysis.demonstrated_skills,
        "partially_demonstrated_skills": analysis.partially_demonstrated_skills,
        "missing_skills": analysis.missing_skills,
        "summary": analysis.summary,
        "generation_model": analysis.generation_model,
        "created_at": analysis.created_at.isoformat(),
    }


@router.get("/skills/gaps")
def list_skill_gaps(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = list(
        db.scalars(select(SkillGapAnalysis).where(SkillGapAnalysis.user_id == current_user.id).order_by(SkillGapAnalysis.created_at.desc()).limit(10)).all()
    )
    return [
        {
            "id": str(a.id),
            "target_role": a.target_role,
            "demonstrated_skills": a.demonstrated_skills,
            "partially_demonstrated_skills": a.partially_demonstrated_skills,
            "missing_skills": a.missing_skills,
            "summary": a.summary,
            "generation_model": a.generation_model,
            "created_at": a.created_at.isoformat(),
        }
        for a in rows
    ]


@router.get("/skills/demand")
def read_skill_demand(
    target_role: str | None = Query(default=None),
    save_snapshot: bool = Query(default=False),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return compute_skill_demand(db, current_user.id, target_role=target_role, save_snapshot=save_snapshot)


# --- Company Intelligence ---
@router.post("/companies/research")
async def research_company(
    payload: CompanyResearchRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    try:
        record, cache_hit = await research_company_online(
            db, current_user.id, payload.company_name, settings,
            target_role=payload.target_role,
            force_refresh=payload.force_refresh,
        )
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    data = _serialize_company(record)
    data["cache_hit"] = cache_hit
    return data


@router.get("/companies")
def list_companies(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = list(
        db.scalars(select(CompanyResearch).where(CompanyResearch.user_id == current_user.id).order_by(CompanyResearch.researched_at.desc()).limit(50)).all()
    )
    return [_serialize_company(c) for c in rows]


@router.get("/companies/{company_id}")
def get_company(company_id: UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    c = db.scalar(select(CompanyResearch).where(CompanyResearch.id == company_id, CompanyResearch.user_id == current_user.id).limit(1))
    if c is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Company research record not found.")
    return _serialize_company(c)


@router.post("/companies/{company_id}/save")
def save_company(
    company_id: UUID,
    payload: CompanySaveRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    c = db.scalar(select(CompanyResearch).where(CompanyResearch.id == company_id, CompanyResearch.user_id == current_user.id).limit(1))
    if c is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Company research record not found.")
    c.is_saved = payload.is_saved
    c.is_target = payload.is_target
    db.commit()
    db.refresh(c)
    return _serialize_company(c)


# --- Interviews ---
@router.post("/interviews/generate", status_code=status.HTTP_201_CREATED)
@router.post("/interviews/sessions", status_code=status.HTTP_201_CREATED)
def create_interview(
    payload: InterviewGenerateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    ctx = build_candidate_career_context(db, current_user.id)
    try:
        sess = generate_interview_session(
            db, current_user.id, ctx, settings,
            target_role=payload.target_role,
            job_id=payload.job_id,
            session_mode=payload.session_mode,
            question_count=payload.question_count,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    return _serialize_interview_session(sess)


@router.get("/interviews/sessions")
def list_interviews(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = list(
        db.scalars(select(InterviewSession).where(InterviewSession.user_id == current_user.id).order_by(InterviewSession.created_at.desc()).limit(25)).all()
    )
    return [_serialize_interview_session(s) for s in rows]


@router.get("/interviews/sessions/{session_id}")
def get_interview(session_id: UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    s = db.scalar(select(InterviewSession).where(InterviewSession.id == session_id, InterviewSession.user_id == current_user.id).limit(1))
    if s is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Interview session not found.")
    return _serialize_interview_session(s)


@router.post("/interviews/sessions/{session_id}/answer")
def answer_interview_question(
    session_id: UUID,
    payload: InterviewAnswerSubmitRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    try:
        _ans, _fb, sess = submit_mock_answer(
            db, current_user.id, session_id, payload.question_id, payload.answer_text, settings
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    return _serialize_interview_session(sess)


@router.get("/interviews/sessions/{session_id}/feedback")
def get_interview_feedback(session_id: UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    s = db.scalar(select(InterviewSession).where(InterviewSession.id == session_id, InterviewSession.user_id == current_user.id).limit(1))
    if s is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Interview session not found.")
    return {
        "session_id": str(s.id),
        "status": s.status,
        "overall_feedback": s.overall_feedback,
        "questions": _serialize_interview_session(s)["questions"],
    }


# --- Learning Tracker ---
@router.get("/learning/goals")
def list_learning_goals(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = list(
        db.scalars(select(LearningGoal).where(LearningGoal.user_id == current_user.id).order_by(LearningGoal.updated_at.desc())).all()
    )
    return [_serialize_goal(g) for g in rows]


@router.post("/learning/goals", status_code=status.HTTP_201_CREATED)
def add_learning_goal(
    payload: LearningGoalCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    g = create_learning_goal(db, current_user.id, **payload.model_dump())
    return _serialize_goal(g)


@router.put("/learning/goals/{goal_id}")
def edit_learning_goal(
    goal_id: UUID,
    payload: LearningGoalUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    g = update_learning_goal(db, current_user.id, goal_id, payload.model_dump(exclude_unset=True))
    if g is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Learning goal not found.")
    return _serialize_goal(g)


@router.post("/learning/activities", status_code=status.HTTP_201_CREATED)
def add_learning_activity(
    payload: LearningActivityCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    act = log_learning_activity(
        db, current_user.id, payload.goal_id,
        activity_type=payload.activity_type,
        description=payload.description,
        notes=payload.notes,
    )
    if act is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Learning goal not found.")
    return {"id": str(act.id), "goal_id": str(act.goal_id), "activity_type": act.activity_type, "description": act.description, "completed_at": act.completed_at.isoformat()}
