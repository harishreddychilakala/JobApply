"""Deterministic factual integrity validator blocking fabricated skills, companies, dates, or metrics."""

import re

from app.schemas.tailored_resume import (
    ExcludedKeyword,
    TailoredResumeContent,
    TailoringAnalysis,
)
from app.services.job_matching.scoring_service import VerifiedCandidateContext
from app.services.job_matching.skill_gap_service import normalize_skill_token

# Match numeric metrics like "45%", "$100k", "3x", "10,000+".
_METRIC_RE = re.compile(r"(?:[$€£₹]\s?\d[\d,.]*[kmbKMB]?|\b\d+(?:\.\d+)?%|\b\d+(?:\.\d+)?x\b|\b\d{1,3}(?:,\d{3})+\+?\b)")


def _norm(text: str | None) -> str:
    return (text or "").strip().casefold()


def _source_text_blob(candidate: VerifiedCandidateContext) -> str:
    parts: list[str] = []
    confirmed = candidate.confirmed_resume
    for exp in confirmed.experience:
        parts.extend([exp.company or "", exp.role or "", exp.duration or ""])
        parts.extend(exp.responsibilities)
        parts.extend(exp.achievements)
    for proj in confirmed.projects:
        parts.extend([proj.project_name or "", proj.description or ""])
        parts.extend(proj.technologies_used)
        parts.extend(proj.contributions)
        parts.extend(proj.achievements)
    for edu in confirmed.education:
        parts.extend([edu.institution or "", edu.degree or "", edu.specialization or "", edu.cgpa_or_percentage or ""])
    for cert in confirmed.certifications:
        parts.extend([cert.certification_name, cert.issuing_organization or "", cert.issue_date or ""])
    parts.extend(confirmed.additional_information.achievements)
    parts.extend(candidate.verified_skills)
    return "\n".join(parts)


def enforce_factual_integrity(
    candidate: VerifiedCandidateContext,
    content: TailoredResumeContent,
    analysis: TailoringAnalysis,
) -> tuple[TailoredResumeContent, TailoringAnalysis]:
    """Validate tailored content strictly against confirmed master resume & profile.

    - Strips any fabricated skill not present in the verified candidate skill set.
    - Warns on any company, institution, degree, certification, or duration mismatch.
    - Warns if a project appears relocated into professional work experience.
    - Warns if numeric metrics appear in tailored bullets without appearing in the source resume.
    """
    warnings = list(analysis.factual_integrity_warnings)
    excluded = list(analysis.keywords_not_included)
    excluded_keys = {e.keyword.casefold() for e in excluded}

    def _warn(msg: str) -> None:
        if msg not in warnings:
            warnings.append(msg)

    # 1. Enforce verified skills ONLY — strip anything not supported by confirmed resume/profile.
    verified_norms = {normalize_skill_token(s) for s in candidate.verified_skills if s.strip()}
    source_blob_lower = _source_text_blob(candidate).lower()
    cleaned_skill_sections = []
    for section in content.skills:
        kept: list[str] = []
        for skill in section.skills:
            norm_tok = normalize_skill_token(skill)
            if norm_tok in verified_norms or (len(norm_tok) >= 3 and norm_tok in source_blob_lower):
                kept.append(skill)
            else:
                _warn(f"Removed unverified skill '{skill}' (not found in confirmed master resume or profile).")
                if skill.casefold() not in excluded_keys:
                    excluded.append(
                        ExcludedKeyword(
                            keyword=skill,
                            reason="Removed by factual integrity check: not present in confirmed resume/profile.",
                        )
                    )
                    excluded_keys.add(skill.casefold())
        if kept:
            cleaned_skill_sections.append(section.model_copy(update={"skills": kept}))
    content = content.model_copy(update={"skills": cleaned_skill_sections})

    # 2. Verify companies, roles, and durations match confirmed work experience (and no project converted to job).
    verified_companies = {_norm(e.company) for e in candidate.confirmed_resume.experience if e.company}
    verified_durations = {_norm(e.duration) for e in candidate.confirmed_resume.experience if e.duration}
    project_names = {_norm(p.project_name) for p in candidate.confirmed_resume.projects if p.project_name}

    for exp in content.experience:
        comp_n = _norm(exp.company)
        if comp_n and comp_n in project_names and comp_n not in verified_companies:
            _warn(f"Project '{exp.company}' appeared in Experience section — verify it is genuine employment.")
        elif comp_n and comp_n not in verified_companies:
            _warn(f"Experience company '{exp.company}' does not match any verified employer in master resume.")
        dur_n = _norm(exp.duration)
        if dur_n and verified_durations and dur_n not in verified_durations:
            _warn(f"Experience duration '{exp.duration}' differs from master resume wording; please verify.")

    # 3. Verify education institutions & degrees.
    verified_institutions = {_norm(ed.institution) for ed in candidate.confirmed_resume.education if ed.institution}
    if candidate.profile and candidate.profile.university:
        verified_institutions.add(_norm(candidate.profile.university))
    for edu in content.education:
        if _norm(edu.institution) and verified_institutions and _norm(edu.institution) not in verified_institutions:
            _warn(f"Education institution '{edu.institution}' not found in confirmed profile/master resume.")

    # 4. Verify certifications.
    verified_certs = {_norm(c.certification_name) for c in candidate.confirmed_resume.certifications}
    if candidate.profile and candidate.profile.certifications:
        for c in candidate.profile.certifications:
            if isinstance(c, dict) and c.get("name"):
                verified_certs.add(_norm(str(c["name"])))
    for cert in content.certifications:
        if _norm(cert.certification_name) and _norm(cert.certification_name) not in verified_certs:
            _warn(f"Certification '{cert.certification_name}' not found in confirmed profile/master resume.")

    # 5. Flag potentially invented numeric metrics in summary/experience/project bullets.
    source_metrics = set(_METRIC_RE.findall(_source_text_blob(candidate)))
    tailored_texts = [content.professional_summary or ""]
    for exp in content.experience:
        tailored_texts.extend(exp.bullets)
    for proj in content.projects:
        if proj.description:
            tailored_texts.append(proj.description)
        tailored_texts.extend(proj.bullets)

    for text_block in tailored_texts:
        for metric in _METRIC_RE.findall(text_block):
            if metric not in source_metrics:
                _warn(f"Unverified metric '{metric}' detected in tailored text — verify it matches your real results.")

    # Keep keywords_included truthful by dropping anything stripped above.
    kept_skill_keys = {
        s.casefold() for sec in content.skills for s in sec.skills
    }
    clean_included = [
        kw for kw in analysis.keywords_included
        if kw.casefold() not in excluded_keys or kw.casefold() in kept_skill_keys
    ]

    updated_analysis = analysis.model_copy(
        update={
            "keywords_included": clean_included,
            "keywords_not_included": excluded,
            "factual_integrity_warnings": warnings,
        }
    )
    return content, updated_analysis
