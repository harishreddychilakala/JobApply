"""SQLAlchemy ORM models package.

Importing all domain models here ensures Alembic metadata discovery includes every table.
"""

from app.database.base import Base
from app.models.agent_settings import AgentSettings
from app.models.ai_search import (
    AIProviderUsage,
    AISearchEvent,
    AISearchSession,
    ResumeClassificationCache,
)
from app.models.application import (
    ApplicationFollowUp,
    ApplicationStatusHistory,
    Interview,
    JobApplication,
)
from app.models.application_profile import (
    ApplicationProfileAnswer,
    ApplicationReferralRecord,
)
from app.models.autonomous_application import (
    ApplicationAgentRun,
    ApplicationAnswer,
    ApplicationAttempt,
    ApplicationExecutionLog,
    ApplicationQuestion,
)
from app.models.career import (
    CareerProfile,
    CareerRoadmap,
    CareerRoadmapMilestone,
    CareerTarget,
    CompanyResearch,
    InterviewAnswer,
    InterviewFeedback,
    InterviewQuestion,
    InterviewSession,
    LearningActivity,
    LearningGoal,
    SkillDemandSnapshot,
    SkillGapAnalysis,
)
from app.models.unified_agent import (
    AgentPreferenceSnapshot,
    AgentWorkflow,
    AgentWorkflowCheckpoint,
    AgentWorkflowEvent,
    UserJobFeedback,
)
from app.models.job import DiscoveryRun, Job
from app.models.job_match import JobMatch, JobRequirements
from app.models.notification import (
    Notification,
    NotificationDelivery,
    NotificationPreference,
    WorkerHeartbeat,
)
from app.models.preferences import JobPreferences
from app.models.profile import UserProfile, UserSkill
from app.models.resume import Resume, ResumeExtraction
from app.models.tailored_resume import TailoredResume
from app.models.user import RevokedToken, User

__all__ = [
    "Base",
    "User",
    "RevokedToken",
    "UserProfile",
    "UserSkill",
    "JobPreferences",
    "AgentSettings",
    "Resume",
    "ResumeExtraction",
    "Job",
    "DiscoveryRun",
    "JobRequirements",
    "JobMatch",
    "TailoredResume",
    "JobApplication",
    "ApplicationStatusHistory",
    "ApplicationFollowUp",
    "Interview",
    "ApplicationAgentRun",
    "ApplicationAttempt",
    "ApplicationQuestion",
    "ApplicationAnswer",
    "ApplicationExecutionLog",
    "Notification",
    "NotificationPreference",
    "NotificationDelivery",
    "WorkerHeartbeat",
    "AISearchSession",
    "AISearchEvent",
    "AIProviderUsage",
    "ResumeClassificationCache",
    "CareerProfile",
    "CareerTarget",
    "CareerRoadmap",
    "CareerRoadmapMilestone",
    "SkillGapAnalysis",
    "SkillDemandSnapshot",
    "CompanyResearch",
    "LearningGoal",
    "LearningActivity",
    "InterviewSession",
    "InterviewQuestion",
    "InterviewAnswer",
    "InterviewFeedback",
    "AgentWorkflow",
    "AgentWorkflowEvent",
    "AgentWorkflowCheckpoint",
    "UserJobFeedback",
    "AgentPreferenceSnapshot",
    "ApplicationProfileAnswer",
    "ApplicationReferralRecord",
]
