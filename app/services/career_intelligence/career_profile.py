"""Personalized career profile assembly strictly from verified M2/M3 owner data."""

from dataclasses import dataclass, field
from hashlib import sha256
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.career import CareerProfile, CareerTarget
from app.models.preferences import JobPreferences
from app.models.profile import UserProfile, UserSkill
from app.models.resume import Resume, ResumeExtraction


@dataclass(frozen=True)
class CandidateCareerContext:
    """Secret-free, verified candidate snapshot used for M12 Gemini analysis."""

    has_confirmed_resume: bool
    resume_id: int | None
    skills: list[str] = field(default_factory=list)
    education: str | None = None
    graduation_year: int | None = None
    current_status: str | None = None
    projects: list[dict[str, Any]] = field(default_factory=list)
    experience: list[dict[str, Any]] = field(default_factory=list)
    certifications: list[str] = field(default_factory=list)
    preferred_roles: list[str] = field(default_factory=list)
    preferred_locations: list[str] = field(default_factory=list)
    preferred_industries: list[str] = field(default_factory=list)
    long_term_goals: str | None = None
    include_internships: bool = True
    include_fresher: bool = True

    def content_hash(self, target_role: str) -> str:
        payload = {
            "role": target_role.casefold().strip(),
            "skills": sorted(s.casefold() for s in self.skills),
            "projects": [str(p.get("name", "")) for p in self.projects if isinstance(p, dict)],
            "experience": [str(e.get("role", "")) for e in self.experience if isinstance(e, dict)],
            "education": self.education,
        }
        return sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()

    def to_prompt_dict(self) -> dict[str, Any]:
        return {
            "education": self.education,
            "graduation_year": self.graduation_year,
            "current_status": self.current_status,
            "confirmed_skills": self.skills[:40],
            "projects": self.projects[:8],
            "experience": self.experience[:6],
            "certifications": self.certifications[:10],
            "preferred_roles": self.preferred_roles[:10],
            "preferred_locations": self.preferred_locations[:10],
            "preferred_industries": self.preferred_industries[:10],
            "long_term_goals": self.long_term_goals,
        }


def get_or_create_career_profile(db: Session, user_id: int) -> CareerProfile:
    record = db.scalar(select(CareerProfile).where(CareerProfile.user_id == user_id).limit(1))
    if record is None:
        record = CareerProfile(user_id=user_id)
        db.add(record)
        db.commit()
        db.refresh(record)
    return record


def build_candidate_career_context(db: Session, user_id: int) -> CandidateCareerContext:
    """Assemble candidate context strictly from M2 profile/skills/prefs + confirmed M3 master resume."""
    career_prof = get_or_create_career_profile(db, user_id)
    profile = db.scalar(select(UserProfile).where(UserProfile.user_id == user_id).limit(1))
    prefs = db.scalar(select(JobPreferences).where(JobPreferences.user_id == user_id).limit(1))
    db_skills = list(db.scalars(select(UserSkill).where(UserSkill.user_id == user_id)).all())
    targets = list(
        db.scalars(select(CareerTarget).where(CareerTarget.user_id == user_id, CareerTarget.is_active.is_(True))).all()
    )

    skill_set: dict[str, str] = {}
    for s in db_skills:
        if s.skill_name and s.skill_name.strip():
            skill_set[s.skill_name.strip().casefold()] = s.skill_name.strip()

    has_confirmed = False
    resume_id: int | None = None
    projects: list[dict[str, Any]] = []
    experience: list[dict[str, Any]] = []
    certs: list[str] = list(profile.certifications or []) if profile else []

    master = db.scalar(
        select(Resume).where(Resume.user_id == user_id, Resume.is_master_resume.is_(True)).limit(1)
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
            has_confirmed = True
            resume_id = master.id
            ep = ext.extracted_profile
            for entry in ep.get("skill_entries") or []:
                name = entry.get("name") if isinstance(entry, dict) else (entry if isinstance(entry, str) else None)
                if name and str(name).strip():
                    skill_set.setdefault(str(name).strip().casefold(), str(name).strip())
            projects = [p for p in (ep.get("projects") or []) if isinstance(p, dict)]
            experience = [e for e in (ep.get("experience") or []) if isinstance(e, dict)]
            for c in ep.get("certifications") or []:
                c_name = c.get("name") if isinstance(c, dict) else (c if isinstance(c, str) else None)
                if c_name and str(c_name).strip() and str(c_name).strip() not in certs:
                    certs.append(str(c_name).strip())

    education = None
    if profile and (profile.degree or profile.university):
        parts = [p for p in (profile.degree, profile.specialization, profile.university) if p]
        education = " — ".join(parts)

    roles = [t.role_name for t in targets] or (list(prefs.desired_roles) if prefs and prefs.desired_roles else [])
    return CandidateCareerContext(
        has_confirmed_resume=has_confirmed,
        resume_id=resume_id,
        skills=sorted(skill_set.values()),
        education=education,
        graduation_year=profile.graduation_year if profile else None,
        current_status=profile.current_status if profile else None,
        projects=projects,
        experience=experience,
        certifications=certs,
        preferred_roles=roles,
        preferred_locations=list(prefs.preferred_locations) if prefs and prefs.preferred_locations else [],
        preferred_industries=list(career_prof.preferred_industries or []),
        long_term_goals=career_prof.long_term_goals,
        include_internships=career_prof.include_internships,
        include_fresher=career_prof.include_fresher,
    )
