"""Deterministic, explainable 0–100 job match scoring with configurable weights."""

from dataclasses import dataclass
import re
from typing import Any

from app.core.config import Settings
from app.models.job import Job
from app.models.preferences import JobPreferences
from app.models.profile import UserProfile
from app.schemas.resume import ExtractedResumeProfile
from app.services.job_matching.requirement_extraction import ExtractedJobRequirements
from app.services.job_matching.skill_gap_service import SkillGapReport, normalize_skill_token

_WORD_RE = re.compile(r"[a-z0-9+#.]{3,}")
_STOP_WORDS = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "are", "you", "your",
        "will", "have", "has", "our", "team", "work", "working", "role", "ability",
        "strong", "experience", "knowledge", "using", "across", "build", "building",
        "including", "into", "their", "they", "about", "more", "than", "other",
    }
)


@dataclass(frozen=True)
class VerifiedCandidateContext:
    """Verified candidate facts gathered strictly from confirmed master resume + M2 profile."""

    resume_id: int
    resume_extraction_id: int
    resume_filename: str
    confirmed_resume: ExtractedResumeProfile
    profile: UserProfile | None
    preferences: JobPreferences | None
    verified_skills: list[str]
    estimated_experience_years: float
    experience_roles: list[str]
    project_texts: list[str]
    education_texts: list[str]
    input_fingerprint_seed: str


@dataclass(frozen=True)
class ScoreResult:
    overall_score: float
    score_breakdown: dict[str, dict[str, Any]]
    explanation: str


def _extract_keywords(texts: list[str]) -> set[str]:
    tokens: set[str] = set()
    for text in texts:
        for word in _WORD_RE.findall((text or "").lower()):
            if word not in _STOP_WORDS:
                tokens.add(word)
    return tokens


def _normalized_weights(settings: Settings) -> dict[str, float]:
    raw = {
        "technical_skills": settings.match_weight_skills,
        "experience": settings.match_weight_experience,
        "projects": settings.match_weight_projects,
        "education": settings.match_weight_education,
        "role_alignment": settings.match_weight_role_alignment,
        "preferences": settings.match_weight_preferences,
    }
    total = sum(raw.values())
    if total <= 0:
        return {
            "technical_skills": 0.35,
            "experience": 0.20,
            "projects": 0.15,
            "education": 0.10,
            "role_alignment": 0.15,
            "preferences": 0.05,
        }
    return {k: v / total for k, v in raw.items()}


def _score_skills(gap: SkillGapReport) -> tuple[float, str]:
    req_total = gap.required_total
    pref_total = gap.preferred_total
    transferable_targets = {t["target_skill"].lower() for t in gap.transferable_skills}

    if req_total == 0 and pref_total == 0:
        return 0.5, "Job description did not list explicit required or preferred technical skills."

    req_trans_bonus = sum(
        0.35 for s in gap.missing_required_skills if s.lower() in transferable_targets
    )
    pref_trans_bonus = sum(
        0.35 for s in gap.missing_preferred_skills if s.lower() in transferable_targets
    )

    if req_total > 0 and pref_total > 0:
        req_ratio = min(1.0, (gap.required_matched_count + req_trans_bonus) / req_total)
        pref_ratio = min(1.0, (gap.preferred_matched_count + pref_trans_bonus) / pref_total)
        ratio = 0.80 * req_ratio + 0.20 * pref_ratio
        evidence = (
            f"Matched {gap.required_matched_count}/{req_total} required skills and "
            f"{gap.preferred_matched_count}/{pref_total} preferred skills."
        )
    elif req_total > 0:
        ratio = min(1.0, (gap.required_matched_count + req_trans_bonus) / req_total)
        evidence = f"Matched {gap.required_matched_count}/{req_total} required skills."
    else:
        ratio = min(1.0, (gap.preferred_matched_count + pref_trans_bonus) / pref_total)
        evidence = f"Matched {gap.preferred_matched_count}/{pref_total} preferred skills (no mandatory skills listed)."

    if gap.transferable_skills:
        evidence += f" {len(gap.transferable_skills)} transferable skill match(es) credited partially."
    return ratio, evidence


def _score_experience(
    candidate: VerifiedCandidateContext,
    requirements: ExtractedJobRequirements,
) -> tuple[float, str]:
    req_years = requirements.required_experience_years
    cand_years = candidate.estimated_experience_years
    exp_count = len(candidate.confirmed_resume.experience)

    if req_years is None:
        if exp_count > 0:
            return 0.7, f"Job specifies no exact years; candidate lists {exp_count} verified experience entry/entries."
        return 0.5, "Job specifies no exact years; candidate resume lists no prior work experience entries."

    if req_years == 0:
        return 1.0, "Entry-level / 0 years required; requirement satisfied."

    if cand_years <= 0:
        return 0.15, f"Role asks for {req_years:g}+ year(s); no quantified work duration verified on resume."

    ratio = min(1.0, cand_years / req_years)
    return (
        ratio,
        f"Estimated verified experience (~{cand_years:.1f} yrs) vs. {req_years:g}+ yrs requested.",
    )


def _score_projects(
    candidate: VerifiedCandidateContext,
    requirements: ExtractedJobRequirements,
) -> tuple[float, str]:
    if not candidate.project_texts:
        return 0.25, "No projects listed in confirmed master resume."

    target_skills = {
        normalize_skill_token(s)
        for s in (requirements.required_skills + requirements.preferred_skills)
        if s.strip()
    }
    resp_keywords = _extract_keywords(requirements.responsibilities + [requirements.job_title or ""])
    project_blob = " ".join(candidate.project_texts).lower()
    project_tokens = _extract_keywords(candidate.project_texts)

    skill_hits = sum(1 for tok in target_skills if tok and tok in project_blob)
    if target_skills:
        ratio = min(1.0, skill_hits / max(1, min(len(target_skills), 6)))
        return ratio, f"Verified projects reference {skill_hits} skill(s) listed in the job requirements."

    overlap = len(project_tokens.intersection(resp_keywords))
    if resp_keywords:
        ratio = min(1.0, overlap / max(1, min(len(resp_keywords), 8)))
        return ratio, f"Verified projects share {overlap} domain keyword(s) with job responsibilities."

    return 0.5, "Insufficient job detail to compare projects precisely."


def _score_education(
    candidate: VerifiedCandidateContext,
    requirements: ExtractedJobRequirements,
) -> tuple[float, str]:
    if not requirements.education_requirements:
        return 0.7 if candidate.education_texts else 0.5, "No specific education requirement stated by the job."
    if not candidate.education_texts:
        return 0.2, "Job specifies education requirements, but no education is recorded in the verified profile."

    req_text = " ".join(requirements.education_requirements).lower()
    cand_text = " ".join(candidate.education_texts).lower()

    degree_groups = [
        ("bachelor", ("b.tech", "b.e", "b.s", "b.sc", "bachelor", "bs ", "be ", "undergraduate")),
        ("master", ("m.tech", "m.s", "m.sc", "master", "mba", "ms ")),
        ("phd", ("phd", "doctorate")),
    ]
    matched_degree = False
    for _label, aliases in degree_groups:
        if any(a in req_text for a in aliases) and any(a in cand_text for a in aliases):
            matched_degree = True
            break

    # Master/PhD also satisfies Bachelor requirement when explicit.
    if not matched_degree and any(a in req_text for a in degree_groups[0][1]):
        if any(a in cand_text for a in degree_groups[1][1]) or any(
            a in cand_text for a in degree_groups[2][1]
        ):
            matched_degree = True

    cs_terms = ("computer science", "software", "engineering", "information technology", "data science")
    field_overlap = any(term in req_text and term in cand_text for term in cs_terms)

    if matched_degree and field_overlap:
        return 1.0, "Verified degree and field match stated education requirements."
    if matched_degree:
        return 0.8, "Verified degree level matches stated requirement; check specialization wording."
    if field_overlap:
        return 0.65, "Related field of study detected; verify exact degree requirement manually."
    return 0.4, "Candidate education differs from or does not clearly match stated education requirement."


def _score_role_alignment(
    candidate: VerifiedCandidateContext,
    job: Job,
    requirements: ExtractedJobRequirements,
) -> tuple[float, str]:
    job_tokens = _extract_keywords(
        [job.title, requirements.job_title or ""] + requirements.responsibilities
    )
    cand_texts = list(candidate.experience_roles)
    if candidate.preferences and candidate.preferences.desired_roles:
        cand_texts.extend(candidate.preferences.desired_roles)
    if candidate.project_texts:
        cand_texts.extend(candidate.project_texts[:4])
    cand_tokens = _extract_keywords(cand_texts)

    if not job_tokens or not cand_tokens:
        return 0.5, "Insufficient title/responsibility detail for role alignment comparison."

    overlap = sorted(job_tokens.intersection(cand_tokens))
    ratio = min(1.0, len(overlap) / max(1, min(len(job_tokens), 8)))
    sample = ", ".join(overlap[:5])
    if sample:
        return ratio, f"Role & responsibility keyword alignment ({sample})."
    return ratio, "Limited direct keyword overlap between target roles and job responsibilities."


def _score_preferences(
    candidate: VerifiedCandidateContext,
    job: Job,
) -> tuple[float, str]:
    prefs = candidate.preferences
    if not prefs:
        return 0.5, "No saved job preferences to compare against."

    checks: list[tuple[bool, str]] = []
    if prefs.preferred_job_types and job.employment_type:
        norm_allowed = {t.lower().replace("-", "_").replace(" ", "_") for t in prefs.preferred_job_types}
        checks.append((job.employment_type.lower() in norm_allowed, "employment type"))
    if prefs.preferred_work_modes and job.workplace_type != "unknown":
        norm_wp = {m.lower().replace("-", "").replace(" ", "") for m in prefs.preferred_work_modes}
        checks.append((job.workplace_type.lower().replace("-", "") in norm_wp, "workplace mode"))
    if prefs.preferred_locations and job.location:
        loc_lower = job.location.lower()
        loc_ok = any(
            loc.lower() in loc_lower or (loc.lower() == "remote" and job.workplace_type == "remote")
            for loc in prefs.preferred_locations
        )
        checks.append((loc_ok, "location"))

    if not checks:
        return 0.5, "Job metadata does not include fields matching saved preference filters."

    passed = [label for ok, label in checks if ok]
    ratio = len(passed) / len(checks)
    return ratio, f"Matches {len(passed)}/{len(checks)} checked preference(s): {', '.join(passed) or 'none'}."


def compute_match_score(
    candidate: VerifiedCandidateContext,
    job: Job,
    requirements: ExtractedJobRequirements,
    skill_gap: SkillGapReport,
    settings: Settings,
) -> ScoreResult:
    """Calculate a deterministic weighted 0–100 score with full per-category evidence."""
    weights = _normalized_weights(settings)
    components = {
        "technical_skills": _score_skills(skill_gap),
        "experience": _score_experience(candidate, requirements),
        "projects": _score_projects(candidate, requirements),
        "education": _score_education(candidate, requirements),
        "role_alignment": _score_role_alignment(candidate, job, requirements),
        "preferences": _score_preferences(candidate, job),
    }

    breakdown: dict[str, dict[str, Any]] = {}
    total_points = 0.0
    for key, (ratio, evidence) in components.items():
        clamped_ratio = max(0.0, min(1.0, ratio))
        weight_pct = round(weights[key] * 100, 1)
        weighted_pts = round(clamped_ratio * weights[key] * 100, 2)
        total_points += weighted_pts
        breakdown[key] = {
            "score": round(clamped_ratio * 100, 1),
            "weight_pct": weight_pct,
            "weighted_points": weighted_pts,
            "evidence": evidence,
        }

    overall = round(max(0.0, min(100.0, total_points)), 1)
    summary_parts = [
        f"Overall score: {overall:.1f}/100.",
        breakdown["technical_skills"]["evidence"],
        breakdown["experience"]["evidence"],
        breakdown["education"]["evidence"],
    ]
    if skill_gap.missing_required_skills:
        summary_parts.append(
            f"Key required gaps: {', '.join(skill_gap.missing_required_skills[:4])}."
        )
    return ScoreResult(
        overall_score=overall,
        score_breakdown=breakdown,
        explanation=" ".join(summary_parts),
    )
