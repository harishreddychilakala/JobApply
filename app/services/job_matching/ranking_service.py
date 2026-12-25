"""Ranking helpers ensuring eligible roles outrank failed mandatory requirements."""

from app.models.job_match import JobMatch

_ELIGIBILITY_RANK = {
    "meets_requirements": 3,
    "potentially_eligible": 2,
    "insufficient_information": 1,
    "does_not_meet_mandatory": 0,
}


def sort_matches(matches: list[JobMatch], sort_by: str = "ranked") -> list[JobMatch]:
    """Sort JobMatch records deterministically without letting failed mandatory roles override eligible ones."""
    if sort_by == "score_desc":
        return sorted(matches, key=lambda m: (m.overall_score, m.evaluated_at), reverse=True)
    if sort_by == "score_asc":
        return sorted(matches, key=lambda m: (m.overall_score, m.evaluated_at))
    if sort_by == "recent":
        return sorted(matches, key=lambda m: m.evaluated_at, reverse=True)

    # Default "ranked": eligibility tier first, then overall score DESC.
    return sorted(
        matches,
        key=lambda m: (
            _ELIGIBILITY_RANK.get(m.eligibility_status, 0),
            m.overall_score,
            m.evaluated_at,
        ),
        reverse=True,
    )
