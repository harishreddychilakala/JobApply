"""Comprehensive mocked tests for Milestone 12 Career Intelligence & Strategic Job Preparation."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings, get_settings
from app.database.session import get_db
from app.main import create_app
from app.models.job import Job
from app.models.user import User
from app.services.career_intelligence.career_engine import get_career_overview
from app.services.career_intelligence.career_profile import build_candidate_career_context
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

BACKEND_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def m12_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_m12.sqlite3"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()

    alembic_cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    command.upgrade(alembic_cfg, "head")

    engine = create_engine(db_url, connect_args={"check_same_thread": False})
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    settings = Settings(
        _env_file=None,
        environment="test",
        database_url=db_url,
        gemini_api_key="AIzaFakeTestGeminiKey1234567890",
        gemini_model="gemini-3.5-flash-lite",
        groq_api_key="gsk_FakeTestGroqKey1234567890",
        groq_model="openai/gpt-oss-120b",
        secret_key="test-secret-key-for-m12-suite-hs256-32bytes",
        frontend_url="http://localhost:5173",
        log_level="WARNING",
    )

    yield engine, factory, settings, alembic_cfg
    engine.dispose()


def _seed_user(db) -> User:
    u = User(email="owner@example.com", password_hash="hashed", is_active=True)
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def test_m12_migration_tables_and_downgrade(m12_env) -> None:
    engine, _factory, _settings, alembic_cfg = m12_env
    tables = set(inspect(engine).get_table_names())
    for name in (
        "career_profiles",
        "career_targets",
        "career_roadmaps",
        "career_roadmap_milestones",
        "skill_gap_analyses",
        "skill_demand_snapshots",
        "company_research",
        "learning_goals",
        "learning_activities",
        "interview_sessions",
        "interview_questions",
        "interview_answers",
        "interview_feedback",
    ):
        assert name in tables

    command.downgrade(alembic_cfg, "0009_multimodel_ai_search")
    command.upgrade(alembic_cfg, "head")


def test_m12_market_analyzer_real_jobs_and_small_sample_warning(m12_env) -> None:
    _engine, factory, _settings, _cfg = m12_env
    with factory() as db:
        u = _seed_user(db)
        # Empty state.
        empty = compute_skill_demand(db, u.id)
        assert empty["sample_size"] == 0

        # Seed 2 jobs mentioning Python, FastAPI, Docker.
        for idx, desc in enumerate(
            [
                "Looking for Python, FastAPI, and PostgreSQL experience.",
                "Python backend intern with Docker and FastAPI.",
            ]
        ):
            db.add(
                Job(
                    user_id=u.id,
                    source="greenhouse",
                    source_job_id=f"m12-{idx}",
                    title="Backend Intern",
                    company_name=f"Corp{idx}",
                    description=desc,
                    dedup_key=uuid4().hex + uuid4().hex,
                    is_active=True,
                )
            )
        db.commit()

        res = compute_skill_demand(db, u.id, target_role="Backend Intern", save_snapshot=True)
        assert res["sample_size"] == 2
        assert res["sample_warning"] is not None
        by_skill = {s["skill"]: s for s in res["skills"]}
        assert by_skill["Python"]["percentage"] == 100.0
        assert by_skill["FastAPI"]["count"] == 2
        assert by_skill["Docker"]["count"] == 1


def test_m12_roadmap_skill_gap_interview_company_and_learning(m12_env) -> None:
    _engine, factory, settings, _cfg = m12_env
    with factory() as db:
        u = _seed_user(db)
        ctx = build_candidate_career_context(db, u.id)

        # 1. Roadmap generation & milestone progress.
        fake_rm = (
            '{"current_assessment": "Early stage", "required_skills": ["Python"], '
            '"milestones": ['
            '{"phase": "foundation", "title": "Master Python basics", "description": "d1"},'
            '{"phase": "projects", "title": "Build API project", "description": "d2"}'
            "]}"
        )
        with patch("app.services.career_intelligence.roadmap_generator.genai.Client") as mock_c:
            mock_c.return_value.models.generate_content.return_value = SimpleNamespace(text=fake_rm)
            rm = generate_career_roadmap(db, u.id, ctx, settings, target_role="Backend Developer")
            assert rm.version_number == 1
            assert len(rm.milestones) == 2
            updated = toggle_milestone_completion(db, u.id, rm.id, rm.milestones[0].id, True)
            assert updated.progress_percent == 50.0

        # 2. Skill gap analysis + content-hash caching.
        fake_gap = (
            '{"demonstrated_skills": [], "partially_demonstrated_skills": [], '
            '"missing_skills": [{"skill": "Docker", "priority": "high", "evidence_or_reason": "Commonly requested"}], '
            '"summary": "Focus on Docker."}'
        )
        with patch("app.services.career_intelligence.skill_gap_analyzer.genai.Client") as mock_c:
            mock_c.return_value.models.generate_content.return_value = SimpleNamespace(text=fake_gap)
            g1, hit1 = analyze_skill_gaps(db, u.id, ctx, settings, target_role="Backend Developer")
            assert hit1 is False
            assert g1.missing_skills[0]["skill"] == "Docker"
            g2, hit2 = analyze_skill_gaps(db, u.id, ctx, settings, target_role="Backend Developer")
            assert hit2 is True
            assert g1.id == g2.id

        # 3. Company research via mocked GroqCloud browser_search + 24h cache.
        def groq_handler(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": '{"overview": "Demo Co builds dev tools.", "industry": "SaaS", "career_page_url": "https://democo.example/careers", "technologies": ["Python"], "source_urls": ["https://democo.example/careers"]}'
                            }
                        }
                    ]
                },
            )

        async def run_co():
            async with httpx.AsyncClient(transport=httpx.MockTransport(groq_handler)) as http:
                c1, chit1 = await research_company_online(db, u.id, "Demo Co", settings, http_client=http)
                assert chit1 is False
                assert c1.career_page_url == "https://democo.example/careers"
                c2, chit2 = await research_company_online(db, u.id, "Demo Co", settings, http_client=http)
                assert chit2 is True
                assert c2.id == c1.id

        asyncio.run(run_co())

        # 4. Interview prep + interactive mock answer evaluation.
        fake_q = (
            '{"questions": [{"category": "technical", "difficulty": "medium", "topic": "APIs", '
            '"question_text": "Explain REST idempotency.", "evaluation_criteria": ["HTTP verbs"]}]}'
        )
        with patch("app.services.career_intelligence.interview_generator.genai.Client") as mock_c:
            mock_c.return_value.models.generate_content.return_value = SimpleNamespace(text=fake_q)
            sess = generate_interview_session(db, u.id, ctx, settings, target_role="Backend Developer", session_mode="mock_interview", question_count=1)
            assert len(sess.questions) == 1

        fake_eval = (
            '{"technical_score": 8, "clarity_score": 9, "structure_score": 8, "relevance_score": 9, '
            '"depth_score": 7, "communication_score": 9, "strengths": ["Clear"], '
            '"missing_points": ["DELETE example"], "improvement_suggestions": ["Mention retries"], '
            '"suggested_answer_structure": "Definition -> Examples"}'
        )
        with patch("app.services.career_intelligence.interview_generator.genai.Client") as mock_c:
            mock_c.return_value.models.generate_content.return_value = SimpleNamespace(text=fake_eval)
            _ans, fb, done_sess = submit_mock_answer(
                db, u.id, sess.id, sess.questions[0].id, "PUT and GET are idempotent operations.", settings
            )
            assert fb.technical_score == 8
            assert done_sess.status == "completed"
            assert done_sess.overall_feedback["avg_technical"] == 8.0

        # 5. Learning tracker (completion does NOT auto-confirm mastery!).
        goal = create_learning_goal(db, u.id, skill_name="Docker", title="Learn Docker basics")
        goal = update_learning_goal(db, u.id, goal.id, {"status": "completed"})
        assert goal.completion_percent == 100.0
        assert goal.manual_proficiency_confirmed is False
        act = log_learning_activity(db, u.id, goal.id, activity_type="project", description="Dockerized FastAPI")
        assert act is not None

        ov = get_career_overview(db, u.id)
        assert ov["metrics"]["mock_interviews_completed"] == 1
        assert ov["metrics"]["identified_skill_gaps"] == 1


def test_m12_endpoints_require_auth(m12_env) -> None:
    _engine, factory, settings, _cfg = m12_env
    app = create_app(settings)

    def _override_db():
        with factory() as db:
            yield db

    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = _override_db

    with TestClient(app) as client:
        assert client.get("/api/v1/career/overview").status_code == 401
        assert client.get("/api/v1/career/targets").status_code == 401
        assert client.get("/api/v1/career/roadmaps").status_code == 401
        assert client.get("/api/v1/career/skills/demand").status_code == 401
        assert client.get("/api/v1/career/companies").status_code == 401
        assert client.get("/api/v1/career/learning/goals").status_code == 401
    app.dependency_overrides.clear()
