"""Version 1 API router aggregation."""

from fastapi import APIRouter

from app.api.routes import (
    agent_settings,
    ai_search,
    application_profile,
    applications,
    auth,
    autonomous_applications,
    career_intelligence,
    health,
    jobs,
    matches,
    monitoring,
    notifications,
    preferences,
    profile,
    resumes,
    tailored_resumes,
    telegram,
    unified_agent,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(profile.router)
api_router.include_router(application_profile.router)
api_router.include_router(preferences.router)
api_router.include_router(agent_settings.router)
api_router.include_router(resumes.router)
api_router.include_router(jobs.router)
api_router.include_router(matches.router)
api_router.include_router(tailored_resumes.router)
api_router.include_router(applications.router)
api_router.include_router(autonomous_applications.router)
api_router.include_router(telegram.router)
api_router.include_router(notifications.router)
api_router.include_router(monitoring.router)
api_router.include_router(ai_search.router)
api_router.include_router(career_intelligence.router)
api_router.include_router(unified_agent.router)
