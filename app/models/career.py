"""ORM models for Milestone 12 Autonomous Career Intelligence & Strategic Job Preparation."""

from datetime import date, datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base

JSONB_COMPAT = JSON().with_variant(JSONB(), "postgresql")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class CareerProfile(Base):
    """Owner's strategic career goals extending M2 UserProfile/Preferences."""

    __tablename__ = "career_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True, nullable=False
    )
    long_term_goals: Mapped[str | None] = mapped_column(Text, nullable=True)
    preferred_industries: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    target_timeline_months: Mapped[int] = mapped_column(Integer, default=6, nullable=False)
    include_internships: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    include_fresher: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )


class CareerTarget(Base):
    """Individual target role configured by the owner (supports multiple career paths)."""

    __tablename__ = "career_targets"
    __table_args__ = (
        UniqueConstraint("user_id", "role_name", name="uq_career_targets_user_role"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    role_name: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str | None] = mapped_column(String(100), nullable=True)
    priority: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    target_timeline_months: Mapped[int] = mapped_column(Integer, default=6, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )


class CareerRoadmap(Base):
    """Versioned AI-generated career roadmap anchored on confirmed resume data."""

    __tablename__ = "career_roadmaps"
    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'paused', 'completed', 'archived')",
            name="ck_career_roadmaps_status",
        ),
        Index("ix_career_roadmaps_user_role", "user_id", "target_role"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    target_id: Mapped[UUID | None] = mapped_column(
        Uuid(), ForeignKey("career_targets.id", ondelete="SET NULL"), nullable=True
    )
    target_role: Mapped[str] = mapped_column(String(200), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    current_assessment: Mapped[str] = mapped_column(Text, default="", nullable=False)
    required_skills: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    existing_strengths: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    skill_gaps: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    recommended_projects: Mapped[list[dict[str, Any]]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    suggested_certifications: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    progress_percent: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    generation_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    source_content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )

    milestones: Mapped[list["CareerRoadmapMilestone"]] = relationship(
        back_populates="roadmap",
        cascade="all, delete-orphan",
        order_by="CareerRoadmapMilestone.order_index.asc()",
    )


class CareerRoadmapMilestone(Base):
    """Individual phase milestone inside a CareerRoadmap."""

    __tablename__ = "career_roadmap_milestones"
    __table_args__ = (
        CheckConstraint(
            "phase IN ('foundation', 'intermediate', 'advanced', 'projects', 'interview_prep', 'job_readiness')",
            name="ck_roadmap_milestones_phase",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    roadmap_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("career_roadmaps.id", ondelete="CASCADE"), index=True, nullable=False
    )
    phase: Mapped[str] = mapped_column(String(30), nullable=False)
    order_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    title: Mapped[str] = mapped_column(String(250), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    skills_covered: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    exercises: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    estimated_period: Mapped[str | None] = mapped_column(String(80), nullable=True)
    is_completed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )

    roadmap: Mapped["CareerRoadmap"] = relationship(back_populates="milestones")


class SkillGapAnalysis(Base):
    """Cached evidence-based skill gap comparison against a target role."""

    __tablename__ = "skill_gap_analyses"
    __table_args__ = (
        Index("ix_skill_gap_user_hash", "user_id", "content_hash"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    target_id: Mapped[UUID | None] = mapped_column(
        Uuid(), ForeignKey("career_targets.id", ondelete="SET NULL"), nullable=True
    )
    target_role: Mapped[str] = mapped_column(String(200), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    demonstrated_skills: Mapped[list[dict[str, Any]]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    partially_demonstrated_skills: Mapped[list[dict[str, Any]]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    missing_skills: Mapped[list[dict[str, Any]]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    generation_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)


class SkillDemandSnapshot(Base):
    """Observed job-market skill demand computed deterministically from real M4/M11 jobs."""

    __tablename__ = "skill_demand_snapshots"

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    target_role: Mapped[str | None] = mapped_column(String(200), nullable=True)
    sample_size: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    date_range_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    date_range_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    skills_data: Mapped[list[dict[str, Any]]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)


class CompanyResearch(Base):
    """Public web research dossier for a company (with citations & unverified-community labels)."""

    __tablename__ = "company_research"
    __table_args__ = (
        Index("ix_company_research_user_name", "user_id", "company_name"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    company_name: Mapped[str] = mapped_column(String(255), nullable=False)
    overview: Mapped[str] = mapped_column(Text, default="", nullable=False)
    industry: Mapped[str | None] = mapped_column(String(150), nullable=True)
    career_page_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    engineering_teams: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    technologies: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    internship_opportunities: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    entry_level_opportunities: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    hiring_locations: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    interview_notes: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    source_urls: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    research_provider: Mapped[str] = mapped_column(String(40), default="groq", nullable=False)
    is_saved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_target: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    researched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)


class LearningGoal(Base):
    """Owner-tracked skill or roadmap learning goal (never auto-claims mastery)."""

    __tablename__ = "learning_goals"
    __table_args__ = (
        CheckConstraint(
            "status IN ('not_started', 'learning', 'practicing', 'project_implementation', 'completed')",
            name="ck_learning_goals_status",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    roadmap_id: Mapped[UUID | None] = mapped_column(
        Uuid(), ForeignKey("career_roadmaps.id", ondelete="SET NULL"), nullable=True
    )
    skill_name: Mapped[str] = mapped_column(String(120), nullable=False)
    title: Mapped[str] = mapped_column(String(250), nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="not_started", nullable=False)
    completion_percent: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    resources: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    linked_project: Mapped[str | None] = mapped_column(String(200), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    manual_proficiency_confirmed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    target_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )

    activities: Mapped[list["LearningActivity"]] = relationship(
        back_populates="goal",
        cascade="all, delete-orphan",
        order_by="desc(LearningActivity.completed_at)",
    )


class LearningActivity(Base):
    """Completed study/exercise log entry linked to a LearningGoal."""

    __tablename__ = "learning_activities"

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    goal_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("learning_goals.id", ondelete="CASCADE"), index=True, nullable=False
    )
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    activity_type: Mapped[str] = mapped_column(String(50), default="exercise", nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)

    goal: Mapped["LearningGoal"] = relationship(back_populates="activities")


class InterviewSession(Base):
    """Interview preparation pack or interactive text-based mock interview session."""

    __tablename__ = "interview_sessions"
    __table_args__ = (
        CheckConstraint("session_mode IN ('prep_pack', 'mock_interview')", name="ck_interview_sessions_mode"),
        CheckConstraint("status IN ('active', 'completed')", name="ck_interview_sessions_status"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    job_id: Mapped[UUID | None] = mapped_column(
        Uuid(), ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True
    )
    target_role: Mapped[str] = mapped_column(String(200), nullable=False)
    session_mode: Mapped[str] = mapped_column(String(25), default="prep_pack", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    current_question_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    overall_feedback: Mapped[dict[str, Any]] = mapped_column(JSONB_COMPAT, default=dict, nullable=False)
    generation_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )

    questions: Mapped[list["InterviewQuestion"]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="InterviewQuestion.order_index.asc()",
    )


class InterviewQuestion(Base):
    """Generated interview question scoped to an InterviewSession."""

    __tablename__ = "interview_questions"

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("interview_sessions.id", ondelete="CASCADE"), index=True, nullable=False
    )
    category: Mapped[str] = mapped_column(String(30), default="technical", nullable=False)
    difficulty: Mapped[str] = mapped_column(String(20), default="medium", nullable=False)
    topic: Mapped[str] = mapped_column(String(150), default="General", nullable=False)
    question_text: Mapped[str] = mapped_column(Text, nullable=False)
    suggested_structure: Mapped[str] = mapped_column(Text, default="", nullable=False)
    evaluation_criteria: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    follow_up_questions: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    order_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)

    session: Mapped["InterviewSession"] = relationship(back_populates="questions")
    answer: Mapped["InterviewAnswer | None"] = relationship(
        back_populates="question", uselist=False, cascade="all, delete-orphan"
    )


class InterviewAnswer(Base):
    """Candidate's submitted answer in an interactive mock interview."""

    __tablename__ = "interview_answers"

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    question_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("interview_questions.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    session_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("interview_sessions.id", ondelete="CASCADE"), index=True, nullable=False
    )
    answer_text: Mapped[str] = mapped_column(Text, nullable=False)
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)

    question: Mapped["InterviewQuestion"] = relationship(back_populates="answer")
    feedback: Mapped["InterviewFeedback | None"] = relationship(
        back_populates="answer", uselist=False, cascade="all, delete-orphan"
    )


class InterviewFeedback(Base):
    """6-dimension structured Gemini evaluation for a mock interview answer."""

    __tablename__ = "interview_feedback"

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    answer_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("interview_answers.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    session_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("interview_sessions.id", ondelete="CASCADE"), index=True, nullable=False
    )
    technical_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    clarity_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    structure_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    relevance_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    depth_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    communication_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    strengths: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    missing_points: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    improvement_suggestions: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    suggested_answer_structure: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)

    answer: Mapped["InterviewAnswer"] = relationship(back_populates="feedback")
