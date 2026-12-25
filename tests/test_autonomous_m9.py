"""Comprehensive mocked tests for Milestone 9 Autonomous AI Job Application Engine."""

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker

from app.api.routes.autonomous_applications import get_application_adapters
from app.core.config import Settings, get_settings
from app.core.logging import redact_sensitive_text
from app.database.session import get_db
from app.main import create_app
from app.models.application import JobApplication
from app.models.autonomous_application import ApplicationAttempt, ApplicationExecutionLog
from app.models.job import Job
from app.models.job_match import JobMatch
from app.models.profile import UserProfile
from app.models.resume import Resume, ResumeExtraction
from app.models.user import User
from app.services.agent_settings_service import get_or_create_agent_settings
from app.services.autonomous_application.adapters.base_adapter import (
    SubmissionPayload,
    SubmissionTimeoutError,
)
from app.services.autonomous_application.adapters.greenhouse_adapter import GreenhouseApplicationAdapter
from app.services.autonomous_application.adapters.lever_adapter import LeverApplicationAdapter
from app.services.autonomous_application.adapters.registry import (
    AshbyApplicationAdapter,
    ManualOnlyAdapter,
    SmartRecruitersApplicationAdapter,
)
from app.services.autonomous_application.daily_limit import get_daily_limit_status
from app.services.autonomous_application.eligibility_gate import evaluate_job_eligibility
from app.services.autonomous_application.execution_engine import make_idempotency_key

BACKEND_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def m9_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_m9.sqlite3"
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
        gemini_api_key="",
        secret_key="test-secret-key-for-m9-suite-hs256-32bytes",
        frontend_url="http://localhost:5173",
        log_level="WARNING",
    )

    yield engine, factory, settings, alembic_cfg
    engine.dispose()


def _seed_owner_and_resume(db) -> tuple[User, Resume]:
    user = User(email="owner@example.com", password_hash="hashed", is_active=True)
    db.add(user)
    db.flush()
    db.add(
        UserProfile(
            user_id=user.id,
            full_name="Ada Lovelace",
            phone_number="+91-9000000000",
            city="Bengaluru",
            country="India",
            university="IIT Demo",
            degree="B.Tech",
            specialization="Computer Science",
            graduation_year=2026,
        )
    )
    resume = Resume(
        user_id=user.id,
        original_filename="master.pdf",
        storage_key="private/master.pdf",
        file_type="pdf",
        file_size=1024,
        file_hash="hash-master-1",
        parsing_status="completed",
        ai_analysis_status="completed",
        is_master_resume=True,
    )
    db.add(resume)
    db.flush()
    db.add(
        ResumeExtraction(
            resume_id=resume.id,
            user_id=user.id,
            extracted_profile={
                "personal_info": {"full_name": "Ada Lovelace", "email": "owner@example.com"},
                "education": [{"institution": "IIT Demo", "degree": "B.Tech"}],
                "skill_entries": [{"name": "Python"}, {"name": "FastAPI"}],
                "experience": [{"company": "Lab", "role": "Intern", "duration": "2025"}],
                "projects": [{"name": "JobPilot"}],
            },
            extraction_model="gemini-2.5-flash",
            extraction_status="confirmed",
        )
    )
    db.commit()
    db.refresh(user)
    db.refresh(resume)
    return user, resume


def _make_job(
    db,
    user_id: int,
    *,
    source: str = "greenhouse",
    source_job_id: str | None = None,
    company: str = "Acme Corp",
    title: str = "Backend Intern",
    url: str | None = "https://boards.greenhouse.io/acme/jobs/12345",
    is_active: bool = True,
    raw_data: dict | None = None,
) -> Job:
    job_id_token = source_job_id or str(uuid4().int)[:8]
    job = Job(
        user_id=user_id,
        source=source,
        source_job_id=job_id_token,
        title=title,
        company_name=company,
        description="Build Python APIs.",
        location="Bengaluru, India",
        employment_type="internship",
        workplace_type="hybrid",
        application_url=url,
        dedup_key=uuid4().hex + uuid4().hex,
        is_active=is_active,
        raw_data=raw_data or {"board_token": "acme"},
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


def _make_match(
    db,
    user_id: int,
    job_id,
    resume_id: int,
    *,
    score: float = 85.0,
    eligibility: str = "meets_requirements",
) -> JobMatch:
    match = JobMatch(
        user_id=user_id,
        job_id=job_id,
        resume_id=resume_id,
        algorithm_version="1.0.0",
        input_hash=uuid4().hex + uuid4().hex,
        overall_score=score,
        eligibility_status=eligibility,
        explanation="Automated test match evaluation.",
        is_latest=True,
    )
    db.add(match)
    db.commit()
    db.refresh(match)
    return match


def test_m9_secret_redaction() -> None:
    raw = "POST https://api.lever.co/v0/postings/acme/1?key=SECRETKEY123 Authorization: Basic YWJjOjEyMw== Bearer tok_999"
    redacted = redact_sensitive_text(raw)
    assert "SECRETKEY123" not in redacted
    assert "YWJjOjEyMw==" not in redacted
    assert "tok_999" not in redacted


def test_m9_migration_tables_and_downgrade(m9_env) -> None:
    engine, _factory, _settings, alembic_cfg = m9_env
    tables = set(inspect(engine).get_table_names())
    for expected in (
        "application_agent_runs",
        "application_attempts",
        "application_questions",
        "application_answers",
        "application_execution_logs",
    ):
        assert expected in tables

    cols = {c["name"] for c in inspect(engine).get_columns("agent_settings")}
    assert "is_agent_paused" in cols
    assert "autonomous_min_match_score" in cols
    assert "verified_answer_policies" in cols

    command.downgrade(alembic_cfg, "0006_application_tracking")
    command.upgrade(alembic_cfg, "head")


def test_m9_eligibility_gate_rules(m9_env) -> None:
    _engine, factory, _settings, _cfg = m9_env
    with factory() as db:
        user, resume = _seed_owner_and_resume(db)
        cfg = get_or_create_agent_settings(db, user.id)
        cfg.excluded_companies = ["BlockedInc"]
        cfg.excluded_job_titles = ["Principal"]
        cfg.autonomous_min_match_score = 75.0
        db.commit()

        good_job = _make_job(db, user.id)
        _make_match(db, user.id, good_job.id, resume.id, score=82.0, eligibility="meets_requirements")
        assert evaluate_job_eligibility(db, user.id, good_job, cfg).passed is True

        # Inactive + invalid URL + excluded company/title + passed deadline
        bad_job = _make_job(
            db,
            user.id,
            company="BlockedInc",
            title="Principal Engineer",
            url="javascript:alert(1)",
            is_active=False,
            raw_data={"deadline": (date.today() - timedelta(days=2)).isoformat()},
        )
        res = evaluate_job_eligibility(db, user.id, bad_job, cfg)
        assert res.passed is False
        assert len(res.reasons) >= 4

        # Failed mandatory requirement must block even with high score!
        mandatory_fail = _make_job(db, user.id, company="StrictCo")
        _make_match(db, user.id, mandatory_fail.id, resume.id, score=98.0, eligibility="does_not_meet_mandatory")
        res2 = evaluate_job_eligibility(db, user.id, mandatory_fail, cfg)
        assert res2.passed is False
        assert any("does_not_meet_mandatory" in r for r in res2.reasons)

        # Insufficient info requires manual review.
        insuff = _make_job(db, user.id, company="VagueCo")
        _make_match(db, user.id, insuff.id, resume.id, score=80.0, eligibility="insufficient_information")
        res3 = evaluate_job_eligibility(db, user.id, insuff, cfg)
        assert res3.passed is True
        assert res3.requires_manual_review is True


def test_m9_authorized_adapters_mock_transport_and_timeout() -> None:
    payload = SubmissionPayload(
        idempotency_key="jp-test-1",
        source_job_id="12345",
        application_url="https://boards.greenhouse.io/acme/jobs/12345",
        candidate_name="Ada Lovelace",
        candidate_email="owner@example.com",
        candidate_phone="+91-9000000000",
        answers={"availability": "Immediate"},
        raw_job_data={"board_token": "acme", "site_token": "acme"},
    )

    assert GreenhouseApplicationAdapter("").is_authorized() is False
    assert LeverApplicationAdapter("").is_authorized() is False
    assert AshbyApplicationAdapter("").is_authorized() is False
    assert SmartRecruitersApplicationAdapter("").is_authorized() is False

    gh_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(200, json={"id": 998877})
        )
    )
    gh_res = GreenhouseApplicationAdapter("fake-gh-key", http_client=gh_client).submit_application(payload)
    assert gh_res.submitted is True
    assert gh_res.confirmation_id == "998877"

    lever_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(200, json={"applicationId": "lev-123"})
        )
    )
    lever_res = LeverApplicationAdapter("fake-lever-key", http_client=lever_client).submit_application(payload)
    assert lever_res.submitted is True
    assert lever_res.confirmation_id == "lev-123"

    ashby_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(200, json={"success": True, "results": {"submittedApplicationId": "ash-1"}})
        )
    )
    assert AshbyApplicationAdapter("fake-ashby-key", http_client=ashby_client).submit_application(payload).confirmation_id == "ash-1"

    sr_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(201, json={"id": "sr-42"})
        )
    )
    assert SmartRecruitersApplicationAdapter("fake-sr-key", http_client=sr_client).submit_application(payload).confirmation_id == "sr-42"

    # Timeout must raise SubmissionTimeoutError (uncertain outcome).
    def timeout_handler(_req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    with pytest.raises(SubmissionTimeoutError):
        GreenhouseApplicationAdapter(
            "fake-gh-key", http_client=httpx.Client(transport=httpx.MockTransport(timeout_handler))
        ).submit_application(payload)


def test_m9_full_api_workflow_review_submit_timeout_retry_and_daily_limit(m9_env) -> None:
    _engine, factory, settings, _cfg = m9_env

    timeout_mode = {"active": False}

    def gh_handler(_req: httpx.Request) -> httpx.Response:
        if timeout_mode["active"]:
            raise httpx.ReadTimeout("network dropped")
        return httpx.Response(200, json={"id": "gh-confirmed-1"})

    mock_adapters = {
        "greenhouse": GreenhouseApplicationAdapter(
            "fake-gh-key", http_client=httpx.Client(transport=httpx.MockTransport(gh_handler))
        ),
        "adzuna": ManualOnlyAdapter("adzuna", "Adzuna", "Manual only"),
    }

    app = create_app(settings)

    def _override_db():
        with factory() as db:
            yield db

    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_application_adapters] = lambda: mock_adapters

    with TestClient(app) as client:
        # Unauthenticated rejected.
        assert client.get("/api/v1/autonomous/dashboard").status_code == 401

        # Initialize owner account.
        assert (
            client.post(
                "/api/v1/auth/initialize",
                json={"email": "owner@example.com", "password": "StrongPassword123!"},
            ).status_code
            == 201
        )
        csrf = client.cookies.get(settings.csrf_cookie_name) or ""
        headers = {settings.csrf_header_name: csrf}

        # Seed profile, confirmed master resume, and two jobs via DB.
        with factory() as db:
            owner = db.scalar(select(User).limit(1))
            profile = db.scalar(select(UserProfile).where(UserProfile.user_id == owner.id).limit(1))
            if profile is None:
                profile = UserProfile(user_id=owner.id, full_name="Ada Lovelace", country="India")
                db.add(profile)
            else:
                profile.full_name = "Ada Lovelace"
                profile.country = "India"
            resume = Resume(
                user_id=owner.id,
                original_filename="m.pdf",
                storage_key="p/m.pdf",
                file_type="pdf",
                file_size=100,
                file_hash="h1",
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
                    extracted_profile={"personal_info": {"full_name": "Ada Lovelace"}},
                    extraction_status="confirmed",
                )
            )
            job1 = _make_job(db, owner.id, source="greenhouse", company="Acme", title="SWE Intern")
            _make_match(db, owner.id, job1.id, resume.id, score=90.0, eligibility="meets_requirements")
            job2 = _make_job(db, owner.id, source="adzuna", company="ManualCo", title="QA Intern")
            _make_match(db, owner.id, job2.id, resume.id, score=88.0, eligibility="meets_requirements")
            job3 = _make_job(db, owner.id, source="greenhouse", company="TimeoutCo", title="Data Intern")
            _make_match(db, owner.id, job3.id, resume.id, score=91.0, eligibility="meets_requirements")
            job1_id, job2_id, job3_id = str(job1.id), str(job2.id), str(job3.id)

        # Agent disabled by default -> non-prepare run blocked (409).
        assert client.post("/api/v1/autonomous/runs/start", json={}, headers=headers).status_code == 409

        # Enable agent with daily_application_limit=2.
        upd = client.put(
            "/api/v1/autonomous/settings",
            json={
                "is_agent_enabled": True,
                "is_agent_paused": False,
                "daily_application_limit": 2,
                "autonomous_min_match_score": 70.0,
                "resume_selection_policy": "master_only",
                "max_submission_retries": 2,
            },
            headers=headers,
        )
        assert upd.status_code == 200

        # Run job1 -> pauses at awaiting_user_input for sensitive/legal questions!
        run1 = client.post(
            "/api/v1/autonomous/runs/start",
            json={"job_ids": [job1_id]},
            headers=headers,
        )
        assert run1.status_code == 200
        assert run1.json()["awaiting_input_count"] == 1

        attempts = client.get("/api/v1/autonomous/attempts").json()
        a1_id = attempts[0]["id"]
        detail1 = client.get(f"/api/v1/autonomous/attempts/{a1_id}").json()
        assert detail1["state"] == "awaiting_user_input"
        assert detail1["idempotency_key"].startswith("jp-")

        pending_qs = [q for q in detail1["questions"] if q["answer"]["needs_user_review"]]
        assert len(pending_qs) >= 3  # availability, work_authorization, sponsorship, consent

        # Confirm all required/sensitive answers & save as policy -> auto-submits via mocked GH adapter!
        confirm_resp = client.post(
            f"/api/v1/autonomous/attempts/{a1_id}/answers",
            json={
                "answers": [
                    {
                        "question_id": q["id"],
                        "answer_text": "Yes, confirmed",
                        "confirmed": True,
                        "save_as_policy": True,
                    }
                    for q in pending_qs
                ],
                "proceed_to_submit": True,
            },
            headers=headers,
        )
        assert confirm_resp.status_code == 200
        done1 = confirm_resp.json()
        assert done1["state"] == "submitted"
        assert done1["external_confirmation_id"] == "gh-confirmed-1"
        assert done1["job_application_id"] is not None
        assert len(done1["execution_logs"]) >= 5

        # M7 JobApplication record created automatically upon confirmation.
        with factory() as db:
            m7_rows = list(db.scalars(select(JobApplication)).all())
            assert len(m7_rows) == 1
            assert m7_rows[0].application_status == "Applied"

        # Duplicate prevention: running job1 again skips it.
        dup_run = client.post(
            "/api/v1/autonomous/runs/start",
            json={"job_ids": [job1_id]},
            headers=headers,
        ).json()
        assert dup_run["skipped_count"] == 1
        assert dup_run["submitted_count"] == 0

        # Unauthorized source (Adzuna) hands off to manual_action_required (does NOT consume quota).
        run2 = client.post(
            "/api/v1/autonomous/runs/start",
            json={"job_ids": [job2_id]},
            headers=headers,
        ).json()
        assert run2["manual_action_count"] == 1

        # Uncertain timeout blocks blind retry!
        timeout_mode["active"] = True
        run3 = client.post(
            "/api/v1/autonomous/runs/start",
            json={"job_ids": [job3_id]},
            headers=headers,
        ).json()
        assert run3["manual_action_count"] == 1

        all_attempts = client.get("/api/v1/autonomous/attempts").json()
        t_attempt = next(a for a in all_attempts if a["job_id"] == job3_id)
        assert t_attempt["requires_status_verification"] is True

        # Blind retry MUST fail with 409.
        blind = client.post(
            f"/api/v1/autonomous/attempts/{t_attempt['id']}/retry",
            json={"status_verified_not_submitted": False},
            headers=headers,
        )
        assert blind.status_code == 409

        # Once status verified not submitted, retry succeeds!
        timeout_mode["active"] = False
        verified_retry = client.post(
            f"/api/v1/autonomous/attempts/{t_attempt['id']}/retry",
            json={"status_verified_not_submitted": True},
            headers=headers,
        )
        assert verified_retry.status_code == 200
        assert verified_retry.json()["state"] == "submitted"

        # Daily limit (2/2) is now reached!
        dash = client.get("/api/v1/autonomous/dashboard").json()
        assert dash["daily_limit"]["submitted_today"] == 2
        assert dash["daily_limit"]["remaining"] == 0
        assert dash["daily_limit"]["limit_reached"] is True

        # Pause / resume and quick-exclude company work.
        assert client.post("/api/v1/autonomous/agent/pause", headers=headers).json()["is_agent_paused"] is True
        assert client.post("/api/v1/autonomous/agent/resume", headers=headers).json()["is_agent_paused"] is False
        assert "BadCorp" in client.post(
            "/api/v1/autonomous/exclusions/company",
            json={"company_name": "BadCorp"},
            headers=headers,
        ).json()["excluded_companies"]

    app.dependency_overrides.clear()
