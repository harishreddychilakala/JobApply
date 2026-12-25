"""Comprehensive automated tests for Milestone 7 Application Management & Tracking."""

from datetime import datetime, timezone
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event, inspect
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings, get_settings
from app.database.session import get_db
from app.main import create_app
from app.models.job import Job

BACKEND_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def m7_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_m7.sqlite3"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()

    alembic_cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    command.upgrade(alembic_cfg, "head")

    engine = create_engine(db_url, connect_args={"check_same_thread": False})

    @event.listens_for(Engine, "connect")
    def _enable_fks(dbapi_connection, _connection_record) -> None:
        if dbapi_connection.__class__.__module__.startswith("sqlite3"):
            cur = dbapi_connection.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

    testing_session = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    settings = Settings(
        _env_file=None,
        environment="test",
        database_url=db_url,
        secret_key="unit-test-super-secret-key-not-for-production",
        discovery_scheduler_enabled=False,
        log_level="WARNING",
    )

    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings

    def _override_db():
        db = testing_session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db

    try:
        with TestClient(app) as client:
            yield {
                "client": client,
                "engine": engine,
                "alembic_cfg": alembic_cfg,
                "session_factory": testing_session,
            }
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
        get_settings.cache_clear()


def _init_owner(client: TestClient) -> tuple[int, dict[str, str]]:
    resp = client.post(
        "/api/v1/auth/initialize",
        json={"email": "owner@example.com", "password": "StrongPassword!2026"},
    )
    assert resp.status_code == 201
    return resp.json()["user"]["id"], {"X-CSRF-Token": resp.json()["csrf_token"]}


def test_m7_migration_auth_and_empty_analytics(m7_env) -> None:
    client: TestClient = m7_env["client"]
    engine = m7_env["engine"]
    alembic_cfg = m7_env["alembic_cfg"]

    tables = set(inspect(engine).get_table_names())
    assert {
        "job_applications",
        "application_status_history",
        "application_follow_ups",
        "interviews",
    }.issubset(tables)

    assert client.get("/api/v1/applications").status_code == 401
    assert client.get("/api/v1/applications/analytics/summary").status_code == 401
    assert client.post("/api/v1/applications", json={}).status_code == 401

    _user_id, _headers = _init_owner(client)

    # Zero-division guard: empty analytics must return None, not misleading 0%.
    stats = client.get("/api/v1/applications/analytics/summary").json()
    assert stats["total_applications"] == 0
    assert stats["interview_conversion_rate"] is None
    assert stats["offer_conversion_rate"] is None
    assert stats["avg_response_days"] is None

    command.downgrade(alembic_cfg, "0005_tailored_resumes")
    assert "job_applications" not in set(inspect(engine).get_table_names())
    command.upgrade(alembic_cfg, "head")
    assert "job_applications" in set(inspect(engine).get_table_names())


def test_full_application_lifecycle_duplicates_history_followups_interviews_analytics(m7_env) -> None:
    client: TestClient = m7_env["client"]
    session_factory = m7_env["session_factory"]
    user_id, headers = _init_owner(client)

    # Seed discovered job.
    with session_factory() as db:
        job = Job(
            user_id=user_id,
            source="adzuna",
            source_job_id="adz-101",
            title="Software Engineer",
            company_name="Acme Systems",
            location="Hyderabad",
            employment_type="full_time",
            workplace_type="hybrid",
            application_url="https://example.com/jobs/101",
            dedup_key="9" * 64,
            is_active=True,
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        job_id = str(job.id)

    # Create application from discovered job.
    created = client.post(
        "/api/v1/applications",
        json={
            "job_id": job_id,
            "company_name": "Acme Systems",
            "job_title": "Software Engineer",
            "job_url": "https://example.com/jobs/101",
            "location": "Hyderabad",
            "employment_type": "full_time",
            "application_status": "Interested",
            "notes": "Strong match.",
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    app_id = created.json()["id"]
    assert len(created.json()["status_history"]) == 1

    # Duplicate discovered job application prevented (409).
    dup = client.post(
        "/api/v1/applications",
        json={
            "job_id": job_id,
            "company_name": "Acme Systems",
            "job_title": "Software Engineer",
        },
        headers=headers,
    )
    assert dup.status_code == 409

    # Manual application without job_id succeeds.
    manual = client.post(
        "/api/v1/applications",
        json={
            "company_name": "External Co",
            "job_title": "Backend Intern",
            "application_status": "Applied",
            "application_date": "2026-12-01",
        },
        headers=headers,
    )
    assert manual.status_code == 201
    manual_id = manual.json()["id"]

    # Status progression builds history timeline.
    assert (
        client.patch(
            f"/api/v1/applications/{app_id}/status",
            json={"application_status": "Applied", "notes": "Submitted on employer site"},
            headers=headers,
        ).status_code
        == 200
    )
    iv_status = client.patch(
        f"/api/v1/applications/{app_id}/status",
        json={"application_status": "Interview", "notes": "Invited to Round 1"},
        headers=headers,
    )
    assert iv_status.status_code == 200
    assert len(iv_status.json()["status_history"]) == 3

    # Follow-up CRUD.
    fu = client.post(
        f"/api/v1/applications/{app_id}/follow-ups",
        json={"title": "Send thank-you note", "due_date": "2026-12-28"},
        headers=headers,
    )
    assert fu.status_code == 201
    fu_id = fu.json()["id"]
    fu_patch = client.patch(
        f"/api/v1/applications/{app_id}/follow-ups/{fu_id}",
        json={"completed": True},
        headers=headers,
    )
    assert fu_patch.status_code == 200
    assert fu_patch.json()["completed"] is True
    assert len(client.get(f"/api/v1/applications/{app_id}/follow-ups").json()) == 1

    # Interview CRUD.
    iv = client.post(
        f"/api/v1/applications/{app_id}/interviews",
        json={
            "interview_round": "Round 1",
            "interview_type": "Technical",
            "scheduled_at": datetime.now(timezone.utc).isoformat(),
            "meeting_link": "https://meet.example.com/round1",
            "interviewer": "Lead Engineer",
        },
        headers=headers,
    )
    assert iv.status_code == 201
    iv_id = iv.json()["id"]
    iv_upd = client.put(
        f"/api/v1/applications/{app_id}/interviews/{iv_id}",
        json={
            "interview_round": "Round 1",
            "interview_type": "Technical",
            "feedback": "Great API design",
            "result": "Passed",
        },
        headers=headers,
    )
    assert iv_upd.status_code == 200
    assert iv_upd.json()["result"] == "Passed"
    assert len(client.get(f"/api/v1/applications/{app_id}/interviews").json()) == 1

    # Analytics reflects exact counts & rates.
    stats = client.get("/api/v1/applications/analytics/summary").json()
    assert stats["total_applications"] == 2
    assert stats["submitted_applications"] == 2
    assert stats["interview_count"] == 1
    assert stats["interview_conversion_rate"] == 50.0
    assert stats["offer_conversion_rate"] == 0.0
    assert stats["avg_response_days"] is not None

    # Search filter & delete.
    filtered = client.get("/api/v1/applications?search=Acme")
    assert len(filtered.json()) == 1
    assert client.delete(f"/api/v1/applications/{manual_id}", headers=headers).status_code == 204
    assert len(client.get("/api/v1/applications").json()) == 1
