"""Structured application question extraction and strictly verified answer generation."""

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.agent_settings import AgentSettings
from app.models.autonomous_application import (
    ApplicationAnswer,
    ApplicationAttempt,
    ApplicationQuestion,
)
from app.models.job import Job
from app.models.preferences import JobPreferences
from app.models.profile import UserProfile, UserSkill
from app.models.resume import Resume, ResumeExtraction
from app.models.user import User
from app.services.application_profile.answer_intelligence import resolve_application_answer
from app.services.autonomous_application.adapters.base_adapter import ApplicationFormQuestion

SENSITIVE_CATEGORIES = frozenset(
    {"work_authorization", "sponsorship", "legal_declaration", "background_check", "consent"}
)

# Baseline questions verified before ANY submission (ensuring legal/consent safety).
_CORE_QUESTIONS: list[ApplicationFormQuestion] = [
    ApplicationFormQuestion("full_name", "Full name", "personal_info", is_required=True),
    ApplicationFormQuestion("email", "Email address", "personal_info", is_required=True),
    ApplicationFormQuestion("phone", "Phone number", "personal_info", is_required=False),
    ApplicationFormQuestion("education_summary", "Highest education / degree", "education", is_required=False),
    ApplicationFormQuestion("skills_summary", "Relevant technical skills", "skills", is_required=False),
    ApplicationFormQuestion("experience_summary", "Relevant work experience", "experience", is_required=False),
    ApplicationFormQuestion("projects_summary", "Notable technical projects", "projects", is_required=False),
    ApplicationFormQuestion("location_preference", "Current location / relocation preference", "location_preference", is_required=False),
    ApplicationFormQuestion("salary_expectations", "Salary expectations", "salary_expectations", is_required=False),
    ApplicationFormQuestion("availability", "Notice period / earliest start date", "availability", is_required=True),
    ApplicationFormQuestion("work_authorization", "Are you legally authorized to work for this role?", "work_authorization", is_required=True, is_sensitive=True),
    ApplicationFormQuestion("sponsorship", "Will you require visa sponsorship?", "sponsorship", is_required=True, is_sensitive=True),
    ApplicationFormQuestion("background_check", "Do you consent to a standard background check if required?", "background_check", is_required=False, is_sensitive=True),
    ApplicationFormQuestion("legal_consent", "Confirm accuracy of submitted application statements and employer data consent.", "consent", is_required=True, is_sensitive=True),
]


def _resolve_verified_answer(
    q: ApplicationFormQuestion,
    *,
    user: User,
    profile: UserProfile | None,
    skills: list[UserSkill],
    prefs: JobPreferences | None,
    extracted_resume: dict[str, Any],
    policies: dict[str, Any],
) -> tuple[str | None, str, str, bool]:
    """Return (answer_text, source, confidence, needs_user_review). Never invents facts."""
    # Check explicit owner-verified answer policies first (supports legal/work-auth when explicitly saved).
    policy_val = policies.get(q.question_key) or policies.get(q.category)
    if isinstance(policy_val, str) and policy_val.strip():
        return policy_val.strip(), "policy", "verified", False

    # Sensitive/legal questions require explicit owner confirmation if no verified policy exists.
    if q.is_sensitive or q.category in SENSITIVE_CATEGORIES:
        return None, "unresolved", "missing", True

    if q.question_key == "full_name":
        val = (profile.full_name if profile and profile.full_name else None) or (
            (extracted_resume.get("personal_info") or {}).get("full_name")
        )
        if val:
            return str(val).strip(), "profile" if profile and profile.full_name else "resume", "verified", False
        return None, "unresolved", "missing", q.is_required

    if q.question_key == "email":
        return user.email, "profile", "verified", False

    if q.question_key == "phone":
        val = (profile.phone_number if profile and profile.phone_number else None) or (
            (extracted_resume.get("personal_info") or {}).get("phone_number")
        )
        if val:
            return str(val).strip(), "profile" if profile and profile.phone_number else "resume", "verified", False
        return None, "unresolved", "missing", q.is_required

    if q.category == "education":
        if profile and profile.degree:
            parts = [profile.degree]
            if profile.specialization:
                parts.append(f"in {profile.specialization}")
            if profile.university:
                parts.append(f"from {profile.university}")
            if profile.graduation_year:
                parts.append(f"({profile.graduation_year})")
            return " ".join(parts), "profile", "verified", False
        edu_list = extracted_resume.get("education") or []
        if edu_list and isinstance(edu_list[0], dict):
            first = edu_list[0]
            text = " - ".join(str(p) for p in (first.get("degree"), first.get("institution")) if p)
            if text:
                return text, "resume", "verified", False
        return None, "unresolved", "missing", q.is_required

    if q.category == "skills":
        skill_names = [s.skill_name for s in skills if s.skill_name]
        if not skill_names:
            for s_entry in extracted_resume.get("skill_entries") or []:
                if isinstance(s_entry, dict) and s_entry.get("name"):
                    skill_names.append(str(s_entry["name"]))
        if skill_names:
            return ", ".join(skill_names[:20]), "profile" if skills else "resume", "verified", False
        return None, "unresolved", "missing", q.is_required

    if q.category == "experience":
        exp_list = extracted_resume.get("experience") or []
        if exp_list:
            summaries = []
            for exp in exp_list[:3]:
                if isinstance(exp, dict):
                    role = exp.get("role") or ""
                    comp = exp.get("company") or ""
                    dur = exp.get("duration") or ""
                    line = " at ".join(p for p in (role, comp) if p)
                    if dur:
                        line = f"{line} ({dur})"
                    if line:
                        summaries.append(line)
            if summaries:
                return "; ".join(summaries), "resume", "verified", False
        return None, "unresolved", "missing", q.is_required

    if q.category == "projects":
        proj_list = extracted_resume.get("projects") or []
        if proj_list:
            names = [str(p.get("name")) for p in proj_list[:4] if isinstance(p, dict) and p.get("name")]
            if names:
                return ", ".join(names), "resume", "verified", False
        return None, "unresolved", "missing", q.is_required

    if q.category == "location_preference":
        if profile and (profile.city or profile.country):
            loc = ", ".join(p for p in (profile.city, profile.state, profile.country) if p)
            return loc, "profile", "verified", False
        if prefs and prefs.preferred_locations:
            return ", ".join(prefs.preferred_locations), "profile", "verified", False
        return None, "unresolved", "missing", q.is_required

    if q.category == "salary_expectations":
        if prefs and (prefs.minimum_salary or prefs.maximum_salary):
            cur = prefs.salary_currency or ""
            if prefs.minimum_salary and prefs.maximum_salary:
                return f"{cur} {prefs.minimum_salary} - {prefs.maximum_salary}".strip(), "profile", "verified", False
            single = prefs.minimum_salary or prefs.maximum_salary
            return f"{cur} {single}".strip(), "profile", "verified", False
        return None, "unresolved", "missing", q.is_required

    return None, "unresolved", "missing", q.is_required


def build_questions_and_answers(
    db: Session,
    user: User,
    attempt: ApplicationAttempt,
    agent_settings: AgentSettings,
    *,
    adapter_questions: list[ApplicationFormQuestion] | None = None,
) -> int:
    """Populate questions and verified answers for an attempt. Returns count needing user review."""
    profile = db.scalar(select(UserProfile).where(UserProfile.user_id == user.id).limit(1))
    skills = list(db.scalars(select(UserSkill).where(UserSkill.user_id == user.id)).all())
    prefs = db.scalar(select(JobPreferences).where(JobPreferences.user_id == user.id).limit(1))
    job = db.scalar(select(Job).where(Job.id == attempt.job_id).limit(1))
    job_country = job.country if job else None
    job_company = job.company_name if job else None

    extracted_resume: dict[str, Any] = {}
    master = db.scalar(
        select(Resume).where(Resume.user_id == user.id, Resume.is_master_resume.is_(True)).limit(1)
    )
    if master is not None:
        ext = db.scalar(
            select(ResumeExtraction)
            .where(
                ResumeExtraction.resume_id == master.id,
                ResumeExtraction.extraction_status == "confirmed",
            )
            .limit(1)
        )
        if ext and isinstance(ext.extracted_profile, dict):
            extracted_resume = ext.extracted_profile

    policies = agent_settings.verified_answer_policies if isinstance(agent_settings.verified_answer_policies, dict) else {}

    # Clear existing Q&A only if re-extracting cleanly before user confirmation.
    existing_keys = {q.question_key for q in attempt.questions}
    combined = list(_CORE_QUESTIONS)
    if adapter_questions:
        seen = {q.question_key for q in combined}
        for aq in adapter_questions:
            if aq.question_key not in seen:
                combined.append(aq)
                seen.add(aq.question_key)

    for q_spec in combined:
        if q_spec.question_key in existing_keys:
            continue

        # M14.1 Answer Intelligence check first (strictly confirmed answers & genuine referrals).
        ai_res = resolve_application_answer(
            db,
            user.id,
            q_spec.question_text,
            country_code=job_country,
            company_name=job_company,
        )
        if ai_res.status == "answered":
            ans_text = ai_res.answer_text
            ans_source = ai_res.source or "application_profile"
            confidence = "verified"
            needs_review = False
            user_confirmed = True
        elif ai_res.status == "needs_user_confirmation":
            ans_text = ai_res.answer_text
            ans_source = ai_res.source or "application_profile"
            confidence = "unconfirmed"
            needs_review = True
            user_confirmed = False
        else:
            # Fall back to M2/M3 profile, confirmed master resume, or legacy verified policies.
            ans_text, ans_source, confidence, needs_review = _resolve_verified_answer(
                q_spec,
                user=user,
                profile=profile,
                skills=skills,
                prefs=prefs,
                extracted_resume=extracted_resume,
                policies=policies,
            )
            user_confirmed = ans_source == "policy" and not needs_review

        q_row = ApplicationQuestion(
            attempt_id=attempt.id,
            question_key=q_spec.question_key[:120],
            question_text=q_spec.question_text,
            category=q_spec.category[:50],
            is_required=q_spec.is_required,
            is_sensitive=q_spec.is_sensitive or q_spec.category in SENSITIVE_CATEGORIES or ai_res.is_sensitive,
            options=list(q_spec.options),
        )
        db.add(q_row)
        db.flush()

        a_row = ApplicationAnswer(
            question_id=q_row.id,
            attempt_id=attempt.id,
            answer_text=ans_text,
            answer_source=ans_source,
            confidence=confidence,
            needs_user_review=needs_review,
            user_confirmed=user_confirmed,
            confirmed_at=datetime.now(timezone.utc) if user_confirmed else None,
        )
        db.add(a_row)

    db.flush()
    db.refresh(attempt)

    pending_review = 0
    for q_row in attempt.questions:
        if q_row.answer and q_row.answer.needs_user_review and (q_row.is_required or q_row.is_sensitive):
            pending_review += 1
    return pending_review
