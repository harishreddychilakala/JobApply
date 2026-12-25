"""Comprehensive tests for Milestone 3: Resume Intelligence Engine."""

from io import BytesIO
from pathlib import Path

from alembic import command
from alembic.config import Config
from docx import Document
from fastapi.testclient import TestClient
import pymupdf as fitz  # PyMuPDF
import pytest
from sqlalchemy import create_engine, event, inspect
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.api.routes.resumes import get_ai_provider, get_storage_backend
from app.core.config import Settings, get_settings
from app.database.session import get_db
from app.main import create_app
from app.schemas.resume import (
    AdditionalInformation,
    CategorizedSkills,
    CertificationEntry,
    EducationEntry,
    ExperienceEntry,
    ExtractedResumeProfile,
    LanguageEntry,
    PersonalInformation,
    ProjectEntry,
)
from app.services.resume.document_parser import OcrRequiredError, parse_resume_document
from app.services.resume.gemini_provider import (
    AiExtractionError,
    AiNotConfiguredError,
    GeminiExtractionResult,
)
from app.services.resume.storage_service import LocalPrivateStorageBackend, StorageError

BACKEND_ROOT = Path(__file__).resolve().parent.parent


def _make_sample_pdf_bytes(text: str = "") -> bytes:
    body = text or (
        "Alex Morgan\n"
        "Software Engineer | alex@example.com | +91 9876543210\n"
        "Education: B.Tech Computer Science, Tech University, 2026\n"
        "Skills: Python, FastAPI, React, TypeScript, PostgreSQL, Docker\n"
        "Experience: Backend Intern at Acme Corp (May 2025 - Aug 2025)\n"
        "Built REST APIs serving 10k requests per day."
    )
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((50, 72), body, fontsize=11)
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


def _make_image_only_pdf_bytes() -> bytes:
    """Create a PDF containing an image with no selectable text to verify OCR detection."""
    doc = fitz.open()
    page = doc.new_page()
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 100, 100), False)
    pix.clear_with(200)
    page.insert_image(fitz.Rect(50, 50, 300, 300), pixmap=pix)
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


def _make_sample_docx_bytes(text: str = "") -> bytes:
    document = Document()
    document.add_heading("Alex Morgan", level=1)
    document.add_paragraph(
        text
        or "Full-Stack Developer | alex@example.com | linkedin.com/in/alexmorgan\n"
        "Education: B.Tech in Computer Science, Tech University (2022 - 2026)\n"
        "Skills: Python, FastAPI, TypeScript, React, PostgreSQL\n"
        "Projects: JobPilot AI - Personal job discovery assistant built with FastAPI and React."
    )
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Certification"
    table.cell(0, 1).text = "AWS Cloud Practitioner"
    buf = BytesIO()
    document.save(buf)
    return buf.getvalue()


def _sample_extracted_profile() -> ExtractedResumeProfile:
    return ExtractedResumeProfile(
        personal_information=PersonalInformation(
            full_name="Alex Morgan",
            email="alex@example.com",
            phone_number="+91 9876543210",
            location="Hyderabad, India",
            linkedin_url="https://linkedin.com/in/alexmorgan",
            github_url="https://github.com/alexmorgan",
            portfolio_url=None,
        ),
        education=[
            EducationEntry(
                institution="Tech University",
                degree="B.Tech",
                specialization="Computer Science",
                start_year=2022,
                graduation_year=2026,
                cgpa_or_percentage="8.9 CGPA",
            )
        ],
        technical_skills=CategorizedSkills(
            programming_languages=["Python", "TypeScript"],
            frameworks=["FastAPI", "React"],
            databases=["PostgreSQL"],
            devops_tools=["Docker"],
        ),
        experience=[
            ExperienceEntry(
                company="Acme Corp",
                role="Backend Intern",
                employment_type="Internship",
                duration="May 2025 - Aug 2025",
                responsibilities=["Built REST APIs using FastAPI"],
                achievements=["Handled 10k requests/day"],
            )
        ],
        projects=[
            ProjectEntry(
                project_name="JobPilot AI",
                description="Personal AI job assistant",
                technologies_used=["FastAPI", "React"],
                contributions=["Designed REST API"],
                achievements=[],
            )
        ],
        certifications=[
            CertificationEntry(
                certification_name="AWS Cloud Practitioner",
                issuing_organization="AWS",
                issue_date="2025",
            )
        ],
        additional_information=AdditionalInformation(
            languages=[LanguageEntry(language="English", proficiency="Fluent")],
        ),
        uncertainty_notes=["Start date inferred from academic term."],
    )


class FakeGeminiProvider:
    def __init__(self, result=None, error=None) -> None:
        self._result = result
        self._error = error
        self.model_name = "gemini-test-model"

    def extract_resume_profile(self, _resume_text: str) -> GeminiExtractionResult:
        if self._error is not None:
            raise self._error
        return self._result or GeminiExtractionResult(
            profile=_sample_extracted_profile(),
            model=self.model_name,
        )


@pytest.fixture
def m3_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_m3.sqlite3"
    db_url = f"sqlite:///{db_file.as_posix()}"
    storage_dir = tmp_path / "private_resumes"
    storage_backend = LocalPrivateStorageBackend(storage_dir)

    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()

    alembic_cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    command.upgrade(alembic_cfg, "head")

    engine = create_engine(db_url, connect_args={"check_same_thread": False})

    @event.listens_for(Engine, "connect")
    def _enable_sqlite_fks(dbapi_connection, _connection_record) -> None:
        if dbapi_connection.__class__.__module__.startswith("sqlite3"):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    testing_session = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    settings = Settings(
        _env_file=None,
        environment="test",
        database_url=db_url,
        secret_key="unit-test-super-secret-key-not-for-production",
        resume_storage_dir=str(storage_dir),
        max_resume_upload_mb=1,
        gemini_api_key="mock-key",
        log_level="WARNING",
    )

    ai_provider = FakeGeminiProvider()
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_storage_backend] = lambda: storage_backend
    app.dependency_overrides[get_ai_provider] = lambda: ai_provider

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
                "storage": storage_backend,
                "storage_dir": storage_dir,
                "ai_provider": ai_provider,
                "session_factory": testing_session,
            }
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
        get_settings.cache_clear()


def _init_and_headers(client: TestClient) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/initialize",
        json={"email": "owner@example.com", "password": "StrongPassword!2026", "full_name": "Alex M."},
    )
    assert resp.status_code == 201, resp.text
    return {"X-CSRF-Token": resp.json()["csrf_token"]}


def test_m3_alembic_migration_tables_and_downgrade(m3_env) -> None:
    engine = m3_env["engine"]
    alembic_cfg = m3_env["alembic_cfg"]
    tables = set(inspect(engine).get_table_names())
    assert {"resumes", "resume_extractions"}.issubset(tables)

    command.downgrade(alembic_cfg, "0001_initial_m2_schema")
    assert "resumes" not in set(inspect(engine).get_table_names())

    command.upgrade(alembic_cfg, "head")
    assert "resumes" in set(inspect(engine).get_table_names())


def test_storage_blocks_path_traversal(m3_env) -> None:
    storage: LocalPrivateStorageBackend = m3_env["storage"]
    with pytest.raises(StorageError):
        storage.read("../secret.txt")
    with pytest.raises(StorageError):
        storage.delete("../../etc/passwd")


def test_parsers_extract_pdf_docx_and_detect_scanned_pdf() -> None:
    pdf_result = parse_resume_document(_make_sample_pdf_bytes(), "pdf")
    assert "Alex Morgan" in pdf_result.text
    assert "Python" in pdf_result.text

    docx_result = parse_resume_document(_make_sample_docx_bytes(), "docx")
    assert "Alex Morgan" in docx_result.text
    assert "AWS Cloud Practitioner" in docx_result.text

    with pytest.raises(OcrRequiredError):
        parse_resume_document(_make_image_only_pdf_bytes(), "pdf")


def test_resumes_require_authentication(m3_env) -> None:
    client: TestClient = m3_env["client"]
    assert client.get("/api/v1/resumes").status_code == 401
    assert (
        client.post(
            "/api/v1/resumes/upload",
            files={"file": ("resume.pdf", _make_sample_pdf_bytes(), "application/pdf")},
        ).status_code
        == 401
    )


def test_upload_validation_duplicates_and_private_storage(m3_env) -> None:
    client: TestClient = m3_env["client"]
    storage_dir: Path = m3_env["storage_dir"]
    headers = _init_and_headers(client)

    # Reject unsupported extension.
    bad_ext = client.post(
        "/api/v1/resumes/upload",
        files={"file": ("notes.txt", b"hello world", "text/plain")},
        headers=headers,
    )
    assert bad_ext.status_code == 400

    # Reject fake PDF signature.
    fake_pdf = client.post(
        "/api/v1/resumes/upload",
        files={"file": ("fake.pdf", b"not a real pdf", "application/pdf")},
        headers=headers,
    )
    assert fake_pdf.status_code == 400

    # Reject oversized file (limit configured to 1 MB in fixture).
    oversized = client.post(
        "/api/v1/resumes/upload",
        files={"file": ("big.pdf", _PDF_BYTES_OVERSIZED := b"%PDF-1.4\n" + b"0" * (1024 * 1024 + 20), "application/pdf")},
        headers=headers,
    )
    assert oversized.status_code == 413

    # Valid PDF upload succeeds, hides storage_key, sets master automatically.
    pdf_bytes = _make_sample_pdf_bytes()
    pdf_upload = client.post(
        "/api/v1/resumes/upload",
        files={"file": ("../../My Resume.pdf", pdf_bytes, "application/pdf")},
        headers=headers,
    )
    assert pdf_upload.status_code == 201, pdf_upload.text
    pdf_data = pdf_upload.json()
    assert pdf_data["is_master_resume"] is True
    assert "storage_key" not in pdf_data
    assert ".." not in pdf_data["original_filename"]
    assert len(list(storage_dir.iterdir())) == 1

    # Duplicate upload rejected.
    dup = client.post(
        "/api/v1/resumes/upload",
        files={"file": ("copy.pdf", pdf_bytes, "application/pdf")},
        headers=headers,
    )
    assert dup.status_code == 409

    # Valid DOCX upload succeeds and is not automatically master.
    docx_upload = client.post(
        "/api/v1/resumes/upload",
        files={
            "file": (
                "alex.docx",
                _make_sample_docx_bytes(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        headers=headers,
    )
    assert docx_upload.status_code == 201, docx_upload.text
    docx_id = docx_upload.json()["id"]
    assert docx_upload.json()["is_master_resume"] is False

    # Switch master resume cleanly (partial unique index upheld).
    set_master = client.post(f"/api/v1/resumes/{docx_id}/set-master", headers=headers)
    assert set_master.status_code == 200
    assert set_master.json()["is_master_resume"] is True
    all_resumes = client.get("/api/v1/resumes").json()
    assert sum(1 for r in all_resumes if r["is_master_resume"]) == 1

    # Delete removes DB row AND private file.
    delete_resp = client.delete(f"/api/v1/resumes/{docx_id}", headers=headers)
    assert delete_resp.status_code == 204
    assert len(list(storage_dir.iterdir())) == 1


def test_analyze_mocked_gemini_edit_reconcile_confirm_and_failure_handling(m3_env) -> None:
    client: TestClient = m3_env["client"]
    app = m3_env["app"]
    headers = _init_and_headers(client)

    # Seed one existing skill & conflicting full_name in M2 profile.
    client.post(
        "/api/v1/profile/skills",
        json={"skill_name": "Python", "skill_category": "Programming Language"},
        headers=headers,
    )

    upload = client.post(
        "/api/v1/resumes/upload",
        files={"file": ("resume.pdf", _make_sample_pdf_bytes(), "application/pdf")},
        headers=headers,
    )
    resume_id = upload.json()["id"]

    # Missing Gemini key handled gracefully with 503.
    app.dependency_overrides[get_ai_provider] = lambda: FakeGeminiProvider(
        error=AiNotConfiguredError("GEMINI_API_KEY is not configured.")
    )
    unconfigured_resp = client.post(f"/api/v1/resumes/{resume_id}/analyze", headers=headers)
    assert unconfigured_resp.status_code == 503

    # Invalid AI output handled safely with 502.
    app.dependency_overrides[get_ai_provider] = lambda: FakeGeminiProvider(
        error=AiExtractionError("Invalid schema from AI.")
    )
    failed_resp = client.post(f"/api/v1/resumes/{resume_id}/analyze", headers=headers)
    assert failed_resp.status_code == 502

    # Valid mocked Gemini extraction succeeds and produces reconciliation report.
    app.dependency_overrides[get_ai_provider] = lambda: FakeGeminiProvider()
    analyzed = client.post(f"/api/v1/resumes/{resume_id}/analyze", headers=headers)
    assert analyzed.status_code == 200, analyzed.text
    payload = analyzed.json()
    assert payload["extraction_status"] == "completed"
    assert payload["extraction_model"] == "gemini-test-model"

    recon = payload["reconciliation"]
    field_map = {f["field"]: f["status"] for f in recon["fields"]}
    assert field_map["full_name"] == "conflicting"  # "Alex M." vs "Alex Morgan"
    assert field_map["university"] == "missing"
    assert "Python" in recon["skills"]["matching"]
    assert "FastAPI" in recon["skills"]["missing_in_profile"]

    # Existing M2 profile must NOT have been auto-overwritten.
    assert client.get("/api/v1/profile").json()["full_name"] == "Alex M."

    # Edit extracted info before confirming.
    edited_profile = payload["extracted_profile"]
    edited_profile["personal_information"]["full_name"] = "Alex Morgan Verified"
    updated_ext = client.put(
        f"/api/v1/resumes/{resume_id}/extraction",
        json={"extracted_profile": edited_profile},
        headers=headers,
    )
    assert updated_ext.status_code == 200
    assert (
        updated_ext.json()["extracted_profile"]["personal_information"]["full_name"]
        == "Alex Morgan Verified"
    )

    # Confirm selected updates explicitly.
    confirm = client.post(
        f"/api/v1/resumes/{resume_id}/confirm",
        json={
            "apply_fields": ["full_name", "university", "degree"],
            "add_skills": ["FastAPI", "PostgreSQL"],
            "add_certifications": True,
            "add_languages": True,
        },
        headers=headers,
    )
    assert confirm.status_code == 200, confirm.text
    confirm_data = confirm.json()
    assert confirm_data["extraction"]["extraction_status"] == "confirmed"
    assert set(confirm_data["updated_fields"]) == {"full_name", "university", "degree"}
    assert set(confirm_data["added_skills"]) == {"FastAPI", "PostgreSQL"}
    assert confirm_data["added_certifications"] == 1
    assert confirm_data["added_languages"] == 1

    # Verify M2 profile and skills persisted properly, without inferred proficiency.
    profile_after = client.get("/api/v1/profile").json()
    assert profile_after["full_name"] == "Alex Morgan Verified"
    assert profile_after["university"] == "Tech University"
    skills_after = {s["skill_name"]: s for s in client.get("/api/v1/profile/skills").json()}
    assert "FastAPI" in skills_after
    assert skills_after["FastAPI"]["proficiency_level"] is None
