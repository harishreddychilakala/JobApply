"""Comprehensive automated tests for Milestone 6 AI Resume Tailoring Engine."""

from io import BytesIO
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
from docx import Document
from fastapi.testclient import TestClient
import pymupdf as fitz
import pytest
from sqlalchemy import create_engine, event, inspect
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.api.routes.tailored_resumes import get_tailoring_provider
from app.core.config import Settings, get_settings
from app.database.session import get_db
from app.main import create_app
from app.models.job import Job
from app.models.resume import Resume, ResumeExtraction
from app.schemas.resume import (
    CategorizedSkills,
    CertificationEntry,
    EducationEntry,
    ExperienceEntry,
    ExtractedResumeProfile,
    LanguageEntry,
    PersonalInformation,
    ProjectEntry,
)
from app.schemas.tailored_resume import (
    ExcludedKeyword,
    TailoredCertificationItem,
    TailoredEducationItem,
    TailoredExperienceItem,
    TailoredHeader,
    TailoredLanguageItem,
    TailoredProjectItem,
    TailoredResumeContent,
    TailoredSkillSection,
    TailoringAnalysis,
    TailoringGenerationPayload,
)
from app.services.job_matching.scoring_service import VerifiedCandidateContext
from app.services.resume_tailoring.export_service import export_resume_docx, export_resume_pdf
from app.services.resume_tailoring.integrity_validator import enforce_factual_integrity
from app.services.resume_tailoring.tailoring_provider import TailoringAiError, TailoringResult

BACKEND_ROOT = Path(__file__).resolve().parent.parent


def _sample_tailored_payload(include_hallucinations: bool = False) -> TailoringGenerationPayload:
    skills = ["Python", "FastAPI", "PostgreSQL"]
    exp_bullets = ["Built REST APIs using FastAPI and PostgreSQL."]
    exp_company = "Acme Corp"
    if include_hallucinations:
        skills.append("Kubernetes")  # NOT in verified resume!
        exp_bullets.append("Improved throughput by 99% and saved $2M.")  # invented metrics!
        exp_company = "Invented Corp"

    return TailoringGenerationPayload(
        tailored_content=TailoredResumeContent(
            header=TailoredHeader(
                full_name="Alex Morgan",
                email="alex@example.com",
                phone_number="+91 9876543210",
                location="Hyderabad, India",
                linkedin_url="https://linkedin.com/in/alexmorgan",
                github_url="https://github.com/alexmorgan",
            ),
            professional_summary="Backend developer experienced in Python, FastAPI, and PostgreSQL.",
            skills=[TailoredSkillSection(category="Backend & Databases", skills=skills)],
            experience=[
                TailoredExperienceItem(
                    company=exp_company,
                    role="Backend Intern",
                    employment_type="Internship",
                    duration="May 2025 - Aug 2025",
                    bullets=exp_bullets,
                )
            ],
            projects=[
                TailoredProjectItem(
                    project_name="JobPilot AI",
                    description="Personal job discovery platform built with FastAPI and React.",
                    technologies_used=["FastAPI", "React", "PostgreSQL"],
                    bullets=["Implemented modular REST API endpoints."],
                )
            ],
            education=[
                TailoredEducationItem(
                    institution="Tech University",
                    degree="B.Tech",
                    specialization="Computer Science",
                    start_year=2022,
                    graduation_year=2026,
                    cgpa_or_percentage="8.9 CGPA",
                )
            ],
            certifications=[
                TailoredCertificationItem(
                    certification_name="AWS Cloud Practitioner",
                    issuing_organization="AWS",
                    issue_date="2025",
                    credential_url="https://aws.amazon.com/verification/demo",
                )
            ],
            languages=[TailoredLanguageItem(language="English", proficiency="Fluent")],
            achievements=[],
        ),
        tailoring_analysis=TailoringAnalysis(
            job_title="Backend Engineer",
            company="Target Corp",
            resume_relevance_summary="Strong backend Python and FastAPI foundation.",
            keywords_included=skills,
            keywords_not_included=[
                ExcludedKeyword(keyword="Go", reason="Not present in confirmed resume.")
            ],
            sections_modified=["Professional Summary", "Skills"],
            sections_unchanged=["Education", "Certifications"],
            factual_integrity_warnings=[],
            suggested_improvements=["Highlight database indexing work if completed."],
        ),
    )


class FakeTailoringProvider:
    def __init__(self, payload: TailoringGenerationPayload | None = None, error=None) -> None:
        self._payload = payload or _sample_tailored_payload()
        self._error = error
        self.model_name = "gemini-mock-tailor"
        self.calls = 0

    async def generate_tailored_resume_async(self, _candidate, _job, _req=None) -> TailoringResult:
        self.calls += 1
        if self._error is not None:
            raise self._error
        return TailoringResult(payload=self._payload, model=self.model_name)


def test_factual_integrity_strips_hallucinated_skills_and_flags_metrics() -> None:
    confirmed = ExtractedResumeProfile(
        personal_information=PersonalInformation(full_name="Alex Morgan"),
        technical_skills=CategorizedSkills(
            programming_languages=["Python"],
            frameworks=["FastAPI"],
            databases=["PostgreSQL"],
        ),
        experience=[
            ExperienceEntry(
                company="Acme Corp",
                role="Backend Intern",
                duration="May 2025 - Aug 2025",
                responsibilities=["Built REST APIs using FastAPI."],
            )
        ],
        projects=[ProjectEntry(project_name="JobPilot AI")],
        education=[EducationEntry(institution="Tech University", degree="B.Tech")],
        certifications=[CertificationEntry(certification_name="AWS Cloud Practitioner")],
    )
    candidate = VerifiedCandidateContext(
        resume_id=1,
        resume_extraction_id=1,
        resume_filename="master.pdf",
        confirmed_resume=confirmed,
        profile=None,
        preferences=None,
        verified_skills=["Python", "FastAPI", "PostgreSQL"],
        estimated_experience_years=0.3,
        experience_roles=["Backend Intern"],
        project_texts=["JobPilot AI"],
        education_texts=["Tech University B.Tech"],
        input_fingerprint_seed="seed",
    )
    bad_payload = _sample_tailored_payload(include_hallucinations=True)
    clean_content, clean_analysis = enforce_factual_integrity(
        candidate, bad_payload.tailored_content, bad_payload.tailoring_analysis
    )

    kept_skills = [s for sec in clean_content.skills for s in sec.skills]
    assert "Kubernetes" not in kept_skills
    assert "Python" in kept_skills
    warnings_text = " ".join(clean_analysis.factual_integrity_warnings)
    assert "Kubernetes" in warnings_text
    assert "Invented Corp" in warnings_text
    assert "99%" in warnings_text
    assert "$2M" in warnings_text


def test_pdf_and_docx_exports_are_ats_parseable() -> None:
    content = _sample_tailored_payload().tailored_content

    pdf_bytes = export_resume_pdf(content)
    assert pdf_bytes.startswith(b"%PDF-")
    pdf_doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    pdf_text = "\n".join(page.get_text("text") for page in pdf_doc)
    pdf_doc.close()
    assert "Alex Morgan" in pdf_text
    assert "SUMMARY" in pdf_text
    assert "FastAPI" in pdf_text
    assert "Tech University" in pdf_text

    docx_bytes = export_resume_docx(content)
    assert docx_bytes.startswith(b"PK\x03\x04")
    doc = Document(BytesIO(docx_bytes))
    docx_text = "\n".join(p.text for p in doc.paragraphs)
    assert "Alex Morgan" in docx_text
    assert "EXPERIENCE" in docx_text
    assert "JobPilot AI" in docx_text


@pytest.fixture
def m6_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_m6.sqlite3"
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

    provider = FakeTailoringProvider()
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_tailoring_provider] = lambda: provider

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
                "provider": provider,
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


def test_m6_migration_auth_and_tailoring_workflow(m6_env) -> None:
    client: TestClient = m6_env["client"]
    app = m6_env["app"]
    engine = m6_env["engine"]
    alembic_cfg = m6_env["alembic_cfg"]
    session_factory = m6_env["session_factory"]

    assert "tailored_resumes" in set(inspect(engine).get_table_names())
    assert client.get("/api/v1/tailored-resumes").status_code == 401
    assert client.post("/api/v1/tailored-resumes/generate", json={"job_id": str(uuid4())}).status_code == 401

    user_id, headers = _init_owner(client)

    with session_factory() as db:
        job = Job(
            user_id=user_id,
            source="greenhouse",
            source_job_id="gh-t1",
            title="Backend Engineer",
            company_name="Target Corp",
            description="Build Python FastAPI PostgreSQL microservices.",
            dedup_key="e" * 64,
            is_active=True,
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        job_id = str(job.id)

    # Missing master resume -> 409.
    assert client.post("/api/v1/tailored-resumes/generate", json={"job_id": job_id}, headers=headers).status_code == 409

    # Insert unconfirmed master resume -> still 409.
    with session_factory() as db:
        resume = Resume(
            user_id=user_id,
            original_filename="master.pdf",
            storage_key="f" * 32 + ".pdf",
            file_type="pdf",
            file_size=1024,
            file_hash="1" * 64,
            parsing_status="parsed",
            ai_analysis_status="completed",
            is_master_resume=True,
        )
        db.add(resume)
        db.flush()
        ext = ResumeExtraction(
            resume_id=resume.id,
            user_id=user_id,
            extracted_profile=ExtractedResumeProfile(
                personal_information=PersonalInformation(full_name="Alex Morgan", email="alex@example.com"),
                technical_skills=CategorizedSkills(
                    programming_languages=["Python"],
                    frameworks=["FastAPI", "React"],
                    databases=["PostgreSQL"],
                ),
                experience=[
                    ExperienceEntry(
                        company="Acme Corp",
                        role="Backend Intern",
                        employment_type="Internship",
                        duration="May 2025 - Aug 2025",
                        responsibilities=["Built REST APIs using FastAPI and PostgreSQL."],
                    )
                ],
                projects=[ProjectEntry(project_name="JobPilot AI", technologies_used=["FastAPI", "React"])],
                education=[EducationEntry(institution="Tech University", degree="B.Tech", specialization="Computer Science")],
                certifications=[CertificationEntry(certification_name="AWS Cloud Practitioner")],
            ).model_dump(),
            extraction_model="gemini-test",
            extraction_status="completed",
        )
        db.add(ext)
        db.commit()
        ext_id = ext.id
        resume_id = resume.id

    assert client.post("/api/v1/tailored-resumes/generate", json={"job_id": job_id}, headers=headers).status_code == 409

    # Confirm master resume extraction.
    with session_factory() as db:
        e = db.get(ResumeExtraction, ext_id)
        e.extraction_status = "confirmed"
        db.commit()

    # Generate v1.
    gen1 = client.post("/api/v1/tailored-resumes/generate", json={"job_id": job_id}, headers=headers)
    assert gen1.status_code == 201, gen1.text
    v1 = gen1.json()
    assert v1["version_number"] == 1
    assert v1["master_resume_id"] == resume_id
    v1_id = v1["id"]

    # Manual edit saved as new version v2 (preserves v1!).
    edited_content = v1["tailored_content"]
    edited_content["professional_summary"] = "Manually refined summary focused on Python & FastAPI."
    save_v2 = client.put(
        f"/api/v1/tailored-resumes/{v1_id}",
        json={"tailored_content": edited_content, "save_as_new_version": True},
        headers=headers,
    )
    assert save_v2.status_code == 200
    assert save_v2.json()["version_number"] == 2
    assert client.get(f"/api/v1/tailored-resumes/{v1_id}").json()["tailored_content"]["professional_summary"] != edited_content["professional_summary"]

    # Regenerate creates v3 preserving v1 & v2.
    regen = client.post(f"/api/v1/tailored-resumes/{v1_id}/regenerate", headers=headers)
    assert regen.status_code == 201
    assert regen.json()["version_number"] == 3
    assert len(client.get("/api/v1/tailored-resumes").json()) == 3

    # Compare endpoint works.
    cmp_resp = client.get(f"/api/v1/tailored-resumes/{v1_id}/compare")
    assert cmp_resp.status_code == 200
    assert len(cmp_resp.json()["sections"]) == 4

    # Export PDF and DOCX endpoints return valid documents.
    pdf_r = client.get(f"/api/v1/tailored-resumes/{v1_id}/export?format=pdf")
    assert pdf_r.status_code == 200
    assert pdf_r.headers["content-type"] == "application/pdf"
    assert pdf_r.content.startswith(b"%PDF-")

    docx_r = client.get(f"/api/v1/tailored-resumes/{v1_id}/export?format=docx")
    assert docx_r.status_code == 200
    assert docx_r.content.startswith(b"PK\x03\x04")

    # AI error handled cleanly with 502.
    app.dependency_overrides[get_tailoring_provider] = lambda: FakeTailoringProvider(
        error=TailoringAiError("Gemini timeout")
    )
    fail_regen = client.post(f"/api/v1/tailored-resumes/{v1_id}/regenerate", headers=headers)
    assert fail_regen.status_code == 502

    # Downgrade/upgrade check.
    command.downgrade(alembic_cfg, "0004_job_matching")
    assert "tailored_resumes" not in set(inspect(engine).get_table_names())
    command.upgrade(alembic_cfg, "head")
    assert "tailored_resumes" in set(inspect(engine).get_table_names())
