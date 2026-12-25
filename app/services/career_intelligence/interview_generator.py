"""Interview prep pack generator and interactive 6-metric mock interview evaluator using Gemini."""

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
from app.models.career import (
    InterviewAnswer,
    InterviewFeedback,
    InterviewQuestion,
    InterviewSession,
)
from app.models.job import Job
from app.services.career_intelligence.career_profile import CandidateCareerContext


class GeneratedQuestionItem(BaseModel):
    category: str = "technical"  # technical | project | hr | company
    difficulty: str = "medium"   # easy | medium | hard
    topic: str = "General"
    question_text: str
    suggested_structure: str = ""
    evaluation_criteria: list[str] = Field(default_factory=list)
    follow_up_questions: list[str] = Field(default_factory=list)


class InterviewPackOutput(BaseModel):
    questions: list[GeneratedQuestionItem] = Field(default_factory=list)


class AnswerEvaluationOutput(BaseModel):
    technical_score: float = Field(ge=0, le=10)
    clarity_score: float = Field(ge=0, le=10)
    structure_score: float = Field(ge=0, le=10)
    relevance_score: float = Field(ge=0, le=10)
    depth_score: float = Field(ge=0, le=10)
    communication_score: float = Field(ge=0, le=10)
    strengths: list[str] = Field(default_factory=list)
    missing_points: list[str] = Field(default_factory=list)
    improvement_suggestions: list[str] = Field(default_factory=list)
    suggested_answer_structure: str = ""


def generate_interview_session(
    db: Session,
    user_id: int,
    ctx: CandidateCareerContext,
    settings: Settings,
    *,
    target_role: str,
    job_id: UUID | None = None,
    session_mode: str = "prep_pack",
    question_count: int = 8,
) -> InterviewSession:
    if not settings.is_gemini_configured:
        raise RuntimeError("GEMINI_API_KEY is not configured.")

    job_desc = ""
    company_name = ""
    if job_id is not None:
        job = db.scalar(select(Job).where(Job.id == job_id, Job.user_id == user_id).limit(1))
        if job is not None:
            target_role = job.title
            company_name = job.company_name
            job_desc = (job.description or "")[:3000]

    prompt = (
        f"Generate {question_count} targeted interview questions for role '{target_role}'"
        + (f" at '{company_name}'" if company_name else "")
        + ".\nInclude a balanced mix of categories: technical, project (grounded ONLY in the candidate's listed projects), hr, and company.\n"
        "NEVER invent experience or project answers the candidate does not have.\n"
        f"Candidate context: {json.dumps(ctx.to_prompt_dict(), ensure_ascii=False)}\n"
        + (f"Job description snippet: <UNTRUSTED_JD>{job_desc}</UNTRUSTED_JD>" if job_desc else "")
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
                system_instruction="You are a fair technical interviewer. Output strictly valid JSON matching the schema.",
                temperature=0.3,
                response_mime_type="application/json",
                response_schema=InterviewPackOutput,
            ),
        )
    except genai_errors.APIError as exc:
        raise RuntimeError(f"Gemini interview generation failed ({type(exc).__name__}).") from exc

    raw = (getattr(response, "text", None) or "").strip()
    try:
        parsed = InterviewPackOutput.model_validate_json(raw)
    except ValidationError as exc:
        raise RuntimeError("Gemini interview questions failed schema validation.") from exc

    session = InterviewSession(
        user_id=user_id,
        job_id=job_id,
        target_role=target_role[:200],
        session_mode=session_mode if session_mode in {"prep_pack", "mock_interview"} else "prep_pack",
        status="active",
        current_question_index=0,
        generation_model=settings.gemini_model,
    )
    db.add(session)
    db.flush()

    for idx, q in enumerate(parsed.questions[:question_count]):
        cat = q.category.strip().lower()
        if cat not in {"technical", "project", "hr", "company"}:
            cat = "technical"
        diff = q.difficulty.strip().lower()
        if diff not in {"easy", "medium", "hard"}:
            diff = "medium"
        db.add(
            InterviewQuestion(
                session_id=session.id,
                category=cat,
                difficulty=diff,
                topic=q.topic[:150],
                question_text=q.question_text,
                suggested_structure=q.suggested_structure,
                evaluation_criteria=q.evaluation_criteria,
                follow_up_questions=q.follow_up_questions,
                order_index=idx,
            )
        )

    db.commit()
    db.refresh(session)
    return session


def submit_mock_answer(
    db: Session,
    user_id: int,
    session_id: UUID,
    question_id: UUID,
    answer_text: str,
    settings: Settings,
) -> tuple[InterviewAnswer, InterviewFeedback, InterviewSession]:
    session = db.scalar(
        select(InterviewSession).where(InterviewSession.id == session_id, InterviewSession.user_id == user_id).limit(1)
    )
    if session is None:
        raise LookupError("Interview session not found.")
    question = next((q for q in session.questions if q.id == question_id), None)
    if question is None:
        raise LookupError("Interview question not found in this session.")
    if not settings.is_gemini_configured:
        raise RuntimeError("GEMINI_API_KEY is not configured.")

    prompt = (
        f"Role: {session.target_role}\n"
        f"Question ({question.category}, {question.difficulty}): {question.question_text}\n"
        f"Evaluation criteria: {json.dumps(question.evaluation_criteria)}\n"
        f"Candidate's answer:\n<CANDIDATE_ANSWER>{answer_text[:4000]}</CANDIDATE_ANSWER>\n"
        "Score each dimension fairly from 0 to 10 and provide constructive strengths, missing_points, improvement_suggestions, and suggested_answer_structure."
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
                system_instruction="You are a constructive technical interviewer evaluating a mock answer. Never modify resume data. Output strictly valid JSON.",
                temperature=0.1,
                response_mime_type="application/json",
                response_schema=AnswerEvaluationOutput,
            ),
        )
    except genai_errors.APIError as exc:
        raise RuntimeError(f"Gemini answer evaluation failed ({type(exc).__name__}).") from exc

    raw = (getattr(response, "text", None) or "").strip()
    try:
        ev = AnswerEvaluationOutput.model_validate_json(raw)
    except ValidationError as exc:
        raise RuntimeError("Gemini evaluation failed schema validation.") from exc

    existing_ans = db.scalar(select(InterviewAnswer).where(InterviewAnswer.question_id == question.id).limit(1))
    if existing_ans is not None:
        existing_ans.answer_text = answer_text
        ans_row = existing_ans
        fb_row = db.scalar(select(InterviewFeedback).where(InterviewFeedback.answer_id == ans_row.id).limit(1))
        if fb_row is not None:
            for k, v in ev.model_dump().items():
                setattr(fb_row, k, v)
        else:
            fb_row = InterviewFeedback(answer_id=ans_row.id, session_id=session.id, **ev.model_dump())
            db.add(fb_row)
    else:
        ans_row = InterviewAnswer(question_id=question.id, session_id=session.id, answer_text=answer_text)
        db.add(ans_row)
        db.flush()
        fb_row = InterviewFeedback(answer_id=ans_row.id, session_id=session.id, **ev.model_dump())
        db.add(fb_row)

    # Advance session progress & compute overall feedback once all questions are answered.
    db.flush()
    db.refresh(session)
    answered_count = sum(1 for q in session.questions if q.answer is not None)
    session.current_question_index = min(answered_count, max(0, len(session.questions) - 1))
    if answered_count >= len(session.questions) and len(session.questions) > 0:
        session.status = "completed"
        fbs = [q.answer.feedback for q in session.questions if q.answer and q.answer.feedback]
        if fbs:
            session.overall_feedback = {
                "questions_evaluated": len(fbs),
                "avg_technical": round(sum(f.technical_score for f in fbs) / len(fbs), 1),
                "avg_clarity": round(sum(f.clarity_score for f in fbs) / len(fbs), 1),
                "avg_structure": round(sum(f.structure_score for f in fbs) / len(fbs), 1),
                "avg_relevance": round(sum(f.relevance_score for f in fbs) / len(fbs), 1),
                "avg_depth": round(sum(f.depth_score for f in fbs) / len(fbs), 1),
                "avg_communication": round(sum(f.communication_score for f in fbs) / len(fbs), 1),
            }

    db.commit()
    db.refresh(ans_row)
    db.refresh(fb_row)
    db.refresh(session)
    return ans_row, fb_row, session
