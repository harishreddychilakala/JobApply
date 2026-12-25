"""Autonomous Career Intelligence & Strategic Job Preparation package (Milestone 12)."""

from app.services.career_intelligence.career_engine import get_career_overview
from app.services.career_intelligence.career_profile import (
    CandidateCareerContext,
    build_candidate_career_context,
    get_or_create_career_profile,
)
from app.services.career_intelligence.company_research import research_company_online
from app.services.career_intelligence.interview_generator import (
    generate_interview_session,
    submit_mock_answer,
)
from app.services.career_intelligence.learning_planner import (
    create_learning_goal,
    log_learning_activity,
    update_learning_goal,
)
from app.services.career_intelligence.market_analyzer import compute_skill_demand
from app.services.career_intelligence.roadmap_generator import (
    generate_career_roadmap,
    toggle_milestone_completion,
)
from app.services.career_intelligence.skill_gap_analyzer import analyze_skill_gaps

__all__ = [
    "CandidateCareerContext",
    "analyze_skill_gaps",
    "build_candidate_career_context",
    "compute_skill_demand",
    "create_learning_goal",
    "generate_career_roadmap",
    "generate_interview_session",
    "get_career_overview",
    "get_or_create_career_profile",
    "log_learning_activity",
    "research_company_online",
    "submit_mock_answer",
    "toggle_milestone_completion",
    "update_learning_goal",
]
