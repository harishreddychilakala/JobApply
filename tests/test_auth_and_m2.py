"""Comprehensive tests for Milestone 2: auth, CSRF, profile, skills, preferences, agent settings."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event, inspect, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings, get_settings
from app.core.security import verify_password
from app.database.session import get_db
from app.main import create_app
from app.models.user import User

BACKEND_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def m2_db_url(tmp_path: Path) -> str:
    db_file = tmp_path / "test_m2.sqlite3"
    return f"sqlite:///{db_file.as_posix()}"


@pytest.fixture
def m2_settings(m2_db_url: str) -> Settings:
    return Settings(
        _env_file=None,
        environment="test",
        database_url=m2_db_url,
        secret_key="unit-test-super-secret-key-not-for-production",
        access_token_expire_minutes=60,
        jwt_algorithm="HS256",
        cookie_secure=False,
        frontend_url="http://localhost:5173",
        log_level="WARNING",
    )


@pytest.fixture
def m2_engine(m2_db_url: str, monkeypatch: pytest.MonkeyPatch):
    # Point Alembic env.py at the isolated test database URL.
    monkeypatch.setenv("DATABASE_URL", m2_db_url)
    get_settings.cache_clear()

    alembic_cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    command.upgrade(alembic_cfg, "head")

    engine = create_engine(m2_db_url, connect_args={"check_same_thread": False})

    @event.listens_for(Engine, "connect")
    def _enable_sqlite_fks(dbapi_connection, _connection_record) -> None:
        if dbapi_connection.__class__.__module__.startswith("sqlite3"):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    try:
        yield engine, alembic_cfg
    finally:
        engine.dispose()
        get_settings.cache_clear()


@pytest.fixture
def m2_client(m2_settings: Settings, m2_engine):
    engine, _alembic_cfg = m2_engine
    testing_session = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    app = create_app(m2_settings)
    app.dependency_overrides[get_settings] = lambda: m2_settings

    def override_get_db():
        db = testing_session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db

    with TestClient(app) as client:
        yield client, testing_session

    app.dependency_overrides.clear()


def _init_owner(
    client: TestClient,
    email: str = "owner@example.com",
    password: str = "StrongOwnerPass!2026",
    full_name: str = "Alex Morgan",
    setup_token: str | None = None,
) -> dict:
    payload: dict = {"email": email, "password": password, "full_name": full_name}
    if setup_token is not None:
        payload["setup_token"] = setup_token
    response = client.post("/api/v1/auth/initialize", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_alembic_migration_upgrade_and_downgrade(m2_engine) -> None:
    engine, alembic_cfg = m2_engine
    tables = set(inspect(engine).get_table_names())
    assert {
        "users",
        "revoked_tokens",
        "user_profiles",
        "user_skills",
        "job_preferences",
        "agent_settings",
    }.issubset(tables)

    command.downgrade(alembic_cfg, "base")
    tables_after_down = set(inspect(engine).get_table_names())
    assert "users" not in tables_after_down
    assert "user_profiles" not in tables_after_down

    # Re-apply cleanly
    command.upgrade(alembic_cfg, "head")
    assert "users" in set(inspect(engine).get_table_names())


def test_protected_endpoints_reject_unauthenticated_requests(m2_client) -> None:
    client, _ = m2_client
    for method, path in [
        ("GET", "/api/v1/auth/me"),
        ("GET", "/api/v1/profile"),
        ("PUT", "/api/v1/profile"),
        ("GET", "/api/v1/profile/skills"),
        ("POST", "/api/v1/profile/skills"),
        ("GET", "/api/v1/preferences"),
        ("PUT", "/api/v1/preferences"),
        ("GET", "/api/v1/agent-settings"),
        ("PUT", "/api/v1/agent-settings"),
    ]:
        resp = client.request(method, path)
        assert resp.status_code == 401, f"{method} {path} returned {resp.status_code}"


def test_initialize_owner_argon2_hash_and_duplicate_prevention(m2_client) -> None:
    client, session_factory = m2_client

    status_before = client.get("/api/v1/auth/status")
    assert status_before.status_code == 200
    assert status_before.json()["initialized"] is False

    session_data = _init_owner(client)
    assert session_data["user"]["email"] == "owner@example.com"
    assert "password" not in session_data["user"]
    assert "password_hash" not in session_data["user"]
    assert "jobpilot_access_token" in client.cookies
    assert "jobpilot_csrf_token" in client.cookies

    # Verify Argon2id hash stored in DB, never plaintext.
    with session_factory() as db:
        user = db.scalar(select(User))
        assert user is not None
        assert user.password_hash.startswith("$argon2")
        assert user.password_hash != "StrongOwnerPass!2026"
        assert verify_password("StrongOwnerPass!2026", user.password_hash) is True

    # Status now reports initialized.
    status_after = client.get("/api/v1/auth/status")
    assert status_after.json()["initialized"] is True

    # Second initialization attempt must be blocked.
    duplicate = client.post(
        "/api/v1/auth/initialize",
        json={"email": "other@example.com", "password": "AnotherStrongPassword!1"},
    )
    assert duplicate.status_code == 409


def test_initialize_enforces_setup_token_when_configured(m2_db_url: str, m2_engine) -> None:
    engine, _ = m2_engine
    testing_session = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    secured_settings = Settings(
        _env_file=None,
        environment="test",
        database_url=m2_db_url,
        secret_key="unit-test-super-secret-key-not-for-production",
        owner_setup_token="one-time-secret-setup-code",
        log_level="WARNING",
    )
    app = create_app(secured_settings)
    app.dependency_overrides[get_settings] = lambda: secured_settings
    app.dependency_overrides[get_db] = lambda: (yield from _yield_session(testing_session))

    try:
        with TestClient(app) as client:
            assert client.get("/api/v1/auth/status").json()["setup_token_required"] is True
            denied = client.post(
                "/api/v1/auth/initialize",
                json={"email": "owner@example.com", "password": "StrongOwnerPass!2026"},
            )
            assert denied.status_code == 403

            allowed = client.post(
                "/api/v1/auth/initialize",
                json={
                    "email": "owner@example.com",
                    "password": "StrongOwnerPass!2026",
                    "setup_token": "one-time-secret-setup-code",
                },
            )
            assert allowed.status_code == 201
    finally:
        app.dependency_overrides.clear()


def _yield_session(factory):
    db = factory()
    try:
        yield db
    finally:
        db.close()


def test_login_invalid_password_csrf_and_logout_revocation(m2_client) -> None:
    client, _ = m2_client
    session_data = _init_owner(client)
    csrf_token = session_data["csrf_token"]

    # Mutating cookie request without CSRF header must be rejected with 403.
    missing_csrf = client.put("/api/v1/profile", json={"full_name": "Blocked"})
    assert missing_csrf.status_code == 403

    # Logout with valid CSRF header revokes token and clears cookies.
    logout_resp = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf_token})
    assert logout_resp.status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 401

    # Wrong password rejected.
    bad_login = client.post(
        "/api/v1/auth/login",
        json={"email": "owner@example.com", "password": "WrongPassword!"},
    )
    assert bad_login.status_code == 401

    # Valid login works and returns new CSRF token.
    good_login = client.post(
        "/api/v1/auth/login",
        json={"email": "OWNER@example.com", "password": "StrongOwnerPass!2026"},
    )
    assert good_login.status_code == 200
    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == "owner@example.com"

    # Replaying a revoked JWT via Authorization Bearer header must be rejected.
    revoked_jwt = client.cookies.get("jobpilot_access_token")
    new_csrf = good_login.json()["csrf_token"]
    assert client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": new_csrf}).status_code == 200

    replay = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {revoked_jwt}"},
    )
    assert replay.status_code == 401


def test_profile_and_skills_crud_with_duplicate_prevention(m2_client) -> None:
    client, _ = m2_client
    csrf = _init_owner(client)["csrf_token"]
    headers = {"X-CSRF-Token": csrf}

    # Initial profile created during init.
    initial_profile = client.get("/api/v1/profile")
    assert initial_profile.status_code == 200
    assert initial_profile.json()["full_name"] == "Alex Morgan"

    # Update profile including JSON arrays.
    updated_payload = {
        "full_name": "Alex Morgan Jr.",
        "phone_number": "+91 9876543210",
        "country": "India",
        "state": "Telangana",
        "city": "Hyderabad",
        "university": "Tech University",
        "degree": "B.Tech",
        "specialization": "Computer Science",
        "graduation_year": 2026,
        "current_status": "Final Year Student",
        "experience_level": "Student / Intern",
        "linkedin_url": "https://linkedin.com/in/alexmorgan",
        "github_url": "https://github.com/alexmorgan",
        "portfolio_url": "https://alexmorgan.dev",
        "certifications": [
            {
                "name": "AWS Cloud Practitioner",
                "issuer": "Amazon Web Services",
                "issue_year": 2025,
                "credential_url": "https://aws.amazon.com/verification/demo",
            }
        ],
        "languages": [{"language": "English", "proficiency": "Fluent"}],
    }
    put_profile = client.put("/api/v1/profile", json=updated_payload, headers=headers)
    assert put_profile.status_code == 200
    assert put_profile.json()["city"] == "Hyderabad"
    assert len(put_profile.json()["certifications"]) == 1

    # Invalid URL scheme rejected.
    bad_url = client.put(
        "/api/v1/profile",
        json={"linkedin_url": "javascript:alert(1)"},
        headers=headers,
    )
    assert bad_url.status_code == 422

    # Skills CRUD + case-insensitive duplicate protection.
    skill_resp = client.post(
        "/api/v1/profile/skills",
        json={
            "skill_name": "TypeScript",
            "skill_category": "Frontend",
            "proficiency_level": "Advanced",
        },
        headers=headers,
    )
    assert skill_resp.status_code == 201
    skill_id = skill_resp.json()["id"]

    dup_skill = client.post(
        "/api/v1/profile/skills",
        json={"skill_name": "typescript", "skill_category": "Frontend"},
        headers=headers,
    )
    assert dup_skill.status_code == 409

    listed = client.get("/api/v1/profile/skills")
    assert listed.status_code == 200
    assert len(listed.json()) == 1

    edited = client.put(
        f"/api/v1/profile/skills/{skill_id}",
        json={
            "skill_name": "TypeScript",
            "skill_category": "Full-Stack",
            "proficiency_level": "Expert",
        },
        headers=headers,
    )
    assert edited.status_code == 200
    assert edited.json()["proficiency_level"] == "Expert"

    deleted = client.delete(f"/api/v1/profile/skills/{skill_id}", headers=headers)
    assert deleted.status_code == 204
    assert client.get("/api/v1/profile/skills").json() == []


def test_preferences_and_agent_settings_defaults_and_persistence(m2_client) -> None:
    client, _ = m2_client
    csrf = _init_owner(client)["csrf_token"]
    headers = {"X-CSRF-Token": csrf}

    # Verify default agent settings match Milestone 2 spec strictly.
    agent_defaults = client.get("/api/v1/agent-settings").json()
    assert agent_defaults["search_frequency_hours"] == 6
    assert agent_defaults["daily_application_limit"] == 10
    assert agent_defaults["application_mode"] == "autonomous"
    assert agent_defaults["auto_tailor_resume"] is True
    assert agent_defaults["maintain_master_resume"] is True
    assert agent_defaults["save_resume_versions"] is True
    assert agent_defaults["is_agent_enabled"] is False

    # Update preferences and verify salary validation.
    bad_salary = client.put(
        "/api/v1/preferences",
        json={"minimum_salary": 100000, "maximum_salary": 50000},
        headers=headers,
    )
    assert bad_salary.status_code == 422

    prefs_resp = client.put(
        "/api/v1/preferences",
        json={
            "desired_roles": ["Backend Engineer", "backend engineer", "Full-Stack Intern"],
            "preferred_job_types": ["Internship", "Full-time"],
            "preferred_locations": ["Hyderabad", "Remote"],
            "preferred_work_modes": ["Remote", "Hybrid"],
            "preferred_technologies": ["Python", "FastAPI", "React"],
            "minimum_salary": 50000,
            "maximum_salary": 95000,
            "salary_currency": "usd",
            "minimum_match_score": 80,
        },
        headers=headers,
    )
    assert prefs_resp.status_code == 200
    prefs_data = prefs_resp.json()
    assert prefs_data["desired_roles"] == ["Backend Engineer", "Full-Stack Intern"]
    assert prefs_data["salary_currency"] == "USD"
    assert prefs_data["minimum_match_score"] == 80

    # Update agent settings while keeping agent disabled.
    updated_agent = client.put(
        "/api/v1/agent-settings",
        json={
            "search_frequency_hours": 12,
            "daily_application_limit": 5,
            "application_mode": "assisted",
            "auto_tailor_resume": True,
            "maintain_master_resume": True,
            "save_resume_versions": False,
            "is_agent_enabled": False,
        },
        headers=headers,
    )
    assert updated_agent.status_code == 200
    assert updated_agent.json()["search_frequency_hours"] == 12
    assert updated_agent.json()["daily_application_limit"] == 5
    assert updated_agent.json()["application_mode"] == "assisted"
    assert updated_agent.json()["save_resume_versions"] is False
    assert updated_agent.json()["is_agent_enabled"] is False
