"""Deterministic job-market skill demand analyzer over real M4/M11 stored jobs."""

from collections import defaultdict
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.career import SkillDemandSnapshot
from app.models.job import Job
from app.services.career_intelligence.career_profile import build_candidate_career_context

# Curated canonical skill dictionary matched strictly against real stored job descriptions/metadata.
_SKILL_PATTERNS: dict[str, re.Pattern[str]] = {
    "Python": re.compile(r"\bpython\b", re.IGNORECASE),
    "JavaScript": re.compile(r"\bjavascript\b", re.IGNORECASE),
    "TypeScript": re.compile(r"\btypescript\b", re.IGNORECASE),
    "Java": re.compile(r"\bjava\b(?!script)", re.IGNORECASE),
    "C++": re.compile(r"\bc\+\+\b", re.IGNORECASE),
    "Go": re.compile(r"\bgolang\b|\bgo\s+(?:developer|engineer|backend)\b", re.IGNORECASE),
    "SQL": re.compile(r"\bsql\b", re.IGNORECASE),
    "FastAPI": re.compile(r"\bfastapi\b", re.IGNORECASE),
    "Django": re.compile(r"\bdjango\b", re.IGNORECASE),
    "Flask": re.compile(r"\bflask\b", re.IGNORECASE),
    "React": re.compile(r"\breact(?:\.js)?\b", re.IGNORECASE),
    "Node.js": re.compile(r"\bnode(?:\.js|js)\b", re.IGNORECASE),
    "Next.js": re.compile(r"\bnext(?:\.js|js)\b", re.IGNORECASE),
    "PostgreSQL": re.compile(r"\bpostgres(?:ql)?\b", re.IGNORECASE),
    "MongoDB": re.compile(r"\bmongodb\b", re.IGNORECASE),
    "Redis": re.compile(r"\bredis\b", re.IGNORECASE),
    "Docker": re.compile(r"\bdocker\b", re.IGNORECASE),
    "Kubernetes": re.compile(r"\bkubernetes\b|\bk8s\b", re.IGNORECASE),
    "AWS": re.compile(r"\baws\b|amazon web services", re.IGNORECASE),
    "GCP": re.compile(r"\bgcp\b|google cloud", re.IGNORECASE),
    "Azure": re.compile(r"\bazure\b", re.IGNORECASE),
    "Git": re.compile(r"\bgit\b", re.IGNORECASE),
    "CI/CD": re.compile(r"\bci/cd\b", re.IGNORECASE),
    "REST API": re.compile(r"\brest(?:ful)?\s*api", re.IGNORECASE),
    "GraphQL": re.compile(r"\bgraphql\b", re.IGNORECASE),
    "Machine Learning": re.compile(r"\bmachine learning\b|\bml\b", re.IGNORECASE),
    "PyTorch": re.compile(r"\bpytorch\b", re.IGNORECASE),
    "TensorFlow": re.compile(r"\btensorflow\b", re.IGNORECASE),
    "LLM / GenAI": re.compile(r"\bllm\b|generative ai|genai|large language model", re.IGNORECASE),
    "System Design": re.compile(r"\bsystem design\b", re.IGNORECASE),
    "Data Structures & Algorithms": re.compile(r"\bdata structures\b|\bdsa\b|\balgorithms\b", re.IGNORECASE),
}


def compute_skill_demand(
    db: Session,
    user_id: int,
    *,
    target_role: str | None = None,
    save_snapshot: bool = False,
) -> dict[str, Any]:
    """Analyze observed skill demand strictly from stored M4/M11 Job rows."""
    jobs = list(
        db.scalars(
            select(Job)
            .where(Job.user_id == user_id)
            .order_by(Job.discovered_at.desc())
            .limit(300)
        ).all()
    )

    if target_role and target_role.strip():
        tokens = [t for t in target_role.lower().split() if len(t) > 2]
        filtered = [
            j for j in jobs if any(tok in f"{j.title} {j.description or ''}".lower() for tok in tokens)
        ]
        if filtered:
            jobs = filtered

    sample_size = len(jobs)
    candidate_ctx = build_candidate_career_context(db, user_id)
    owned_skills = {s.casefold() for s in candidate_ctx.skills}

    if sample_size == 0:
        return {
            "target_role": target_role,
            "sample_size": 0,
            "date_range_start": None,
            "date_range_end": None,
            "sample_warning": "No stored jobs found yet. Run Job Discovery or AI Web Search first.",
            "source_label": "Observed stored job listings (M4/M11)",
            "skills": [],
        }

    dates = [j.discovered_at for j in jobs if j.discovered_at is not None]
    date_start = min(dates) if dates else None
    date_end = max(dates) if dates else None

    counts: dict[str, int] = defaultdict(int)
    titles_by_skill: dict[str, set[str]] = defaultdict(set)
    companies_by_skill: dict[str, set[str]] = defaultdict(set)

    for job in jobs:
        raw_skills = (job.raw_data or {}).get("skills") if isinstance(job.raw_data, dict) else []
        haystack = f"{job.title}\n{job.description or ''}\n{' '.join(str(x) for x in (raw_skills or []))}"
        for skill_name, pattern in _SKILL_PATTERNS.items():
            if pattern.search(haystack):
                counts[skill_name] += 1
                if len(titles_by_skill[skill_name]) < 4:
                    titles_by_skill[skill_name].add(job.title)
                if len(companies_by_skill[skill_name]) < 4:
                    companies_by_skill[skill_name].add(job.company_name)

    skills_data = []
    for skill_name, count in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        in_resume = any(skill_name.casefold() in owned or owned in skill_name.casefold() for owned in owned_skills) if owned_skills else False
        skills_data.append(
            {
                "skill": skill_name,
                "count": count,
                "percentage": round((count / sample_size) * 100.0, 1),
                "example_titles": sorted(titles_by_skill[skill_name]),
                "example_companies": sorted(companies_by_skill[skill_name]),
                "in_confirmed_resume": in_resume,
                "is_potential_gap": not in_resume,
            }
        )

    sample_warning = (
        f"Small sample ({sample_size} jobs): treat percentages as directional observations, not broad market trends."
        if sample_size < 10
        else None
    )

    if save_snapshot:
        db.add(
            SkillDemandSnapshot(
                user_id=user_id,
                target_role=target_role,
                sample_size=sample_size,
                date_range_start=date_start,
                date_range_end=date_end,
                skills_data=skills_data,
            )
        )
        db.commit()

    return {
        "target_role": target_role,
        "sample_size": sample_size,
        "date_range_start": date_start.isoformat() if date_start else None,
        "date_range_end": date_end.isoformat() if date_end else None,
        "sample_warning": sample_warning,
        "source_label": "Observed stored job listings (M4/M11)",
        "skills": skills_data,
    }
