"""Deterministic skill gap analysis with safe synonym and transferable-skill mapping."""

from dataclasses import dataclass, field
import re

_NON_ALNUM_RE = re.compile(r"[^a-z0-9+#.]+")

# Canonical alias groups (exact equivalents, NOT guessed skills).
_SYNONYMS: dict[str, str] = {
    "js": "javascript",
    "ts": "typescript",
    "py": "python",
    "postgres": "postgresql",
    "psql": "postgresql",
    "mongo": "mongodb",
    "k8s": "kubernetes",
    "reactjs": "react",
    "react.js": "react",
    "nextjs": "next.js",
    "nodejs": "node.js",
    "node": "node.js",
    "expressjs": "express",
    "golang": "go",
    "cplusplus": "c++",
    "csharp": "c#",
    "rest api": "rest apis",
    "restful apis": "rest apis",
    "github actions": "ci/cd",
    "gitlab ci": "ci/cd",
    "aws cloud": "aws",
    "amazon web services": "aws",
    "google cloud": "gcp",
    "google cloud platform": "gcp",
    "microsoft azure": "azure",
}

# Verified transferable technology families (partial credit only, never counted as exact match).
_TRANSFERABLE_FAMILIES: list[frozenset[str]] = [
    frozenset({"fastapi", "flask", "django"}),
    frozenset({"react", "vue", "angular", "svelte"}),
    frozenset({"postgresql", "mysql", "mariadb", "sql server", "oracle", "sqlite"}),
    frozenset({"aws", "gcp", "azure"}),
    frozenset({"docker", "podman"}),
    frozenset({"express", "nestjs", "koa"}),
    frozenset({"pytest", "unittest", "jest", "vitest"}),
    frozenset({"jenkins", "ci/cd", "circleci", "travis ci"}),
]


def normalize_skill_token(raw: str) -> str:
    cleaned = _NON_ALNUM_RE.sub(" ", raw.strip().lower()).strip()
    return _SYNONYMS.get(cleaned, cleaned)


def _find_transferable_match(required_norm: str, candidate_norms: set[str]) -> str | None:
    for family in _TRANSFERABLE_FAMILIES:
        if required_norm in family:
            overlap = family.intersection(candidate_norms) - {required_norm}
            if overlap:
                return sorted(overlap)[0]
    return None


@dataclass(frozen=True)
class SkillGapReport:
    matched_skills: list[str] = field(default_factory=list)
    missing_required_skills: list[str] = field(default_factory=list)
    missing_preferred_skills: list[str] = field(default_factory=list)
    transferable_skills: list[dict[str, str]] = field(default_factory=list)
    learning_priorities: list[str] = field(default_factory=list)
    required_total: int = 0
    required_matched_count: int = 0
    preferred_total: int = 0
    preferred_matched_count: int = 0


def analyze_skill_gaps(
    candidate_skills: list[str],
    required_skills: list[str],
    preferred_skills: list[str],
) -> SkillGapReport:
    """Compare verified candidate skills against job required & preferred skills."""
    candidate_norm_map: dict[str, str] = {}
    for skill in candidate_skills:
        token = normalize_skill_token(skill)
        if token and token not in candidate_norm_map:
            candidate_norm_map[token] = skill.strip()
    candidate_norm_set = set(candidate_norm_map.keys())

    matched: list[str] = []
    matched_keys: set[str] = set()
    missing_required: list[str] = []
    missing_preferred: list[str] = []
    transferable: list[dict[str, str]] = []
    req_matched = 0
    pref_matched = 0

    for req in required_skills:
        token = normalize_skill_token(req)
        if not token:
            continue
        if token in candidate_norm_set or any(
            len(token) >= 3 and (token in c_tok or c_tok in token)
            for c_tok in candidate_norm_set
            if len(c_tok) >= 3 and " " not in token and " " not in c_tok and c_tok == token
        ):
            req_matched += 1
            if token not in matched_keys:
                matched_keys.add(token)
                matched.append(req)
        else:
            missing_required.append(req)
            trans = _find_transferable_match(token, candidate_norm_set)
            if trans:
                transferable.append(
                    {
                        "target_skill": req,
                        "related_candidate_skill": candidate_norm_map.get(trans, trans),
                    }
                )

    for pref in preferred_skills:
        token = normalize_skill_token(pref)
        if not token:
            continue
        if token in candidate_norm_set:
            pref_matched += 1
            if token not in matched_keys:
                matched_keys.add(token)
                matched.append(pref)
        else:
            missing_preferred.append(pref)
            if not any(t["target_skill"].lower() == pref.lower() for t in transferable):
                trans = _find_transferable_match(token, candidate_norm_set)
                if trans:
                    transferable.append(
                        {
                            "target_skill": pref,
                            "related_candidate_skill": candidate_norm_map.get(trans, trans),
                        }
                    )

    # Prioritized learning plan: missing required skills first, then top preferred gaps.
    learning_priorities: list[str] = []
    for item in missing_required[:6]:
        learning_priorities.append(f"High priority (required): {item}")
    for item in missing_preferred[:4]:
        learning_priorities.append(f"Optional bonus (preferred): {item}")

    return SkillGapReport(
        matched_skills=matched,
        missing_required_skills=missing_required,
        missing_preferred_skills=missing_preferred,
        transferable_skills=transferable,
        learning_priorities=learning_priorities,
        required_total=len(required_skills),
        required_matched_count=req_matched,
        preferred_total=len(preferred_skills),
        preferred_matched_count=pref_matched,
    )
