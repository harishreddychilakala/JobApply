"""Comprehensive mocked unit and integration tests for Milestone 4 Job Discovery Engine."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import create_engine, event, inspect
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.api.routes.jobs import get_job_providers
from app.core.config import Settings, get_settings
from app.database.session import get_db
from app.main import create_app
from app.models.agent_settings import AgentSettings
from app.models.job import DiscoveryRun, Job
from app.services.job_discovery.base_provider import (
    BaseJobProvider,
    JobSearchParams,
    NormalizedJobData,
    ProviderAuthError,
    ProviderError,
    ProviderRateLimitError,
    ProviderStatus,
    ProviderTimeoutError,
)
from app.services.job_discovery.deduplication_service import upsert_discovered_jobs
from app.services.job_discovery.discovery_service import (
    _IN_PROCESS_DISCOVERY_LOCK,
    run_discovery,
)
from app.services.job_discovery.providers.adzuna_provider import AdzunaProvider
from app.services.job_discovery.providers.ashby_provider import AshbyProvider
from app.services.job_discovery.providers.greenhouse_provider import GreenhouseProvider
from app.services.job_discovery.providers.jooble_provider import JoobleProvider
from app.services.job_discovery.providers.lever_provider import LeverProvider
from app.services.job_discovery.providers.smartrecruiters_provider import SmartRecruitersProvider
from app.services.job_discovery.scheduler import compute_next_scheduled_run, is_discovery_due

BACKEND_ROOT = Path(__file__).resolve().parent.parent


def _mock_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_adzuna_provider_normalization_and_missing_fields() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "api.adzuna.com/v1/api/jobs/us/search/1" in str(request.url)
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": "adz-1",
                        "title": "Software Engineering Intern",
                        "description": "<p>Build <b>APIs</b></p><script>alert(1)</script>",
                        "created": "2026-12-01T10:00:00Z",
                        "redirect_url": "https://www.adzuna.com/land/ad/1",
                        "salary_min": 60000,
                        "salary_max": 80000,
                        "contract_type": "permanent",
                        "company": {"display_name": "Acme Labs"},
                        "location": {"display_name": "Austin, TX (Remote)", "area": ["US", "TX"]},
                    },
                    {
                        "id": "adz-2",
                        "title": "Junior Backend Developer",
                    },
                ]
            },
        )

    provider = AdzunaProvider(
        app_id="demo-id",
        app_key="demo-key",
        http_client=_mock_client(handler),
        max_retries=0,
    )
    jobs = provider.search_jobs(JobSearchParams(keywords=["software"], max_results=10))
    assert len(jobs) == 2
    assert jobs[0].source == "adzuna"
    assert jobs[0].company_name == "Acme Labs"
    assert jobs[0].employment_type == "internship"
    assert jobs[0].workplace_type == "remote"
    assert "alert(1)" not in (jobs[0].description or "")
    assert "Build APIs" in (jobs[0].description or "")
    assert jobs[0].salary_currency == "USD"
    # Missing optional fields handled gracefully.
    assert jobs[1].company_name == "Unknown"
    assert jobs[1].application_url is None


def test_jooble_provider_normalization() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        return httpx.Response(
            200,
            json={
                "totalCount": 1,
                "jobs": [
                    {
                        "id": 9988,
                        "title": "Python Backend Engineer",
                        "location": "Hyderabad, India",
                        "company": "DataCorp",
                        "salary": "₹800,000 - ₹1,200,000",
                        "snippet": "Work with FastAPI &amp; PostgreSQL",
                        "link": "https://jooble.org/jdp/9988",
                        "updated": "2026-12-10T08:00:00+00:00",
                    }
                ],
            },
        )

    provider = JoobleProvider(api_key="demo-key", http_client=_mock_client(handler), max_retries=0)
    jobs = provider.search_jobs(JobSearchParams(keywords=["python"], locations=["Hyderabad"]))
    assert len(jobs) == 1
    assert jobs[0].source == "jooble"
    assert jobs[0].salary_min == 800000.0
    assert jobs[0].salary_max == 1200000.0
    assert jobs[0].salary_currency == "INR"
    assert "FastAPI & PostgreSQL" in (jobs[0].description or "")


def test_greenhouse_lever_ashby_and_smartrecruiters_providers() -> None:
    gh = GreenhouseProvider(
        board_tokens=["acme-tech"],
        http_client=_mock_client(
            lambda _req: httpx.Response(
                200,
                json={
                    "jobs": [
                        {
                            "id": 101,
                            "title": "Full-Stack Software Engineer",
                            "location": {"name": "Remote - US"},
                            "updated_at": "2026-12-05T12:00:00Z",
                            "absolute_url": "https://boards.greenhouse.io/acme-tech/jobs/101",
                            "content": "<p>React and Python stack.</p>",
                        }
                    ]
                },
            )
        ),
        max_retries=0,
    )
    gh_jobs = gh.search_jobs(JobSearchParams(keywords=["python"]))
    assert len(gh_jobs) == 1
    assert gh_jobs[0].company_name == "Acme Tech"
    assert gh_jobs[0].workplace_type == "remote"

    lever = LeverProvider(
        site_tokens=["beta-labs"],
        http_client=_mock_client(
            lambda _req: httpx.Response(
                200,
                json=[
                    {
                        "id": "lev-1",
                        "text": "Backend Engineer Intern",
                        "createdAt": 1764547200000,
                        "workplaceType": "hybrid",
                        "country": "US",
                        "categories": {"location": "San Francisco, CA", "commitment": "Intern"},
                        "descriptionPlain": "Python FastAPI internship.",
                        "applyUrl": "https://jobs.lever.co/beta-labs/lev-1/apply",
                        "salary": {"min": 4000, "max": 6000, "currency": "USD"},
                    }
                ],
            )
        ),
        max_retries=0,
    )
    lever_jobs = lever.search_jobs(JobSearchParams(keywords=["python"]))
    assert len(lever_jobs) == 1
    assert lever_jobs[0].employment_type == "internship"
    assert lever_jobs[0].workplace_type == "hybrid"
    assert lever_jobs[0].salary_min == 4000.0

    ashby = AshbyProvider(
        board_names=["gamma-ai"],
        http_client=_mock_client(
            lambda _req: httpx.Response(
                200,
                json={
                    "jobs": [
                        {
                            "id": "ash-1",
                            "title": "ML Engineer",
                            "location": "New York, NY",
                            "isRemote": True,
                            "workplaceType": "Remote",
                            "employmentType": "FullTime",
                            "isListed": True,
                            "publishedAt": "2026-12-12T00:00:00Z",
                            "applyUrl": "https://jobs.ashbyhq.com/gamma-ai/ash-1/application",
                            "descriptionPlain": "Build Python ML services.",
                            "compensation": {
                                "compensationTiers": [
                                    {
                                        "components": [
                                            {
                                                "compensationType": "Salary",
                                                "minValue": 140000,
                                                "maxValue": 180000,
                                                "currencyCode": "USD",
                                            }
                                        ]
                                    }
                                ]
                            },
                        },
                        {
                            "id": "ash-hidden",
                            "title": "Hidden Role",
                            "isListed": False,
                        },
                    ]
                },
            )
        ),
        max_retries=0,
    )
    ashby_jobs = ashby.search_jobs(JobSearchParams(keywords=["python"]))
    assert len(ashby_jobs) == 1
    assert ashby_jobs[0].salary_max == 180000.0
    assert ashby_jobs[0].employment_type == "full_time"

    sr = SmartRecruitersProvider(
        company_ids=["delta-corp"],
        http_client=_mock_client(
            lambda _req: httpx.Response(
                200,
                json={
                    "content": [
                        {
                            "id": "sr-1",
                            "name": "Software Developer",
                            "releasedDate": "2026-12-14T09:00:00Z",
                            "location": {"city": "Bengaluru", "region": "KA", "country": "India", "remote": False},
                            "typeOfEmployment": {"id": "full_time", "label": "Full-time"},
                            "company": {"name": "Delta Corp"},
                        }
                    ]
                },
            )
        ),
        max_retries=0,
    )
    sr_jobs = sr.search_jobs(JobSearchParams(keywords=["software"]))
    assert len(sr_jobs) == 1
    assert sr_jobs[0].company_name == "Delta Corp"
    assert sr_jobs[0].employment_type == "full_time"


def test_provider_handles_auth_rate_limit_timeout_and_invalid_json() -> None:
    auth_provider = AdzunaProvider(
        app_id="bad", app_key="bad", http_client=_mock_client(lambda _: httpx.Response(401)), max_retries=0
    )
    with pytest.raises(ProviderAuthError):
        auth_provider.search_jobs(JobSearchParams())

    with patch("time.sleep", return_value=None):
        rl_provider = AdzunaProvider(
            app_id="id",
            app_key="key",
            http_client=_mock_client(lambda _: httpx.Response(429)),
            max_retries=1,
        )
        with pytest.raises(ProviderRateLimitError):
            rl_provider.search_jobs(JobSearchParams())

    def timeout_handler(_req):
        raise httpx.ReadTimeout("timed out")

    to_provider = AdzunaProvider(
        app_id="id", app_key="key", http_client=_mock_client(timeout_handler), max_retries=0
    )
    with pytest.raises(ProviderTimeoutError):
        to_provider.search_jobs(JobSearchParams())

    bad_json_provider = AdzunaProvider(
        app_id="id",
        app_key="key",
        http_client=_mock_client(lambda _: httpx.Response(200, content=b"not-json")),
        max_retries=0,
    )
    with pytest.raises(ProviderError):
        bad_json_provider.search_jobs(JobSearchParams())


class _StaticProvider(BaseJobProvider):
    def __init__(self, source_name: str, jobs=None, error=None, configured=True) -> None:
        super().__init__()
        self.source_name = source_name
        self.display_name = source_name.title()
        self._jobs = jobs or []
        self._error = error
        self._configured = configured

    def is_configured(self) -> bool:
        return self._configured

    def get_status(self) -> ProviderStatus:
        return ProviderStatus(
            source=self.source_name,
            display_name=self.display_name,
            configured=self._configured,
            status="configured" if self._configured else "not_configured",
            requires_credentials=False,
            details="Test provider",
        )

    def search_jobs(self, _search_params: JobSearchParams) -> list[NormalizedJobData]:
        if self._error is not None:
            raise self._error
        return self._jobs


@pytest.fixture
def m4_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_m4.sqlite3"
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
                "app": app,
                "engine": engine,
                "alembic_cfg": alembic_cfg,
                "session_factory": testing_session,
                "settings": settings,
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


def test_m4_migration_and_auth_protection(m4_env) -> None:
    engine = m4_env["engine"]
    alembic_cfg = m4_env["alembic_cfg"]
    client: TestClient = m4_env["client"]

    tables = set(inspect(engine).get_table_names())
    assert {"jobs", "discovery_runs"}.issubset(tables)

    assert client.get("/api/v1/jobs").status_code == 401
    assert client.get("/api/v1/jobs/sources").status_code == 401
    assert client.get("/api/v1/jobs/discovery/status").status_code == 401
    assert client.post("/api/v1/jobs/search").status_code == 401

    command.downgrade(alembic_cfg, "0002_resume_intelligence")
    assert "jobs" not in set(inspect(engine).get_table_names())
    command.upgrade(alembic_cfg, "head")
    assert "jobs" in set(inspect(engine).get_table_names())


def test_deduplication_updates_existing_and_preserves_distinct_jobs(m4_env) -> None:
    user_id, _headers = _init_owner(m4_env["client"])
    session_factory = m4_env["session_factory"]

    now = datetime.now(timezone.utc)
    batch1 = [
        NormalizedJobData(
            source="adzuna",
            source_job_id="1",
            title="Software Engineer",
            company_name="Acme Corp",
            location="Austin, TX",
            employment_type="full_time",
            workplace_type="hybrid",
            application_url="https://acme.com/jobs/se-1?utm_source=adzuna",
            posted_at=now,
        ),
        # Different location -> must NOT be merged!
        NormalizedJobData(
            source="adzuna",
            source_job_id="2",
            title="Software Engineer",
            company_name="Acme Corp",
            location="London, UK",
            employment_type="full_time",
            workplace_type="onsite",
            application_url="https://acme.com/jobs/se-2",
            posted_at=now,
        ),
    ]
    batch2 = [
        # Same job from Jooble with tracking param & extra description -> must deduplicate & refresh!
        NormalizedJobData(
            source="jooble",
            source_job_id="j-99",
            title="Software Engineer",
            company_name="Acme Corp",
            location="Austin, TX",
            description="Full backend engineering role.",
            salary_min=110000.0,
            salary_currency="USD",
            application_url="https://acme.com/jobs/se-1?utm_source=jooble",
        ),
    ]

    with session_factory() as db:
        new1, upd1 = upsert_discovered_jobs(db, user_id, batch1)
        assert (new1, upd1) == (2, 0)

        new2, upd2 = upsert_discovered_jobs(db, user_id, batch2)
        assert (new2, upd2) == (0, 1)

        stored = db.query(Job).all()
        assert len(stored) == 2
        austin = next(j for j in stored if j.location == "Austin, TX")
        assert austin.description == "Full backend engineering role."
        assert float(austin.salary_min) == 110000.0


def test_manual_discovery_partial_failure_filters_and_pagination(m4_env) -> None:
    client: TestClient = m4_env["client"]
    app = m4_env["app"]
    _user_id, headers = _init_owner(client)

    now = datetime.now(timezone.utc)
    good_provider = _StaticProvider(
        "greenhouse",
        jobs=[
            NormalizedJobData(
                source="greenhouse",
                source_job_id="gh-1",
                title="Python Backend Intern",
                company_name="Acme AI",
                description="FastAPI & PostgreSQL internship",
                location="Remote",
                employment_type="internship",
                workplace_type="remote",
                application_url="https://boards.greenhouse.io/acme/jobs/1",
                posted_at=now,
            ),
            NormalizedJobData(
                source="greenhouse",
                source_job_id="gh-2",
                title="Frontend Engineer",
                company_name="Beta Corp",
                description="React and TypeScript SPA",
                location="New York, NY",
                employment_type="full_time",
                workplace_type="hybrid",
                application_url="https://boards.greenhouse.io/beta/jobs/2",
                posted_at=now - timedelta(days=2),
            ),
        ],
    )
    failing_provider = _StaticProvider(
        "adzuna", error=ProviderRateLimitError("Adzuna rate limit exceeded (HTTP 429).")
    )
    unconfigured_provider = _StaticProvider("jooble", configured=False)

    app.dependency_overrides[get_job_providers] = lambda: [
        good_provider,
        failing_provider,
        unconfigured_provider,
    ]

    # Trigger manual discovery — failure of Adzuna must not block Greenhouse.
    run_resp = client.post("/api/v1/jobs/search", json={}, headers=headers)
    assert run_resp.status_code == 200, run_resp.text
    run_data = run_resp.json()
    assert run_data["status"] == "partial_success"
    assert run_data["total_discovered"] == 2
    assert run_data["new_jobs_count"] == 2

    # Filtering & pagination.
    interns = client.get("/api/v1/jobs?employment_type=internship&workplace_type=remote")
    assert interns.status_code == 200
    assert interns.json()["total"] == 1
    job_id = interns.json()["items"][0]["id"]

    page_resp = client.get("/api/v1/jobs?page=1&page_size=1")
    assert page_resp.json()["total"] == 2
    assert page_resp.json()["total_pages"] == 2
    assert len(page_resp.json()["items"]) == 1

    # Detail endpoint returns sanitized description.
    detail = client.get(f"/api/v1/jobs/{job_id}")
    assert detail.status_code == 200
    assert "FastAPI" in detail.json()["description"]

    # Discovery status reports latest run & stored count.
    status_resp = client.get("/api/v1/jobs/discovery/status")
    assert status_resp.status_code == 200
    assert status_resp.json()["total_stored_jobs"] == 2
    assert status_resp.json()["configured_provider_count"] == 2


def test_scheduler_due_logic_and_overlap_prevention(m4_env) -> None:
    user_id, _headers = _init_owner(m4_env["client"])
    session_factory = m4_env["session_factory"]
    settings = m4_env["settings"]

    with session_factory() as db:
        cfg = db.query(AgentSettings).filter_by(user_id=user_id).one()
        assert cfg.discovery_schedule_enabled is False
        assert is_discovery_due(db, user_id, cfg) is False

        cfg.discovery_schedule_enabled = True
        cfg.search_frequency_hours = 6
        db.commit()
        assert is_discovery_due(db, user_id, cfg) is True

        db.add(
            DiscoveryRun(
                user_id=user_id,
                trigger_type="scheduled",
                status="completed",
                started_at=datetime.now(timezone.utc) - timedelta(hours=2),
            )
        )
        db.commit()
        assert is_discovery_due(db, user_id, cfg) is False

        # Verify overlap lock returns HTTP 409 when another run holds lock.
        assert _IN_PROCESS_DISCOVERY_LOCK.acquire(blocking=False) is True
        try:
            with pytest.raises(Exception) as exc_info:
                run_discovery(
                    db,
                    user_id,
                    [_StaticProvider("greenhouse")],
                    JobSearchParams(),
                )
            assert getattr(exc_info.value, "status_code", None) == 409
        finally:
            _IN_PROCESS_DISCOVERY_LOCK.release()

        # Verify next scheduled run calculation when disabled vs enabled.
        enabled, interval, next_run = compute_next_scheduled_run(db, user_id, settings)
        assert enabled is False  # global test setting disabled
        assert interval == 6
        assert next_run is None
