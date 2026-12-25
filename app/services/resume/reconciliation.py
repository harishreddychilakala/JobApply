"""Deterministic reconciliation between manual profile (M2) and extracted resume (M3)."""

from app.models.profile import UserProfile, UserSkill
from app.schemas.resume import (
    ExtractedResumeProfile,
    ProfileReconciliation,
    ReconciliationField,
    ReconciliationState,
    ReconciliationSummary,
    SkillReconciliation,
)


def _norm(value: str | None) -> str:
    return (value or "").strip().casefold()


def _compare_values(existing: str | None, extracted: str | None) -> ReconciliationState:
    has_existing = bool(existing and str(existing).strip())
    has_extracted = bool(extracted and str(extracted).strip())
    if has_existing and has_extracted:
        return "matching" if _norm(str(existing)) == _norm(str(extracted)) else "conflicting"
    if not has_existing and has_extracted:
        return "missing"
    return "only_in_profile"


def _flatten_extracted_skills(extracted: ExtractedResumeProfile) -> list[tuple[str, str]]:
    """Collect unique (skill_name, category) pairs from categorized lists and skill_entries."""
    category_map = [
        ("Programming Language", extracted.technical_skills.programming_languages),
        ("Framework", extracted.technical_skills.frameworks),
        ("Database", extracted.technical_skills.databases),
        ("Cloud", extracted.technical_skills.cloud_technologies),
        ("DevOps", extracted.technical_skills.devops_tools),
        ("AI / ML", extracted.technical_skills.ai_ml_technologies),
        ("Technical", extracted.technical_skills.other_technical_skills),
    ]
    seen: set[str] = set()
    flattened: list[tuple[str, str]] = []

    for category, items in category_map:
        for item in items:
            key = item.strip().casefold()
            if key and key not in seen:
                seen.add(key)
                flattened.append((item.strip(), category))

    for entry in extracted.skill_entries:
        key = entry.skill_name.strip().casefold()
        if key and key not in seen:
            seen.add(key)
            flattened.append((entry.skill_name.strip(), entry.category or "Technical"))

    return flattened


def extract_skill_category_lookup(extracted: ExtractedResumeProfile) -> dict[str, str]:
    """Map lowercased skill name -> category from an extracted resume."""
    return {name.casefold(): category for name, category in _flatten_extracted_skills(extracted)}


def reconcile_with_profile(
    profile: UserProfile | None,
    existing_skills: list[UserSkill],
    extracted: ExtractedResumeProfile,
) -> ProfileReconciliation:
    """Compare extracted resume data against existing manual profile without mutating anything."""
    primary_edu = extracted.education[0] if extracted.education else None
    personal = extracted.personal_information

    comparisons: list[tuple[str, str, str | None, str | None]] = [
        ("full_name", "Full Name", profile.full_name if profile else None, personal.full_name),
        (
            "phone_number",
            "Phone Number",
            profile.phone_number if profile else None,
            personal.phone_number,
        ),
        (
            "linkedin_url",
            "LinkedIn URL",
            profile.linkedin_url if profile else None,
            personal.linkedin_url,
        ),
        (
            "github_url",
            "GitHub URL",
            profile.github_url if profile else None,
            personal.github_url,
        ),
        (
            "portfolio_url",
            "Portfolio URL",
            profile.portfolio_url if profile else None,
            personal.portfolio_url,
        ),
        (
            "university",
            "University / Institution",
            profile.university if profile else None,
            primary_edu.institution if primary_edu else None,
        ),
        (
            "degree",
            "Degree",
            profile.degree if profile else None,
            primary_edu.degree if primary_edu else None,
        ),
        (
            "specialization",
            "Specialization",
            profile.specialization if profile else None,
            primary_edu.specialization if primary_edu else None,
        ),
        (
            "graduation_year",
            "Graduation Year",
            str(profile.graduation_year) if (profile and profile.graduation_year is not None) else None,
            str(primary_edu.graduation_year)
            if (primary_edu and primary_edu.graduation_year is not None)
            else None,
        ),
    ]

    fields: list[ReconciliationField] = []
    counts = {"matching": 0, "missing": 0, "conflicting": 0, "only_in_profile": 0}

    for field_name, label, existing_val, extracted_val in comparisons:
        if not existing_val and not extracted_val:
            continue
        state = _compare_values(existing_val, extracted_val)
        counts[state] += 1
        fields.append(
            ReconciliationField(
                field=field_name,
                label=label,
                status=state,
                existing_value=existing_val,
                extracted_value=extracted_val,
            )
        )

    existing_skill_map = {s.skill_name.strip().casefold(): s.skill_name.strip() for s in existing_skills}
    extracted_skill_map = {name.casefold(): name for name, _cat in _flatten_extracted_skills(extracted)}

    matching_skills = sorted(
        [name for key, name in extracted_skill_map.items() if key in existing_skill_map],
        key=str.casefold,
    )
    missing_in_profile = sorted(
        [name for key, name in extracted_skill_map.items() if key not in existing_skill_map],
        key=str.casefold,
    )
    only_in_profile = sorted(
        [name for key, name in existing_skill_map.items() if key not in extracted_skill_map],
        key=str.casefold,
    )

    return ProfileReconciliation(
        fields=fields,
        skills=SkillReconciliation(
            matching=matching_skills,
            missing_in_profile=missing_in_profile,
            only_in_profile=only_in_profile,
        ),
        summary=ReconciliationSummary(
            matching=counts["matching"],
            missing=counts["missing"],
            conflicting=counts["conflicting"],
            only_in_profile=counts["only_in_profile"],
            missing_skills=len(missing_in_profile),
        ),
    )
