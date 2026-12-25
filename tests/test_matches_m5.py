"""Comprehensive automated tests for Milestone 5 AI Job Matching & Ranking Engine."""

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event, inspect
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.api.routes.matches import get_requirement_extractor
from app.core.config import Settings, get_settings
from app.database.session import get_db
from app.main import create_app
from app.models.job import Job
from app.models.job_match import JobMatch
from app.models.resume import Resume, ResumeExtraction
from app.schemas.resume import (
    CategorizedSkills,
    EducationEntry,
    ExperienceEntry,
    ExtractedResumeProfile,
    PersonalInformation,
    ProjectEntry,
)
from app.services.job_matching.eligibility_service import assess_eligibility
from app.services.job_matching.ranking_service import sort_matches
from app.services.job_matching.requirement_extraction import (
    ExtractedJobRequirements,
    RequirementExtractionError,
    RequirementExtractionResult,
)
from app.services.job_matching.scoring_service import VerifiedCandidateContext, compute_match_score
from app.services.job_matching.skill_gap_service import analyze_skill_gaps

BACKEND_ROOT = Path(__file__).resolve().parent.parent


class FakeRequirementExtractor:
    def __init__(self, responses: dict[str, RequirementExtractionResult] | None = None, error=None) -> None:
        self._responses = responses or {}
        self._error = error
        self.calls: list[str] = []

    async def extract_requirements_async(self, job: Job) -> RequirementExtractionResult:
        self.calls.append(str(job.id))
        if self._error is not None:
            raise self._error
        if job.title in self._responses:
            return self._responses[job.title]
        if not job.description or len(job.description.strip()) < 60:
            return RequirementExtractionResult(
                requirements=ExtractedJobRequirements(
                    job_title=job.title,
                    has_sufficient_description=False,
                ),
                model=None,
                status="insufficient_info",
            )
        return RequirementExtractionResult(
            requirements=ExtractedJobRequirements(
                job_title=job.title,
                required_skills=["Python", "FastAPI", "PostgreSQL"],
                preferred_skills=["Docker", "Kubernetes"],
                required_experience_years=1.0,
                education_requirements=["B.Tech or Bachelor's in Computer Science"],
                responsibilities=["Build REST APIs and backend services"],
                has_sufficient_description=True,
            ),
            model="gemini-mock-model",
            status="completed",
        )


def test_skill_gap_synonyms_and_transferable_skills() -> None:
    report = analyze_skill_gaps(
        candidate_skills=["py", "React.js", "MySQL"],
        required_skills=["Python", "PostgreSQL", "FastAPI"],
        preferred_skills=["Docker"],
    )
    assert "Python" in report.matched_skills
    assert "PostgreSQL" in report.missing_required_skills
    assert "FastAPI" in report.missing_required_skills
    assert "Docker" in report.missing_preferred_skills
    assert any(t["target_skill"] == "PostgreSQL" and t["related_candidate_skill"] == "MySQL" for t in report.transferable_skills)
    assert report.learning_priorities[0].startswith("High priority")


def test_eligibility_rules_separate_mandatory_from_preferred() -> None:
    dummy_settings = Settings(_env_file=None, environment="test")
    candidate = VerifiedCandidateContext(
        resume_id=1,
        resume_extraction_id=1,
        resume_filename="r.pdf",
        confirmed_resume=ExtractedResumeProfile(
            personal_information=PersonalInformation(full_name="Test"),
            education=[EducationEntry(degree="B.Tech", specialization="Computer Science")],
            experience=[ExperienceEntry(company="Acme", role="Intern", duration="6 months")],
            projects=[ProjectEntry(project_name="API", technologies_used=["Python", "FastAPI"])],
        ),
        profile=None,
        preferences=None,
        verified_skills=["Python", "FastAPI", "PostgreSQL"],
        estimated_experience_years=0.5,
        experience_roles=["Intern"],
        project_texts=["API Python FastAPI"],
        education_texts=["B.Tech Computer Science"],
        input_fingerprint_seed="seed",
    )
    job = Job(
        id=uuid4(),
        user_id=1,
        source="greenhouse",
        title="Backend Engineer",
        company_name="Acme",
        description="Build APIs " * 20,
        dedup_key="a" * 64,
        workplace_type="remote",
    )

    # Missing ONLY preferred skill -> still meets requirements!
    req_opt = ExtractedJobRequirements(
        required_skills=["Python", "FastAPI", "PostgreSQL"],
        preferred_skills=["Kubernetes"],
        required_experience_years=0,
        education_requirements=["Bachelor's in Computer Science"],
        has_sufficient_description=True,
    )
    gap_opt = analyze_skill_gaps(candidate.verified_skills, req_opt.required_skills, req_opt.preferred_skills)
    elig_opt = assess_eligibility(candidate, req_opt, gap_opt)
    assert elig_opt.status == "meets_requirements"
    score_opt = compute_match_score(candidate, job, req_opt, gap_opt, dummy_settings)
    assert score_opt.overall_score >= 60

    # High required years (5 yrs vs 0.5 yrs) -> does_not_meet_mandatory!
    req_sr = ExtractedJobRequirements(
        required_skills=["Python", "FastAPI", "PostgreSQL"],
        required_experience_years=5,
        has_sufficient_description=True,
    )
    gap_sr = analyze_skill_gaps(candidate.verified_skills, req_sr.required_skills, [])
    assert assess_eligibility(candidate, req_sr, gap_sr).status == "does_not_meet_mandatory"

    # Insufficient description -> insufficient_information!
    req_short = ExtractedJobRequirements(has_sufficient_description=False)
    assert assess_eligibility(candidate, req_short, analyze_skill_gaps([], [], [])).status == "insufficient_information"


def test_ranking_keeps_eligible_above_failed_mandatory() -> None:
    now = datetime.now(timezone.utc)
    failed_high = JobMatch(
        id=uuid4(),
        user_id=1,
        job_id=uuid4(),
        resume_id=1,
        algorithm_version="1.0.0",
        input_hash="h1",
        overall_score=92.0,
        score_breakdown={},
        eligibility_status="does_not_meet_mandatory",
        eligibility_reasons=[],
        matched_skills=[],
        missing_skills={},
        explanation="",
        evaluated_at=now,
    )
    eligible_mid = JobMatch(
        id=uuid4(),
        user_id=1,
        job_id=uuid4(),
        resume_id=1,
        algorithm_version="1.0.0",
        input_hash="h2",
        overall_score=74.0,
        score_breakdown={},
        eligibility_status="meets_requirements",
        eligibility_reasons=[],
        matched_skills=[],
        missing_skills={},
        explanation="",
        evaluated_at=now,
    )
    ordered = sort_matches([failed_high, eligible_mid], "ranked")
    assert ordered[0].id == eligible_mid.id


@pytest.fixture
def m5_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_m5.sqlite3"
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
        gemini_api_key="mock-key",
        log_level="WARNING",
    )

    fake_extractor = FakeRequirementExtractor()
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_requirement_extractor] = lambda: fake_extractor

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
                "app": app,
                "engine": engine,
                "alembic_cfg": alembic_cfg,
                "session_factory": testing_session,
                "extractor": fake_extractor,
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


def test_m5_migration_auth_and_missing_resume_guard(m5_env) -> None:
    client: TestClient = m5_env["client"]
    engine = m5_env["engine"]
    alembic_cfg = m5_env["alembic_cfg"]

    tables = set(inspect(engine).get_table_names())
    assert {"job_requirements", "job_matches"}.issubset(tables)

    assert client.get("/api/v1/matches").status_code == 401
    assert client.get("/api/v1/matches/status").status_code == 401
    assert client.post("/api/v1/matches/run").status_code == 401

    _user_id, headers = _init_owner(client)
    st = client.get("/api/v1/matches/status")
    assert st.status_code == 200
    assert st.json()["ready"] is False
    assert "Resume Studio" in st.json()["setup_required_reason"]

    # Running without confirmed master resume must fail cleanly with 409.
    assert client.post("/api/v1/matches/run", json={}, headers=headers).status_code == 409

    # Migration downgrade/upgrade check.
    command.downgrade(alembic_cfg, "0003_job_discovery")
    assert "job_matches" not in set(inspect(engine).get_table_names())
    command.upgrade(alembic_cfg, "head")
    assert "job_matches" in set(inspect(engine).get_table_names())


def test_full_matching_caching_filters_and_reevaluation(m5_env) -> None:
    client: TestClient = m5_env["client"]
    app = m5_env["app"]
    session_factory = m5_env["session_factory"]
    extractor: FakeRequirementExtractor = m5_env["extractor"]

    user_id, headers = _init_owner(client)

    with session_factory() as db:
        resume = Resume(
            user_id=user_id,
            original_filename="master.pdf",
            storage_key="a" * 32 + ".pdf",
            file_type="pdf",
            file_size=1234,
            file_hash="b" * 64,
            parsing_status="parsed",
            ai_analysis_status="completed",
            is_master_resume=True,
        )
        db.add(resume)
        db.flush()

        # First insert unconfirmed extraction -> must NOT be accepted!
        ext = ResumeExtraction(
            resume_id=resume.id,
            user_id=user_id,
            extracted_profile=ExtractedResumeProfile(
                personal_information=PersonalInformation(full_name="Alex"),
                education=[EducationEntry(degree="B.Tech", specialization="Computer Science")],
                technical_skills=CategorizedSkills(
                    programming_languages=["Python"],
                    frameworks=["FastAPI"],
                    databases=["PostgreSQL"],
                ),
                experience=[ExperienceEntry(company="Acme", role="Backend Intern", duration="12 months")],
                projects=[ProjectEntry(project_name="JobPilot", technologies_used=["Python", "FastAPI", "PostgreSQL"])],
            ).model_dump(),
            extraction_model="gemini-test",
            extraction_status="completed",
        )
        db.add(ext)

        job_good = Job(
            user_id=user_id,
            source="greenhouse",
            source_job_id="gh-1",
            title="Backend Engineer",
            company_name="Acme Corp",
            description="We need a Python, FastAPI, PostgreSQL backend engineer to build scalable REST APIs and cloud services.",
            location="Hyderabad",
            employment_type="full_time",
            workplace_type="remote",
            application_url="https://boards.greenhouse.io/acme/jobs/1",
            dedup_key="c" * 64,
            is_active=True,
        )
        job_short = Job(
            user_id=user_id,
            source="smartrecruiters",
            source_job_id="sr-1",
            title="Software Engineer",
            company_name="Tiny Co",
            description="Short desc",
            location="Remote",
            employment_type="internship",
            workplace_type="remote",
            dedup_key="d" * 64,
            is_active=True,
        )
        db.add_all([job_good, job_short])
        db.commit()
        ext_id = ext.id

    # Still unconfirmed -> blocked.
    assert client.get("/api/v1/matches/status").json()["ready"] is False

    # Confirm the master resume extraction.
    with session_factory() as db:
        ext_row = db.get(ResumeExtraction, ext_id)
        ext_row.extraction_status = "confirmed"
        db.commit()

    assert client.get("/api/v1/matches/status").json()["ready"] is True

    # Run #1: extracts requirements & evaluates both jobs.
    run1 = client.post("/api/v1/matches/run", json={}, headers=headers)
    assert run1.status_code == 200, run1.text
    r1 = run1.json()
    assert r1["evaluated"] == 2
    assert r1["cached_hits"] == 0
    assert len(extractor.calls) == 2

    # Run #2: unchanged inputs -> full cache hit, ZERO new Gemini calls!
    run2 = client.post("/api/v1/matches/run", json={}, headers=headers)
    assert run2.status_code == 200
    r2 = run2.json()
    assert r2["cached_hits"] == 2
    assert r2["evaluated"] == 0
    assert len(extractor.calls) == 2

    # Filters & top matches endpoint.
    listed = client.get("/api/v1/matches?source=greenhouse&min_score=50")
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    match_item = listed.json()["items"][0]
    match_id = match_item["id"]
    assert match_item["overall_score"] >= 50
    assert "technical_skills" in match_item["score_breakdown"]

    top = client.get("/api/v1/matches/top?limit=5")
    assert top.status_code == 200
    assert len(top.json()) >= 1

    # Re-evaluate forces fresh Gemini extraction.
    reeval = client.post(f"/api/v1/matches/{match_id}/reevaluate", headers=headers)
    assert reeval.status_code == 200
    assert len(extractor.calls) == 3

    # Failing Gemini extraction handled safely without crashing batch.
    app.dependency_overrides[get_requirement_extractor] = lambda: FakeRequirementExtractor(
        error=RequirementExtractionError("Rate limited.")
    )
    fail_reeval = client.post(f"/api/v1/matches/{match_id}/reevaluate", headers=headers)
    assert fail_reeval.status_code == 502
