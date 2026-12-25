"""Comprehensive mocked tests for Milestone 13 Unified Autonomous Career Agent."""

import asyncio
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings, get_settings
from app.database.session import get_db
from app.main import create_app
from app.models.job import Job
from app.models.unified_agent import AgentWorkflow, AgentWorkflowEvent
from app.models.user import User
from app.services.agent_orchestrator.agent_context import get_or_create_preference_snapshot
from app.services.agent_orchestrator.decision_engine import compute_adjusted_rank_score
from app.services.agent_orchestrator.feedback_processor import (
    record_job_feedback,
    reset_learned_preferences,
)
from app.services.agent_orchestrator.orchestrator import get_unified_agent_overview
from app.services.agent_orchestrator.task_scheduler import is_daily_summary_due
from app.services.agent_orchestrator.workflow_engine import (
    build_daily_career_summary,
    execute_workflow,
)
from app.services.agent_orchestrator.workflow_recovery import recover_interrupted_workflows
from app.services.agent_orchestrator.workflow_state import save_checkpoint

BACKEND_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def m13_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_m13.sqlite3"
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
        secret_key="test-secret-key-for-m13-suite-hs256-32bytes",
        frontend_url="http://localhost:5173",
        log_level="WARNING",
    )
    yield engine, factory, settings, alembic_cfg
    engine.dispose()


def _seed_user_and_job(db) -> tuple[User, Job]:
    u = User(email="owner@example.com", password_hash="hashed", is_active=True)
    db.add(u)
    db.flush()
    j = Job(
        user_id=u.id,
        source="greenhouse",
        source_job_id=f"j-{uuid4().hex[:6]}",
        title="Backend Engineering Intern",
        company_name="Acme Systems",
        description="Build Python APIs.",
        dedup_key=uuid4().hex + uuid4().hex,
        is_active=True,
    )
    db.add(j)
    db.commit()
    db.refresh(u)
    db.refresh(j)
    return u, j


def test_m13_migration_tables_and_downgrade(m13_env) -> None:
    engine, _factory, _settings, alembic_cfg = m13_env
    tables = set(inspect(engine).get_table_names())
    for name in (
        "agent_workflows",
        "agent_workflow_events",
        "agent_workflow_checkpoints",
        "user_job_feedback",
        "agent_preference_snapshots",
    ):
        assert name in tables
    command.downgrade(alembic_cfg, "0010_career_intelligence")
    command.upgrade(alembic_cfg, "head")


def test_m13_feedback_loop_ranking_and_reset(m13_env) -> None:
    _engine, factory, _settings, _cfg = m13_env
    with factory() as db:
        u, j = _seed_user_and_job(db)
        _fb, info = record_job_feedback(db, u.id, j.id, "shortlisted")
        assert "Acme Systems" in info["explanation"]

        snap = get_or_create_preference_snapshot(db, u.id)
        ranked = compute_adjusted_rank_score(
            j, 70.0, "meets_requirements", ["Backend Engineer"], snap
        )
        assert ranked["target_boost"] == 5.0
        assert ranked["feedback_adjustment"] > 0
        assert ranked["adjusted_score"] > 75.0

        # Rejection for missing_skills must NOT penalize skills or company!
        record_job_feedback(db, u.id, j.id, "rejected", rejection_reason="missing_skills")
        db.refresh(snap)
        assert snap.learned_company_adjustments["acme systems"] == 2.0

        # Explicit company_preference rejection DOES adjust company score.
        record_job_feedback(db, u.id, j.id, "rejected", rejection_reason="company_preference")
        db.refresh(snap)
        assert snap.learned_company_adjustments["acme systems"] == -2.0

        # Mandatory failure still blocks auto prep regardless of adjusted score.
        blocked = compute_adjusted_rank_score(j, 95.0, "does_not_meet_mandatory", ["Backend"], snap)
        assert blocked["eligible_for_auto_prep"] is False

        reset_learned_preferences(db, u.id)
        db.refresh(snap)
        assert snap.learned_company_adjustments == {}


def test_m13_recovery_never_auto_retries_unsafe_submission_workflows(m13_env) -> None:
    _engine, factory, _settings, _cfg = m13_env
    with factory() as db:
        u, _j = _seed_user_and_job(db)
        safe_wf = AgentWorkflow(user_id=u.id, workflow_type="discover_jobs", status="running")
        unsafe_wf = AgentWorkflow(user_id=u.id, workflow_type="prepare_application", status="running")
        db.add_all([safe_wf, unsafe_wf])
        db.flush()
        save_checkpoint(db, unsafe_wf, "application_prep", {}, is_safe_to_resume=False)

        stats = recover_interrupted_workflows(db)
        assert stats["recovered_safe"] == 1
        assert stats["flagged_for_review"] == 1

        db.refresh(safe_wf)
        db.refresh(unsafe_wf)
        assert safe_wf.status == "failed"
        assert unsafe_wf.status == "waiting_for_input"


def test_m13_daily_summary_workflow_and_overview(m13_env) -> None:
    _engine, factory, settings, _cfg = m13_env
    with factory() as db:
        u, _j = _seed_user_and_job(db)
        snap = get_or_create_preference_snapshot(db, u.id)
        assert is_daily_summary_due(snap) is True

        wf = AgentWorkflow(user_id=u.id, workflow_type="daily_summary", status="pending")
        db.add(wf)
        db.commit()

        done = asyncio.run(execute_workflow(db, u, wf, settings))
        assert done.status == "completed"
        assert done.result_summary["jobs_discovered"] == 1
        assert len(list(db.scalars(select(AgentWorkflowEvent).where(AgentWorkflowEvent.workflow_id == wf.id)).all())) >= 2

        ov = get_unified_agent_overview(db, u.id)
        assert ov["agent"]["is_agent_enabled"] is False
        assert ov["opportunities"]["total_jobs"] == 1


def test_m13_api_auth_and_controls(m13_env) -> None:
    _engine, factory, settings, _cfg = m13_env
    app = create_app(settings)

    def _override_db():
        with factory() as db:
            yield db

    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = _override_db

    with TestClient(app) as client:
        assert client.get("/api/v1/agent/overview").status_code == 401
        assert client.get("/api/v1/agent/workflows").status_code == 401
        assert (
            client.post(
                "/api/v1/auth/initialize",
                json={"email": "owner@example.com", "password": "StrongPassword123!"},
            ).status_code
            == 201
        )
        csrf = client.cookies.get(settings.csrf_cookie_name) or ""
        headers = {settings.csrf_header_name: csrf}

        assert client.get("/api/v1/agent/overview").status_code == 200
        assert client.post("/api/v1/agent/pause", headers=headers).json()["is_agent_paused"] is True
        assert client.post("/api/v1/agent/resume", headers=headers).json()["is_agent_paused"] is False

        wf = client.post(
            "/api/v1/agent/workflows",
            json={"workflow_type": "daily_summary", "idempotency_key": "idem-m13-1"},
            headers=headers,
        )
        assert wf.status_code == 201
        wf_id = wf.json()["id"]
        # Duplicate idempotency key returns same workflow!
        wf_dup = client.post(
            "/api/v1/agent/workflows",
            json={"workflow_type": "daily_summary", "idempotency_key": "idem-m13-1"},
            headers=headers,
        )
        assert wf_dup.json()["id"] == wf_id
        assert client.post(f"/api/v1/agent/workflows/{wf_id}/cancel", headers=headers).json()["status"] == "cancelled"

    app.dependency_overrides.clear()
