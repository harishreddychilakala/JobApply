"""Deterministic career-aware ranking combining M5 base score, M12 targets, and bounded feedback."""

from typing import Any

from app.models.job import Job
from app.models.unified_agent import AgentPreferenceSnapshot


def compute_adjusted_rank_score(
    job: Job,
    base_match_score: float | None,
    eligibility_status: str,
    target_roles: list[str],
    snapshot: AgentPreferenceSnapshot,
) -> dict[str, Any]:
    """Return transparent adjusted score separate from mandatory eligibility."""
    base = float(base_match_score) if base_match_score is not None else 0.0
    explanations: list[str] = []

    # Career-target alignment boost (max +5.0; never overrides mandatory eligibility).
    target_boost = 0.0
    title_low = (job.title or "").casefold()
    for role in target_roles:
        tokens = [t for t in role.casefold().split() if len(t) > 2]
        if tokens and any(tok in title_low for tok in tokens):
            target_boost = 5.0
            explanations.append(f"+5.0 target-role alignment ('{role}')")
            break

    feedback_adj = 0.0
    if snapshot.feedback_enabled:
        comp_key = (job.company_name or "").strip().casefold()
        role_key = (job.title or "").strip().casefold()[:80]
        c_delta = float((snapshot.learned_company_adjustments or {}).get(comp_key, 0.0))
        r_delta = float((snapshot.learned_role_adjustments or {}).get(role_key, 0.0))
        feedback_adj = max(-10.0, min(10.0, c_delta + r_delta))
        if c_delta != 0.0:
            explanations.append(f"{c_delta:+.1f} company feedback adjustment")
        if r_delta != 0.0:
            explanations.append(f"{r_delta:+.1f} role feedback adjustment")

    adjusted = round(max(0.0, min(100.0, base + target_boost + feedback_adj)), 1)
    return {
        "base_score": round(base, 1),
        "target_boost": target_boost,
        "feedback_adjustment": round(feedback_adj, 1),
        "adjusted_score": adjusted,
        "eligibility_status": eligibility_status,
        "eligible_for_auto_prep": eligibility_status != "does_not_meet_mandatory",
        "explanations": explanations or ["Baseline deterministic M5 score used."],
    }
