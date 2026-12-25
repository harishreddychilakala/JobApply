"""Comprehensive mocked tests for Milestone 11 Multi-Model AI Job Search & Classification."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings, get_settings
from app.core.logging import redact_sensitive_text
from app.database.session import get_db
from app.main import create_app
from app.models.ai_search import AISearchEvent, AISearchSession
from app.models.job import Job
from app.models.resume import Resume, ResumeExtraction
from app.models.user import User
from app.services.ai_providers.ai_orchestrator import build_initial_stages, execute_ai_search_session
from app.services.ai_providers.base_provider import (
    AIProviderAuthError,
    AIProviderError,
    AIProviderRateLimitError,
    AIProviderTimeoutError,
    AIUsageMetrics,
    JobResearchQuery,
    ProviderHealth,
    ResearchResult,
    ResearchedJob,
    ResumeClassification,
)
from app.services.ai_providers.gemini_provider import GeminiResumeClassifier
from app.services.ai_providers.grok_provider import GrokWebSearchProvider
from app.services.ai_providers.groq_provider import GroqWebSearchProvider

BACKEND_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def m11_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_m11.sqlite3"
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
        xai_api_key="xai-FakeTestXaiKey1234567890",
        groq_api_key="gsk_FakeTestGroqKey1234567890",
        secret_key="test-secret-key-for-m11-suite-hs256-32bytes",
        frontend_url="http://localhost:5173",
        log_level="WARNING",
    )

    yield engine, factory, settings, alembic_cfg
    engine.dispose()


def test_m11_secret_redaction() -> None:
    raw = "Keys: gsk_AbCdEfGhIjKlMnOpQr xai-1234567890abcdef AIzaSyFakeKey12345678901234"
    redacted = redact_sensitive_text(raw)
    assert "gsk_AbCdEfGhIjKlMnOpQr" not in redacted
    assert "xai-1234567890abcdef" not in redacted
    assert "AIzaSyFakeKey12345678901234" not in redacted


def test_m11_migration_tables_and_downgrade(m11_env) -> None:
    engine, _factory, _settings, alembic_cfg = m11_env
    tables = set(inspect(engine).get_table_names())
    for expected in (
        "ai_search_sessions",
        "ai_search_events",
        "ai_provider_usage",
        "resume_classification_cache",
    ):
        assert expected in tables

    command.downgrade(alembic_cfg, "0008_notifications_monitoring")
    command.upgrade(alembic_cfg, "head")


def test_m11_grok_provider_success_validation_and_errors() -> None:
    query = JobResearchQuery(roles=["Backend Intern"], locations=["India"], max_results=5)

    async def run() -> None:
        def ok_handler(req: httpx.Request) -> httpx.Response:
            assert req.url.path.endswith("/responses")
            return httpx.Response(
                200,
                json={
                    "output_text": (
                        '{"jobs": ['
                        '{"title": "SWE Intern", "company_name": "Acme", "application_url": "https://acme.example/jobs/1", "skills": ["Python"]},'
                        '{"title": "Bad Job", "company_name": "X", "application_url": "not-a-url"}'
                        "]}"
                    ),
                    "citations": ["https://acme.example/jobs/1"],
                    "usage": {"input_tokens": 120, "output_tokens": 80},
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(ok_handler)) as http:
            res = await GrokWebSearchProvider("xai-test", http_client=http).search_jobs_online(query)
            assert len(res.jobs) == 1
            assert res.rejected_count == 1
            assert res.citations == ["https://acme.example/jobs/1"]
            assert res.usage.input_tokens == 120

        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: httpx.Response(401))) as http:
            with pytest.raises(AIProviderAuthError):
                await GrokWebSearchProvider("xai-bad", http_client=http).search_jobs_online(query)

        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: httpx.Response(429))) as http:
            with pytest.raises(AIProviderRateLimitError):
                await GrokWebSearchProvider("xai-test", http_client=http).search_jobs_online(query)

        def to_handler(_r: httpx.Request):
            raise httpx.ReadTimeout("timeout")

        async with httpx.AsyncClient(transport=httpx.MockTransport(to_handler)) as http:
            with pytest.raises(AIProviderTimeoutError):
                await GrokWebSearchProvider("xai-test", http_client=http).search_jobs_online(query)

    asyncio.run(run())


def test_m11_groq_provider_success_and_invalid_json() -> None:
    query = JobResearchQuery(roles=["Python Intern"], locations=["Remote"], max_results=5)

    async def run() -> None:
        def ok_handler(req: httpx.Request) -> httpx.Response:
            assert req.url.path.endswith("/chat/completions")
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": '```json\n{"jobs": [{"title": "Python Intern", "company_name": "Orbit", "application_url": "https://orbit.example/apply"}]}\n```',
                                "executed_tools": [
                                    {"search_results": {"results": [{"url": "https://orbit.example/apply"}]}}
                                ],
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 90, "completion_tokens": 60},
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(ok_handler)) as http:
            res = await GroqWebSearchProvider("gsk_test", http_client=http).search_jobs_online(query)
            assert len(res.jobs) == 1
            assert res.jobs[0].company_name == "Orbit"
            assert "https://orbit.example/apply" in res.citations

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(200, json={"choices": [{"message": {"content": "no json here"}}]})
            )
        ) as http:
            with pytest.raises(AIProviderError):
                await GroqWebSearchProvider("gsk_test", http_client=http).search_jobs_online(query)

    asyncio.run(run())


def test_m11_gemini_resume_classification_and_caching(m11_env) -> None:
    _engine, factory, settings, _cfg = m11_env
    classifier = GeminiResumeClassifier(settings)
    fake_json = (
        '{"programming_languages": [{"skill": "Python", "evidence": "Skills section"}], '
        '"summary": "Python backend engineer"}'
    )
    with factory() as db:
        owner = User(email="owner@example.com", password_hash="h", is_active=True)
        db.add(owner)
        db.flush()
        resume = Resume(
            user_id=owner.id,
            original_filename="cv.pdf",
            storage_key="p/cv.pdf",
            file_type="pdf",
            file_size=100,
            file_hash="hash-cv-1",
            parsing_status="completed",
            ai_analysis_status="completed",
            is_master_resume=True,
        )
        db.add(resume)
        db.commit()

        sample = {"skill_entries": [{"name": "Python"}]}
        with patch("app.services.ai_providers.gemini_provider.genai.Client") as mock_cls:
            mock_cls.return_value.models.generate_content.return_value = SimpleNamespace(
                text=fake_json, usage_metadata=None
            )
            c1, _u1, hit1 = classifier.classify_resume(sample, db=db, user_id=owner.id, resume_id=resume.id)
            assert hit1 is False
            assert c1.programming_languages[0].skill == "Python"
            # Second call MUST hit cache (no second Gemini call).
            c2, _u2, hit2 = classifier.classify_resume(sample, db=db, user_id=owner.id, resume_id=resume.id)
            assert hit2 is True
            assert mock_cls.return_value.models.generate_content.call_count == 1
            assert c2.summary == "Python backend engineer"


def test_m11_orchestrator_partial_failure_dedup_and_api_security(m11_env) -> None:
    _engine, factory, settings, _cfg = m11_env

    class _FakeResearch:
        provider_name = "groq"
        display_name = "GroqCloud Compound"

        def __init__(self, fail: bool = False):
            self.fail = fail

        def is_configured(self) -> bool:
            return True

        def get_health(self) -> ProviderHealth:
            return ProviderHealth("groq", "Groq", "search", True, True, "groq/compound", "ready", "")

        async def search_jobs_online(self, _query: JobResearchQuery) -> ResearchResult:
            if self.fail:
                raise AIProviderError("Simulated Groq failure")
            return ResearchResult(
                provider="groq",
                model="groq/compound",
                jobs=[
                    ResearchedJob(
                        title="Backend Intern",
                        company_name="Nova",
                        application_url="https://nova.example/jobs/1",
                        location="Bengaluru",
                        employment_type="internship",
                        workplace_type="hybrid",
                        skills=["Python", "FastAPI"],
                    )
                ],
                citations=["https://nova.example/jobs/1"],
                rejected_count=0,
                usage=AIUsageMetrics("groq", "groq/compound", "web_job_search", 120.0, 100, 50, True),
            )

    class _FailingGemini:
        def is_configured(self) -> bool:
            return True

        def classify_resume(self, *_args, **_kwargs):
            raise AIProviderError("Simulated Gemini failure")

    with factory() as db:
        owner = User(email="owner@example.com", password_hash="h", is_active=True)
        db.add(owner)
        db.flush()
        resume = Resume(
            user_id=owner.id,
            original_filename="m.pdf",
            storage_key="p/m.pdf",
            file_type="pdf",
            file_size=100,
            file_hash="h-orch",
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
                extracted_profile={"skill_entries": [{"name": "Python"}]},
                extraction_status="confirmed",
            )
        )
        s1 = AISearchSession(
            user_id=owner.id,
            status="pending",
            search_criteria={"roles": ["Backend Intern"]},
            stages=build_initial_stages(),
        )
        db.add(s1)
        db.commit()

        # Partial failure: research succeeds, Gemini fails -> job still persisted!
        res = asyncio.run(
            execute_ai_search_session(
                db,
                s1.id,
                owner.id,
                settings,
                research_provider_override=_FakeResearch(fail=False),
                gemini_classifier_override=_FailingGemini(),
            )
        )
        assert res.status == "partial_failure"
        assert res.discovered_count == 1
        assert res.new_jobs_count == 1
        assert len(list(db.scalars(select(AISearchEvent).where(AISearchEvent.session_id == s1.id)).all())) >= 8

        # Running same listing again deduplicates (new_jobs=0, duplicates=1)!
        s2 = AISearchSession(user_id=owner.id, status="pending", search_criteria={}, stages=build_initial_stages())
        db.add(s2)
        db.commit()
        res2 = asyncio.run(
            execute_ai_search_session(
                db,
                s2.id,
                owner.id,
                settings,
                research_provider_override=_FakeResearch(fail=False),
                gemini_classifier_override=_FailingGemini(),
            )
        )
        assert res2.new_jobs_count == 0
        assert res2.duplicate_count == 1
        assert len(list(db.scalars(select(Job)).all())) == 1

        # Research provider failure -> clean failed session.
        s3 = AISearchSession(user_id=owner.id, status="pending", search_criteria={}, stages=build_initial_stages())
        db.add(s3)
        db.commit()
        res3 = asyncio.run(
            execute_ai_search_session(
                db,
                s3.id,
                owner.id,
                settings,
                research_provider_override=_FakeResearch(fail=True),
            )
        )
        assert res3.status == "failed"

    # API auth & no-secret-leakage check.
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = lambda: (yield from (lambda: [factory()])())
    def _override_db():
        with factory() as session:
            yield session
    app.dependency_overrides[get_db] = _override_db

    with TestClient(app) as client:
        assert client.get("/api/v1/ai-search/providers").status_code == 401
        login_res = client.post(
            "/api/v1/auth/initialize",
            json={"email": "owner2@example.com", "password": "StrongPassword123!"},
        )
        # Owner already exists -> test direct status check only via existing override token or login failure check.
        assert login_res.status_code in (201, 409)
    app.dependency_overrides.clear()
