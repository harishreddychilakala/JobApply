"""Milestone 14 end-to-end workflow, IDOR isolation, security, backup/restore & safety validation suite."""

import asyncio
from pathlib import Path
import sqlite3
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings, get_settings
from app.core.logging import redact_sensitive_text
from app.database.session import get_db
from app.main import create_app
from app.models.application import JobApplication
from app.models.autonomous_application import ApplicationAttempt
from app.models.job import Job
from app.models.job_match import JobMatch
from app.models.notification import Notification
from app.models.profile import UserProfile
from app.models.resume import Resume, ResumeExtraction
from app.models.unified_agent import AgentWorkflow
from app.models.user import User
from app.services.agent_orchestrator.orchestrator import get_unified_agent_overview
from app.services.agent_orchestrator.workflow_engine import build_daily_career_summary
from app.services.autonomous_application.adapters.registry import ManualOnlyAdapter
from app.services.autonomous_application.daily_limit import get_daily_limit_status
from app.services.autonomous_application.execution_engine import process_attempt, _find_or_create_attempt
from app.services.agent_settings_service import get_or_create_agent_settings
from app.services.job_discovery.base_provider import NormalizedJobData
from app.services.job_discovery.deduplication_service import upsert_discovered_jobs
from app.services.notifications.notification_service import create_notification

BACKEND_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def m14_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "m14_e2e.sqlite3"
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
        gemini_api_key="AQ.Ab8RN6FakeTestKeyForM14ValidationOnly1234",
        gemini_model="gemini-3.5-flash-lite",
        groq_api_key="gsk_FakeTestKeyForM14Validation",
        secret_key="test-secret-key-for-m14-e2e-hs256-32bytes",
        frontend_url="http://localhost:5173",
        log_level="WARNING",
    )
    yield engine, factory, settings, db_file, tmp_path
    engine.dispose()


def test_m14_aq_gemini_and_all_secret_redaction() -> None:
    raw = (
        "gemini=AQ.Ab8RN6FakeSecretKey1234567890abcdef "
        "groq=gsk_FakeGroqSecretKey12345 "
        "xai=xai-FakeXaiSecretKey12345 "
        "tg=https://api.telegram.org/bot123456:AAGFakeToken/getUpdates "
        "db=postgresql://owner:SuperPass@host/neondb?sslmode=require "
        "lever=https://api.lever.co/v0/postings/co/1?key=LeverSecret"
    )
    redacted = redact_sensitive_text(raw)
    for forbidden in (
        "AQ.Ab8RN6FakeSecretKey1234567890abcdef",
        "gsk_FakeGroqSecretKey12345",
        "xai-FakeXaiSecretKey12345",
        "123456:AAGFakeToken",
        "SuperPass",
        "LeverSecret",
    ):
        assert forbidden not in redacted


def test_m14_csrf_revocation_and_idor_isolation(m14_env) -> None:
    _engine, factory, settings, _db_file, _tmp = m14_env
    app = create_app(settings)

    def _override_db():
        with factory() as db:
            yield db

    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = _override_db

    with TestClient(app) as client:
        # 1. Initialize owner
        init = client.post(
            "/api/v1/auth/initialize",
            json={"email": "owner@example.com", "password": "StrongPassword123!"},
        )
        assert init.status_code == 201
        csrf = client.cookies.get(settings.csrf_cookie_name) or ""
        headers = {settings.csrf_header_name: csrf}

        # 2. Mutating cookie request WITHOUT CSRF header MUST fail with 403.
        no_csrf = client.post("/api/v1/agent/pause")
        assert no_csrf.status_code == 403

        # 3. Duplicate owner initialization MUST fail with 409.
        dup_init = client.post(
            "/api/v1/auth/initialize",
            json={"email": "attacker@example.com", "password": "StrongPassword123!"},
        )
        assert dup_init.status_code == 409

        # 4. Seed a separate second user row to test object-ID isolation (IDOR).
        with factory() as db:
            other = User(email="other@example.com", password_hash="hashed", is_active=True)
            db.add(other)
            db.flush()
            other_job = Job(
                user_id=other.id,
                source="greenhouse",
                source_job_id="other-1",
                title="Private Role",
                company_name="OtherCo",
                dedup_key=uuid4().hex + uuid4().hex,
                is_active=True,
            )
            other_wf = AgentWorkflow(user_id=other.id, workflow_type="discover_jobs", status="pending")
            db.add_all([other_job, other_wf])
            db.commit()
            other_job_id, other_wf_id = str(other_job.id), str(other_wf.id)

        assert client.get(f"/api/v1/jobs/{other_job_id}").status_code == 404
        assert client.get(f"/api/v1/agent/workflows/{other_wf_id}").status_code == 404

        # 5. Logout revokes JWT server-side -> reuse returns 401.
        saved_cookie = client.cookies.get(settings.access_cookie_name)
        assert client.post("/api/v1/auth/logout", headers=headers).status_code == 200
        assert (
            client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {saved_cookie}"},
            ).status_code
            == 401
        )
    app.dependency_overrides.clear()


def test_m14_end_to_end_pipeline_and_backup_restore(m14_env) -> None:
    _engine, factory, settings, db_file, tmp_path = m14_env
    with factory() as db:
        # 1. Owner + profile + confirmed master resume
        owner = User(email="owner@example.com", password_hash="hashed", is_active=True)
        db.add(owner)
        db.flush()
        db.add(UserProfile(user_id=owner.id, full_name="Owner Name", country="India"))
        resume = Resume(
            user_id=owner.id,
            original_filename="master.pdf",
            storage_key="a" * 32 + ".pdf",
            file_type="pdf",
            file_size=500,
            file_hash="hash-m14-master",
            parsing_status="completed",
            ai_analysis_status="completed",
            is_master_resume=True,
        )
        db.add(resume)
        db.flush()
        db.add(
            ResumeExtraction(
                resume_id=resume.id,
                user_id=owner.id,
                extracted_profile={"skill_entries": [{"name": "Python"}, {"name": "FastAPI"}]},
                extraction_status="confirmed",
            )
        )
        db.commit()

        # 2. Discover & deduplicate across sources
        new_c, upd_c = upsert_discovered_jobs(
            db,
            owner.id,
            [
                NormalizedJobData(
                    source="adzuna",
                    source_job_id="adz-m14-1",
                    title="Backend Intern",
                    company_name="Acme",
                    location="Bengaluru",
                    employment_type="internship",
                    workplace_type="hybrid",
                    application_url="https://acme.example/apply/1",
                ),
                NormalizedJobData(
                    source="groq",
                    source_job_id="groq-m14-1",
                    title="Backend Intern",
                    company_name="Acme",
                    location="Bengaluru",
                    employment_type="internship",
                    workplace_type="hybrid",
                    application_url="https://acme.example/apply/1?utm_source=groq",
                ),
            ],
        )
        assert new_c == 1 and upd_c == 1
        job = db.scalar(select(Job).where(Job.user_id == owner.id).limit(1))

        # 3. M5 Match record (high score, meets requirements)
        db.add(
            JobMatch(
                user_id=owner.id,
                job_id=job.id,
                resume_id=resume.id,
                algorithm_version="1.0.0",
                input_hash=uuid4().hex + uuid4().hex,
                overall_score=88.0,
                eligibility_status="meets_requirements",
                explanation="Strong Python/FastAPI overlap.",
                is_latest=True,
            )
        )
        db.commit()

        # 4. M9 prepare & route manual-only ATS (never fakes submission!)
        attempt, created = _find_or_create_attempt(db, owner.id, job)
        assert created is True
        cfg = get_or_create_agent_settings(db, owner.id)
        assert cfg.is_agent_enabled is False  # Default safe state
        assert cfg.daily_application_limit == 10

        manual_adapters = {"adzuna": ManualOnlyAdapter("adzuna", "Adzuna", "Manual only")}
        processed = process_attempt(db, owner, attempt, settings, adapters=manual_adapters, prepare_only=True)
        # Sensitive questions pause at awaiting_user_input -> never blindly submits.
        assert processed.state == "awaiting_user_input"
        assert get_daily_limit_status(db, owner.id, cfg).submitted_today == 0

        # 5. M7 application tracking record
        db.add(
            JobApplication(
                user_id=owner.id,
                job_id=job.id,
                company_name=job.company_name,
                job_title=job.title,
                application_status="Preparing",
            )
        )
        db.commit()

        # 6. M10 notification + M13 daily summary + overview
        notif = create_notification(
            db,
            owner.id,
            settings,
            event_type="application_ready_for_review",
            title="Review needed",
            message="Application prepared for Acme.",
            severity="info",
            related_job_id=job.id,
        )
        assert notif is not None
        summary = build_daily_career_summary(db, owner.id, settings)
        assert summary["jobs_discovered"] == 1
        assert summary["applications_submitted_confirmed"] == 0
        ov = get_unified_agent_overview(db, owner.id)
        assert ov["agent"]["is_agent_enabled"] is False
        assert ov["applications"]["tracked_total"] == 1

    # 7. Isolated backup & restore verification on SQLite copy
    backup_path = tmp_path / "backup_m14.sqlite3"
    restored_path = tmp_path / "restored_m14.sqlite3"
    with sqlite3.connect(db_file) as src, sqlite3.connect(backup_path) as dst:
        src.backup(dst)
    restored_path.write_bytes(backup_path.read_bytes())
    with sqlite3.connect(restored_path) as rc:
        assert rc.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1
        assert rc.execute("SELECT COUNT(*) FROM job_applications").fetchone()[0] == 1
        assert rc.execute("SELECT COUNT(*) FROM notifications").fetchone()[0] >= 1
        assert rc.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0012_application_profile_answers"
