"""Comprehensive tests for M14.1 Centralized Application Profile & Answer Intelligence."""

from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings, get_settings
from app.core.security import hash_password
from app.database.session import get_db
from app.main import create_app
from app.models.autonomous_application import ApplicationAttempt
from app.models.job import Job
from app.models.profile import UserProfile
from app.models.user import User
from app.services.agent_settings_service import get_or_create_agent_settings
from app.services.application_profile.answer_intelligence import (
    classify_question_intent,
    resolve_application_answer,
)
from app.services.application_profile.profile_service import (
    create_referral,
    upsert_answer,
)
from app.services.autonomous_application.adapters.base_adapter import ApplicationFormQuestion
from app.services.autonomous_application.question_engine import build_questions_and_answers

BACKEND_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def m14_1_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_m14_1.sqlite3"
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
        secret_key="test-secret-key-for-m14-1-hs256-32bytes",
        frontend_url="http://localhost:5173",
        log_level="WARNING",
    )

    yield engine, factory, settings, alembic_cfg
    engine.dispose()


def _make_client(factory, settings: Settings) -> TestClient:
    app = create_app(settings)

    def _override_db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = _override_db
    return TestClient(app)


def _seed_user(db, email: str = "owner@example.com") -> User:
    user = User(email=email, password_hash=hash_password("StrongPass!123"), is_active=True)
    db.add(user)
    db.flush()
    db.add(UserProfile(user_id=user.id, full_name="Ada Lovelace", country="India"))
    db.commit()
    db.refresh(user)
    return user


def _login(client: TestClient, email: str = "owner@example.com") -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "StrongPass!123"},
    )
    assert resp.status_code == 200, resp.text
    csrf = resp.cookies.get("jobpilot_csrf_token") or client.cookies.get("jobpilot_csrf_token") or ""
    return {"X-CSRF-Token": csrf}


def test_migration_0012_upgrade_downgrade_upgrade(m14_1_env):
    engine, _, _, alembic_cfg = m14_1_env
    tables = set(inspect(engine).get_table_names())
    assert "application_profile_answers" in tables
    assert "application_referral_records" in tables

    command.downgrade(alembic_cfg, "0011_unified_agent_orchestration")
    tables_down = set(inspect(engine).get_table_names())
    assert "application_profile_answers" not in tables_down
    assert "application_referral_records" not in tables_down

    command.upgrade(alembic_cfg, "head")
    tables_up = set(inspect(engine).get_table_names())
    assert "application_profile_answers" in tables_up
    assert "application_referral_records" in tables_up


def test_confirmed_missing_unknown_pnd_and_na(m14_1_env):
    _, factory, _, _ = m14_1_env
    with factory() as db:
        user = _seed_user(db)

        # Missing field never treated as confirmed negative
        missing = resolve_application_answer(db, user.id, "Have you ever served in the military?")
        assert missing.status == "needs_user_input"
        assert missing.answer_text is None

        # Cannot confirm an empty answer
        with pytest.raises(ValueError, match="Cannot confirm an empty value"):
            upsert_answer(
                db,
                user.id,
                section="employment_information",
                field_name="notice_period",
                value_text="   ",
                confirmation_status="confirmed",
            )

        # Confirmed non-sensitive answer retrieved cleanly
        upsert_answer(
            db,
            user.id,
            section="employment_information",
            field_name="notice_period",
            value_text="Immediate",
            confirmation_status="confirmed",
            allow_autonomous_reuse=False,
        )
        ans = resolve_application_answer(db, user.id, "What is your notice period?")
        assert ans.status == "answered"
        assert ans.answer_text == "Immediate"
        assert ans.confirmation_status == "confirmed"

        # Unknown answer returns needs_user_input
        upsert_answer(
            db,
            user.id,
            section="preferences_availability",
            field_name="salary_expectation",
            value_text=None,
            confirmation_status="unknown",
        )
        unk = resolve_application_answer(db, user.id, "What are your salary expectations?")
        assert unk.status == "needs_user_input"
        assert unk.answer_text is None
        assert unk.confirmation_status == "unknown"

        # Sensitive prefer_not_to_disclose WITHOUT autonomous reuse -> needs_user_confirmation
        upsert_answer(
            db,
            user.id,
            section="voluntary_demographics",
            field_name="gender",
            value_text=None,
            confirmation_status="prefer_not_to_disclose",
            allow_autonomous_reuse=False,
        )
        pnd_locked = resolve_application_answer(db, user.id, "What is your gender identity?")
        assert pnd_locked.status == "needs_user_confirmation"
        assert pnd_locked.answer_text == "Prefer not to disclose"
        assert pnd_locked.confirmation_status == "prefer_not_to_disclose"

        # Sensitive prefer_not_to_disclose WITH autonomous reuse -> answered
        upsert_answer(
            db,
            user.id,
            section="voluntary_demographics",
            field_name="gender",
            value_text=None,
            confirmation_status="prefer_not_to_disclose",
            allow_autonomous_reuse=True,
        )
        pnd_ok = resolve_application_answer(db, user.id, "What is your gender identity?")
        assert pnd_ok.status == "answered"
        assert pnd_ok.answer_text == "Prefer not to disclose"

        # Not applicable non-sensitive -> answered
        upsert_answer(
            db,
            user.id,
            section="employment_information",
            field_name="current_company",
            value_text=None,
            confirmation_status="not_applicable",
        )
        na_ok = resolve_application_answer(db, user.id, "Who is your current employer?")
        assert na_ok.status == "answered"
        assert na_ok.answer_text == "Not applicable"


def test_sensitive_confirmation_and_country_specific_work_auth(m14_1_env):
    _, factory, _, _ = m14_1_env
    with factory() as db:
        user = _seed_user(db)

        # Store citizenship ONLY — must NEVER be used to infer work authorization.
        upsert_answer(
            db,
            user.id,
            section="work_authorization",
            field_name="citizenship_country",
            value_text="India",
            confirmation_status="confirmed",
            allow_autonomous_reuse=True,
        )
        no_infer = resolve_application_answer(
            db, user.id, "Are you legally authorized to work in India?"
        )
        assert no_infer.status == "needs_user_input"
        assert no_infer.answer_text is None

        # Question without country scope -> needs_user_input
        no_country = resolve_application_answer(
            db, user.id, "Are you authorized to work in this country?"
        )
        assert no_country.status == "needs_user_input"
        assert no_country.answer_text is None

        # Save IN authorization confirmed WITHOUT autonomous reuse -> needs_user_confirmation
        upsert_answer(
            db,
            user.id,
            section="work_authorization",
            field_name="work_authorized",
            country_scope="IN",
            value_text="Yes",
            confirmation_status="confirmed",
            allow_autonomous_reuse=False,
        )
        in_confirm = resolve_application_answer(
            db, user.id, "Are you legally authorized to work in India?"
        )
        assert in_confirm.status == "needs_user_confirmation"
        assert in_confirm.answer_text == "Yes"
        assert in_confirm.country_scope == "IN"

        # Save IN authorization WITH autonomous reuse -> answered for IN ONLY
        upsert_answer(
            db,
            user.id,
            section="work_authorization",
            field_name="work_authorized",
            country_scope="IN",
            value_text="Yes",
            confirmation_status="confirmed",
            allow_autonomous_reuse=True,
        )
        in_ok = resolve_application_answer(
            db, user.id, "Are you authorized to work in this country?", country_code="India"
        )
        assert in_ok.status == "answered"
        assert in_ok.answer_text == "Yes"
        assert in_ok.country_scope == "IN"

        # US must STILL be needs_user_input (never bleed across countries!)
        us_missing = resolve_application_answer(
            db, user.id, "Are you authorized to work in this country?", country_code="US"
        )
        assert us_missing.status == "needs_user_input"
        assert us_missing.country_scope == "US"

        # Explicit country in question overrides job country code
        us_in_q = resolve_application_answer(
            db,
            user.id,
            "Are you legally authorized to work in the United States?",
            country_code="IN",
        )
        assert us_in_q.status == "needs_user_input"
        assert us_in_q.country_scope == "US"

        # Military service confirmation gate
        upsert_answer(
            db,
            user.id,
            section="military_background",
            field_name="military_service",
            value_text="No",
            confirmation_status="unconfirmed",
        )
        mil_unc = resolve_application_answer(db, user.id, "Have you ever served in the military?")
        assert mil_unc.status == "needs_user_confirmation"

        upsert_answer(
            db,
            user.id,
            section="military_background",
            field_name="military_service",
            value_text="No",
            confirmation_status="confirmed",
            allow_autonomous_reuse=True,
        )
        mil_ok = resolve_application_answer(db, user.id, "Have you ever served in the armed forces?")
        assert mil_ok.status == "answered"
        assert mil_ok.answer_text == "No"


def test_referral_validation_and_ambiguous_questions(m14_1_env):
    _, factory, _, _ = m14_1_env
    with factory() as db:
        user = _seed_user(db)

        # No referral record -> never invents employee name or assumes Yes/No
        miss = resolve_application_answer(
            db, user.id, "Were you referred by an employee?", company_name="Acme Corp"
        )
        assert miss.status == "needs_user_input"
        assert miss.answer_text is None

        # Unconfirmed referral -> needs_user_confirmation
        create_referral(
            db,
            user.id,
            company_name="Beta Labs",
            referrer_name="Grace Hopper",
            confirmation_status="unconfirmed",
        )
        unc = resolve_application_answer(
            db, user.id, "Were you referred by an employee?", company_name="Beta Labs"
        )
        assert unc.status == "needs_user_confirmation"
        assert unc.answer_text is None

        # Confirmed referral -> answered for matching company ONLY
        create_referral(
            db,
            user.id,
            company_name="Acme Corp",
            referrer_name="Alan Turing",
            referrer_email="alan@acme.example",
            confirmation_status="confirmed",
        )
        yes_no = resolve_application_answer(
            db, user.id, "Were you referred by an employee?", company_name="acme corp"
        )
        assert yes_no.status == "answered"
        assert "Alan Turing" in (yes_no.answer_text or "")

        ref_name = resolve_application_answer(
            db, user.id, "What is the referring employee's name?", company_name="Acme Corp"
        )
        assert ref_name.status == "answered"
        assert ref_name.answer_text == "Alan Turing"

        ref_email = resolve_application_answer(
            db, user.id, "What is the referrer email?", company_name="Acme Corp"
        )
        assert ref_email.status == "answered"
        assert ref_email.answer_text == "alan@acme.example"

        # Different company must NOT reuse Acme's referral!
        other = resolve_application_answer(
            db, user.id, "Were you referred by an employee?", company_name="Other Inc"
        )
        assert other.status == "needs_user_input"
        assert other.answer_text is None

        # Ambiguous question
        amb_intent = classify_question_intent("Tell us about a time you navigated ambiguity.")
        assert amb_intent.confidence == "none"
        amb = resolve_application_answer(
            db, user.id, "Tell us about a time you navigated ambiguity."
        )
        assert amb.status == "needs_user_input"
        assert amb.answer_text is None


def test_api_auth_ownership_and_confirm_revoke(m14_1_env):
    _, factory, settings, _ = m14_1_env
    with factory() as db:
        user1 = _seed_user(db, "owner@example.com")
        user2 = _seed_user(db, "other@example.com")
        other_ans = upsert_answer(
            db,
            user2.id,
            section="employment_information",
            field_name="notice_period",
            value_text="60 days",
            confirmation_status="unconfirmed",
        )
        other_ref = create_referral(
            db,
            user2.id,
            company_name="Secret Co",
            referrer_name="Other Person",
            confirmation_status="confirmed",
        )
        assert user1.id != user2.id

    with _make_client(factory, settings) as client:
        # Unauthenticated rejected
        assert client.get("/api/v1/application-profile").status_code == 401
        assert client.get("/api/v1/application-profile/completeness").status_code == 401
        assert client.get("/api/v1/application-profile/unanswered").status_code == 401
        assert (
            client.post(
                "/api/v1/application-profile/resolve",
                json={"question_text": "Notice period?"},
            ).status_code
            == 401
        )

        headers = _login(client, "owner@example.com")

        # Owner cannot confirm/revoke/delete another user's records
        assert (
            client.post(
                f"/api/v1/application-profile/answers/{other_ans.id}/confirm",
                json={"allow_autonomous_reuse": True},
                headers=headers,
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"/api/v1/application-profile/answers/{other_ans.id}/revoke",
                headers=headers,
            ).status_code
            == 404
        )
        assert (
            client.delete(
                f"/api/v1/application-profile/referrals/{other_ref.id}",
                headers=headers,
            ).status_code
            == 404
        )

        # Save sensitive answer, confirm with reuse, verify resolve, then revoke
        save_resp = client.put(
            "/api/v1/application-profile/answers",
            json={
                "section": "work_authorization",
                "field_name": "requires_sponsorship",
                "country_scope": "IN",
                "value_text": "No",
                "confirmation_status": "unconfirmed",
                "allow_autonomous_reuse": False,
            },
            headers=headers,
        )
        assert save_resp.status_code == 200, save_resp.text
        ans_id = save_resp.json()["id"]

        res_before = client.post(
            "/api/v1/application-profile/resolve",
            json={
                "question_text": "Will you require visa sponsorship?",
                "country_code": "India",
            },
            headers=headers,
        )
        assert res_before.status_code == 200
        assert res_before.json()["status"] == "needs_user_confirmation"

        conf_resp = client.post(
            f"/api/v1/application-profile/answers/{ans_id}/confirm",
            json={"allow_autonomous_reuse": True},
            headers=headers,
        )
        assert conf_resp.status_code == 200
        assert conf_resp.json()["allow_autonomous_reuse"] is True

        res_after = client.post(
            "/api/v1/application-profile/resolve",
            json={
                "question_text": "Will you require visa sponsorship?",
                "country_code": "India",
            },
            headers=headers,
        )
        assert res_after.json()["status"] == "answered"
        assert res_after.json()["answer_text"] == "No"

        rev_resp = client.post(
            f"/api/v1/application-profile/answers/{ans_id}/revoke",
            headers=headers,
        )
        assert rev_resp.status_code == 200
        assert rev_resp.json()["confirmation_status"] == "unconfirmed"
        assert rev_resp.json()["allow_autonomous_reuse"] is False

        # Completeness & profile retrieval
        profile_resp = client.get("/api/v1/application-profile")
        assert profile_resp.status_code == 200
        assert len(profile_resp.json()["sections"]) == 8


def test_m9_question_engine_integration_and_manual_handoff(m14_1_env):
    _, factory, _, _ = m14_1_env
    with factory() as db:
        user = _seed_user(db)
        agent_cfg = get_or_create_agent_settings(db, user.id)

        # Save IN work auth (confirmed + autonomous reuse) and sponsorship (confirmed WITHOUT reuse).
        upsert_answer(
            db,
            user.id,
            section="work_authorization",
            field_name="work_authorized",
            country_scope="IN",
            value_text="Yes",
            confirmation_status="confirmed",
            allow_autonomous_reuse=True,
        )
        upsert_answer(
            db,
            user.id,
            section="work_authorization",
            field_name="requires_sponsorship",
            country_scope="IN",
            value_text="No",
            confirmation_status="confirmed",
            allow_autonomous_reuse=False,
        )
        create_referral(
            db,
            user.id,
            company_name="Acme India",
            referrer_name="Priya Nair",
            confirmation_status="confirmed",
        )

        # Job in India at Acme India
        job_in = Job(
            user_id=user.id,
            source="greenhouse",
            source_job_id="gh-in-1",
            title="Backend Intern",
            company_name="Acme India",
            country="India",
            location="Bengaluru, India",
            dedup_key=f"dedup-{uuid4().hex[:12]}",
            is_active=True,
        )
        db.add(job_in)
        db.flush()

        attempt_in = ApplicationAttempt(
            user_id=user.id,
            job_id=job_in.id,
            provider="greenhouse",
            state="question_extraction",
            idempotency_key=f"idem-{uuid4().hex}",
        )
        db.add(attempt_in)
        db.flush()

        pending_in = build_questions_and_answers(
            db,
            user,
            attempt_in,
            agent_cfg,
            adapter_questions=[
                ApplicationFormQuestion(
                    "employee_referral",
                    "Were you referred by an employee?",
                    "other",
                    is_required=False,
                ),
                ApplicationFormQuestion(
                    "military_service",
                    "Have you ever served in the military?",
                    "legal_declaration",
                    is_required=True,
                    is_sensitive=True,
                ),
            ],
        )
        by_key = {q.question_key: q.answer for q in attempt_in.questions}

        # IN work auth reused cleanly
        assert by_key["work_authorization"].answer_source == "application_profile"
        assert by_key["work_authorization"].answer_text == "Yes"
        assert by_key["work_authorization"].user_confirmed is True
        assert by_key["work_authorization"].needs_user_review is False

        # IN sponsorship missing reuse auth -> stays gated for review!
        assert by_key["sponsorship"].answer_text == "No"
        assert by_key["sponsorship"].user_confirmed is False
        assert by_key["sponsorship"].needs_user_review is True

        # Confirmed genuine referral matched company
        assert by_key["employee_referral"].answer_source == "referral_record"
        assert "Priya Nair" in (by_key["employee_referral"].answer_text or "")
        assert by_key["employee_referral"].needs_user_review is False

        # Missing military declaration -> manual review required
        assert by_key["military_service"].answer_text is None
        assert by_key["military_service"].needs_user_review is True
        assert pending_in >= 2

        # Job in US must NOT inherit India work authorization!
        job_us = Job(
            user_id=user.id,
            source="greenhouse",
            source_job_id="gh-us-1",
            title="Backend Intern",
            company_name="Other Corp",
            country="United States",
            location="San Francisco, US",
            dedup_key=f"dedup-{uuid4().hex[:12]}",
            is_active=True,
        )
        db.add(job_us)
        db.flush()
        attempt_us = ApplicationAttempt(
            user_id=user.id,
            job_id=job_us.id,
            provider="greenhouse",
            state="question_extraction",
            idempotency_key=f"idem-{uuid4().hex}",
        )
        db.add(attempt_us)
        db.flush()

        build_questions_and_answers(db, user, attempt_us, agent_cfg)
        us_by_key = {q.question_key: q.answer for q in attempt_us.questions}
        assert us_by_key["work_authorization"].answer_text is None
        assert us_by_key["work_authorization"].needs_user_review is True
        assert us_by_key["work_authorization"].user_confirmed is False
