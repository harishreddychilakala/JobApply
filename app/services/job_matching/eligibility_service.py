"""Independent rule-based eligibility assessment separating mandatory from preferred criteria."""

from dataclasses import dataclass, field
from typing import Literal

from app.services.job_matching.requirement_extraction import ExtractedJobRequirements
from app.services.job_matching.scoring_service import VerifiedCandidateContext
from app.services.job_matching.skill_gap_service import SkillGapReport

EligibilityStatus = Literal[
    "meets_requirements",
    "potentially_eligible",
    "does_not_meet_mandatory",
    "insufficient_information",
]


@dataclass(frozen=True)
class EligibilityResult:
    status: EligibilityStatus
    reasons: list[str] = field(default_factory=list)


def assess_eligibility(
    candidate: VerifiedCandidateContext,
    requirements: ExtractedJobRequirements,
    skill_gap: SkillGapReport,
) -> EligibilityResult:
    """Evaluate mandatory eligibility separately from the overall similarity score."""
    if not requirements.has_sufficient_description:
        return EligibilityResult(
            status="insufficient_information",
            reasons=[
                "Job description does not provide enough detail to verify mandatory eligibility."
            ],
        )

    failures: list[str] = []
    cautions: list[str] = []
    positives: list[str] = []

    # 1. Explicit years of experience check (mandatory when significantly above verified duration).
    req_years = requirements.required_experience_years
    cand_years = candidate.estimated_experience_years
    if req_years is not None and req_years > 0:
        if cand_years + 0.5 < req_years:
            if req_years >= 3 and cand_years < (req_years * 0.5):
                failures.append(
                    f"Requires {req_years:g}+ years of experience; confirmed resume reflects ~{cand_years:.1f} year(s)."
                )
            else:
                cautions.append(
                    f"Requests {req_years:g}+ years of experience; confirmed resume reflects ~{cand_years:.1f} year(s)."
                )
        else:
            positives.append(
                f"Estimated verified experience (~{cand_years:.1f} yrs) meets the {req_years:g}+ yr target."
            )

    # 2. Required skills check (never penalize missing preferred/optional skills!).
    if skill_gap.required_total > 0:
        coverage = skill_gap.required_matched_count / skill_gap.required_total
        if coverage < 0.35 and len(skill_gap.missing_required_skills) >= 3:
            failures.append(
                f"Missing most required skills ({', '.join(skill_gap.missing_required_skills[:4])})."
            )
        elif skill_gap.missing_required_skills:
            cautions.append(
                f"Missing {len(skill_gap.missing_required_skills)} required skill(s): {', '.join(skill_gap.missing_required_skills[:4])}."
            )
        else:
            positives.append("All explicitly required technical skills matched.")

    # 3. Education requirement presence check.
    if requirements.education_requirements and not candidate.education_texts:
        cautions.append("Job lists education requirements; verify against your academic records.")

    # 4. Explicit mandatory eligibility text (e.g., work authorization, citizenship, degree).
    if requirements.mandatory_eligibility:
        cautions.append(
            f"Verify mandatory eligibility clause(s): {'; '.join(requirements.mandatory_eligibility[:3])}."
        )

    if failures:
        return EligibilityResult(status="does_not_meet_mandatory", reasons=failures + cautions)

    if not positives and not cautions:
        return EligibilityResult(
            status="insufficient_information",
            reasons=["No clear mandatory requirements were listed to confirm eligibility."],
        )

    if cautions:
        return EligibilityResult(status="potentially_eligible", reasons=cautions + positives)

    return EligibilityResult(status="meets_requirements", reasons=positives)
