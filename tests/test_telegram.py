"""Comprehensive mocked unit and integration tests for Telegram Bot integration."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.logging import redact_sensitive_text
from app.database.session import get_db
from app.main import create_app
from app.models.job import Job
from app.models.user import User
from app.services.job_discovery.base_provider import NormalizedJobData
from app.services.job_discovery.deduplication_service import upsert_discovered_jobs
from app.services.telegram.bot_service import TelegramBotService
from app.services.telegram.job_extractor import (
    TelegramAiNotConfiguredError,
    TelegramExtractedJob,
    TelegramJobExtractionError,
    TelegramJobExtractor,
    extract_urls_from_message,
)
from app.services.telegram.telegram_client import (
    TelegramAuthError,
    TelegramClient,
    TelegramNotConfiguredError,
    TelegramRateLimitError,
)

BACKEND_ROOT = Path(__file__).resolve().parent.parent
FAKE_TOKEN = "123456789:AAFakeTestTokenDoNotUseInProduction_XYZ"
OWNER_TG_ID = 987654321
OTHER_TG_ID = 111222333


def _build_settings(**overrides) -> Settings:
    defaults = {
        "_env_file": None,
        "environment": "test",
        "database_url": "",
        "gemini_api_key": "fake-gemini-key-for-tests",
        "gemini_model": "gemini-2.5-flash",
        "secret_key": "test-secret-key-for-telegram-suite-hs256-32bytes",
        "frontend_url": "http://localhost:5173",
        "log_level": "WARNING",
        "telegram_bot_token": FAKE_TOKEN,
        "telegram_owner_user_id": str(OWNER_TG_ID),
        "telegram_polling_enabled": True,
        "telegram_poll_timeout": 10,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _make_sqlite_session_factory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[sessionmaker[Session], str]:
    db_file = tmp_path / "telegram_test.sqlite3"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()

    alembic_cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    command.upgrade(alembic_cfg, "head")

    engine = create_engine(db_url, connect_args={"check_same_thread": False})
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    return factory, db_url


def _seed_owner(factory: sessionmaker[Session]) -> int:
    with factory() as db:
        user = User(email="owner@example.com", password_hash="hashed", is_active=True)
        db.add(user)
        db.commit()
        db.refresh(user)
        return user.id


class _FakeTelegramClient:
    """In-memory TelegramClient stub capturing outgoing replies."""

    def __init__(self) -> None:
        self.sent_messages: list[dict] = []

    async def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        reply_to_message_id: int | None = None,
        disable_web_page_preview: bool = True,
    ) -> dict:
        msg = {
            "chat_id": chat_id,
            "text": text,
            "reply_to_message_id": reply_to_message_id,
        }
        self.sent_messages.append(msg)
        return {"message_id": len(self.sent_messages)}


class _FakeExtractor:
    """Stub Gemini extractor returning predefined responses or raising errors."""

    def __init__(self, result: TelegramExtractedJob | Exception, model_name: str = "gemini-2.5-flash") -> None:
        self._result = result
        self.model_name = model_name
        self.calls: list[tuple[str, list[str] | None]] = []

    def extract_job(self, message_text: str, *, extracted_urls: list[str] | None = None) -> TelegramExtractedJob:
        self.calls.append((message_text, extracted_urls))
        if isinstance(self._result, Exception):
            raise self._result
        return self._result


def test_telegram_token_redaction() -> None:
    raw = (
        f"POST https://api.telegram.org/bot{FAKE_TOKEN}/getUpdates failed; "
        f"file https://api.telegram.org/file/bot{FAKE_TOKEN}/docs/a.pdf; "
        f"telegram_bot_token={FAKE_TOKEN}"
    )
    redacted = redact_sensitive_text(raw)
    assert FAKE_TOKEN not in redacted
    assert "api.telegram.org/bot[REDACTED]/getUpdates" in redacted
    assert "api.telegram.org/file/bot[REDACTED]/docs/a.pdf" in redacted
    assert "telegram_bot_token=[REDACTED]" in redacted


def test_telegram_settings_validation() -> None:
    assert _build_settings(telegram_bot_token="", telegram_owner_user_id="123").is_telegram_configured is False
    assert _build_settings(telegram_bot_token=FAKE_TOKEN, telegram_owner_user_id="").is_telegram_configured is False
    assert _build_settings(telegram_bot_token=FAKE_TOKEN, telegram_owner_user_id="not-a-number").is_telegram_configured is False
    assert _build_settings(telegram_bot_token=FAKE_TOKEN, telegram_owner_user_id="-5").is_telegram_configured is False

    valid = _build_settings()
    assert valid.is_telegram_configured is True
    assert valid.parsed_telegram_owner_user_id == OWNER_TG_ID


def test_telegram_client_mock_transport_and_errors() -> None:
    async def run() -> None:
        def ok_handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path.endswith("/getMe"):
                return httpx.Response(200, json={"ok": True, "result": {"id": 42, "username": "jobpilot_test_bot"}})
            if path.endswith("/deleteWebhook"):
                return httpx.Response(200, json={"ok": True, "result": True})
            if path.endswith("/getUpdates"):
                return httpx.Response(200, json={"ok": True, "result": [{"update_id": 100}]})
            if path.endswith("/sendMessage"):
                return httpx.Response(200, json={"ok": True, "result": {"message_id": 7}})
            return httpx.Response(404, json={"ok": False, "description": "not found"})

        async with httpx.AsyncClient(transport=httpx.MockTransport(ok_handler)) as http:
            client = TelegramClient(FAKE_TOKEN, http_client=http)
            me = await client.get_me()
            assert me["username"] == "jobpilot_test_bot"
            assert await client.delete_webhook() is True
            updates = await client.get_updates(offset=99, timeout=5)
            assert updates == [{"update_id": 100}]
            sent = await client.send_message(OWNER_TG_ID, "hello")
            assert sent["message_id"] == 7

        # Empty token raises TelegramNotConfiguredError
        with pytest.raises(TelegramNotConfiguredError):
            await TelegramClient("").get_me()

        # 401 raises TelegramAuthError without leaking token
        def auth_fail(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(401, json={"ok": False, "error_code": 401, "description": "Unauthorized"})

        async with httpx.AsyncClient(transport=httpx.MockTransport(auth_fail)) as http:
            with pytest.raises(TelegramAuthError) as exc_info:
                await TelegramClient(FAKE_TOKEN, http_client=http).get_me()
            assert FAKE_TOKEN not in str(exc_info.value)

        # 429 raises TelegramRateLimitError with retry_after
        def rate_limit(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                429,
                json={"ok": False, "error_code": 429, "parameters": {"retry_after": 12}},
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(rate_limit)) as http:
            with pytest.raises(TelegramRateLimitError) as rl_exc:
                await TelegramClient(FAKE_TOKEN, http_client=http).get_updates()
            assert rl_exc.value.retry_after == 12

    asyncio.run(run())


def test_extract_urls_from_message() -> None:
    msg = {
        "text": "Apply at https://careers.acme.example/jobs/123 or visit https://acme.example.",
        "entities": [
            {"type": "text_link", "url": "https://apply.acme.example/form"},
            {"type": "bold"},
        ],
        "caption_entities": [
            {"type": "text_link", "url": "https://careers.acme.example/jobs/123"},
        ],
    }
    urls = extract_urls_from_message(msg)
    assert "https://apply.acme.example/form" in urls
    assert "https://careers.acme.example/jobs/123" in urls
    assert "https://acme.example" in urls
    assert len(urls) == 3


def test_bot_rejects_unauthorized_and_bot_senders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, _ = _make_sqlite_session_factory(tmp_path, monkeypatch)
    _seed_owner(factory)
    settings = _build_settings()
    tg_client = _FakeTelegramClient()
    extractor = _FakeExtractor(TelegramExtractedJob(is_job_posting=True, title="SWE"))
    service = TelegramBotService(settings, tg_client, job_extractor=extractor, session_factory=factory)

    async def run() -> None:
        r1 = await service.process_update(
            {
                "update_id": 1,
                "message": {
                    "message_id": 10,
                    "from": {"id": OTHER_TG_ID, "is_bot": False},
                    "chat": {"id": OTHER_TG_ID},
                    "text": "/status",
                },
            }
        )
        r2 = await service.process_update(
            {
                "update_id": 2,
                "message": {
                    "message_id": 11,
                    "from": {"id": OWNER_TG_ID, "is_bot": True},
                    "chat": {"id": OWNER_TG_ID},
                    "text": "/start",
                },
            }
        )
        assert r1.status == "unauthorized"
        assert r2.status == "unauthorized"
        assert tg_client.sent_messages == []
        assert extractor.calls == []

    asyncio.run(run())


def test_bot_commands_start_help_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, _ = _make_sqlite_session_factory(tmp_path, monkeypatch)
    _seed_owner(factory)
    settings = _build_settings(greenhouse_board_tokens="figma")
    tg_client = _FakeTelegramClient()
    service = TelegramBotService(
        settings,
        tg_client,
        job_extractor=_FakeExtractor(TelegramExtractedJob(is_job_posting=False)),
        session_factory=factory,
    )

    async def run() -> None:
        for idx, cmd in enumerate(("/start", "/help", "/status", "/unknown"), start=1):
            res = await service.process_update(
                {
                    "update_id": idx,
                    "message": {
                        "message_id": idx,
                        "from": {"id": OWNER_TG_ID, "is_bot": False},
                        "chat": {"id": OWNER_TG_ID},
                        "text": f"{cmd}@my_jobpilot_bot" if cmd == "/start" else cmd,
                    },
                }
            )
            assert res.status == "command"
            assert res.reply_sent is True

        assert "Welcome to JobPilot AI Bot" in tg_client.sent_messages[0]["text"]
        assert "JobPilot AI Bot Help" in tg_client.sent_messages[1]["text"]

        status_text = tg_client.sent_messages[2]["text"]
        assert "JobPilot AI Status" in status_text
        assert "Database: connected" in status_text
        assert "Gemini AI: configured" in status_text
        assert "Stored jobs: 0" in status_text
        assert "Jobs from Telegram: 0" in status_text
        assert FAKE_TOKEN not in status_text
        assert str(OWNER_TG_ID) not in status_text
        assert "fake-gemini-key" not in status_text

        assert "Unknown command" in tg_client.sent_messages[3]["text"]

    asyncio.run(run())


def test_bot_ingests_forwarded_job_and_deduplicates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, _ = _make_sqlite_session_factory(tmp_path, monkeypatch)
    owner_id = _seed_owner(factory)
    settings = _build_settings()
    tg_client = _FakeTelegramClient()

    extracted = TelegramExtractedJob(
        is_job_posting=True,
        title="Backend Engineering Intern",
        company_name="Acme Systems",
        location="Bengaluru, India",
        country="India",
        employment_type="internship",
        workplace_type="hybrid",
        salary_min=45000,
        salary_max=30000,  # Intentionally swapped to verify normalization.
        salary_currency="inr",
        description="<p>Build FastAPI microservices</p><script>alert(1)</script>",
        application_url="https://careers.acme.example/jobs/backend-intern?utm_source=telegram",
    )
    extractor = _FakeExtractor(extracted)
    service = TelegramBotService(settings, tg_client, job_extractor=extractor, session_factory=factory)

    update = {
        "update_id": 10,
        "message": {
            "message_id": 200,
            "date": 1735000000,
            "from": {"id": OWNER_TG_ID, "is_bot": False},
            "chat": {"id": OWNER_TG_ID},
            "forward_origin": {
                "type": "channel",
                "date": 1734999000,
                "chat": {"id": -100999888, "title": "Tech Jobs Channel", "username": "techjobs"},
                "message_id": 555,
            },
            "text": "Hiring Backend Engineering Intern at Acme Systems in Bengaluru! Apply here.",
        },
    }

    async def run() -> None:
        first = await service.process_update(update)
        assert first.status == "saved_new"
        assert first.job_title == "Backend Engineering Intern"
        assert "Saved new job" in tg_client.sent_messages[-1]["text"]

        # Re-forwarding the same message deduplicates cleanly.
        second_update = {**update, "update_id": 11, "message": {**update["message"], "message_id": 201}}
        second = await service.process_update(second_update)
        assert second.status == "updated_duplicate"
        assert "Already in JobPilot AI" in tg_client.sent_messages[-1]["text"]

    asyncio.run(run())

    with factory() as db:
        jobs = list(db.scalars(select(Job).where(Job.user_id == owner_id)).all())
        assert len(jobs) == 1
        job = jobs[0]
        assert job.source == "telegram"
        assert job.source_job_id == "fwd:-100999888:555"
        assert job.company_name == "Acme Systems"
        assert job.employment_type == "internship"
        assert job.workplace_type == "hybrid"
        assert float(job.salary_min or 0) == 30000.0
        assert float(job.salary_max or 0) == 45000.0
        assert job.salary_currency == "INR"
        assert "<script>" not in (job.description or "")
        assert job.raw_data.get("forward_chat_title") == "Tech Jobs Channel"


def test_bot_cross_source_deduplication_with_existing_provider_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, _ = _make_sqlite_session_factory(tmp_path, monkeypatch)
    owner_id = _seed_owner(factory)

    # Seed job previously discovered via Adzuna.
    with factory() as db:
        upsert_discovered_jobs(
            db,
            owner_id,
            [
                NormalizedJobData(
                    source="adzuna",
                    source_job_id="adz-999",
                    title="Frontend Engineer",
                    company_name="Orbit Labs",
                    location="Remote",
                    workplace_type="remote",
                    application_url="https://jobs.orbit.example/frontend",
                )
            ],
        )

    tg_client = _FakeTelegramClient()
    extractor = _FakeExtractor(
        TelegramExtractedJob(
            is_job_posting=True,
            title="Frontend Engineer",
            company_name="Orbit Labs",
            location="Remote",
            workplace_type="remote",
            application_url="https://jobs.orbit.example/frontend?utm_medium=social",
        )
    )
    service = TelegramBotService(_build_settings(), tg_client, job_extractor=extractor, session_factory=factory)

    async def run() -> None:
        res = await service.process_update(
            {
                "update_id": 20,
                "message": {
                    "message_id": 300,
                    "from": {"id": OWNER_TG_ID, "is_bot": False},
                    "chat": {"id": OWNER_TG_ID},
                    "text": "Orbit Labs is hiring a Frontend Engineer (Remote).",
                },
            }
        )
        assert res.status == "updated_duplicate"

    asyncio.run(run())

    with factory() as db:
        total = db.scalar(select(func.count(Job.id)).where(Job.user_id == owner_id))
        assert total == 1


def test_bot_handles_non_job_and_extraction_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, _ = _make_sqlite_session_factory(tmp_path, monkeypatch)
    owner_id = _seed_owner(factory)
    settings = _build_settings()

    msg = {
        "update_id": 30,
        "message": {
            "message_id": 400,
            "from": {"id": OWNER_TG_ID, "is_bot": False},
            "chat": {"id": OWNER_TG_ID},
            "text": "Hey, good morning!",
        },
    }

    async def run() -> None:
        c1 = _FakeTelegramClient()
        s1 = TelegramBotService(
            settings,
            c1,
            job_extractor=_FakeExtractor(TelegramExtractedJob(is_job_posting=False)),
            session_factory=factory,
        )
        r1 = await s1.process_update(msg)
        assert r1.status == "not_a_job"
        assert "does not look like a specific job posting" in c1.sent_messages[0]["text"]

        c2 = _FakeTelegramClient()
        s2 = TelegramBotService(
            settings,
            c2,
            job_extractor=_FakeExtractor(TelegramJobExtractionError("Gemini returned invalid JSON.")),
            session_factory=factory,
        )
        r2 = await s2.process_update(msg)
        assert r2.status == "error"
        assert "invalid JSON" in c2.sent_messages[0]["text"]

        c3 = _FakeTelegramClient()
        s3 = TelegramBotService(
            settings,
            c3,
            job_extractor=_FakeExtractor(TelegramAiNotConfiguredError("missing")),
            session_factory=factory,
        )
        r3 = await s3.process_update(msg)
        assert r3.status == "error"
        assert "Gemini AI is not configured" in c3.sent_messages[0]["text"]

    asyncio.run(run())

    with factory() as db:
        assert db.scalar(select(func.count(Job.id)).where(Job.user_id == owner_id)) == 0


def test_gemini_job_extractor_validation_and_errors() -> None:
    extractor = TelegramJobExtractor(_build_settings(gemini_api_key=""))
    with pytest.raises(TelegramAiNotConfiguredError):
        extractor.extract_job("Hiring SDE")

    configured = TelegramJobExtractor(_build_settings())
    fake_json = (
        '{"is_job_posting": true, "title": "ML Engineer", "company_name": "Nova AI", '
        '"employment_type": "full_time", "workplace_type": "remote"}'
    )
    with patch("app.services.telegram.job_extractor.genai.Client") as mock_cls:
        mock_cls.return_value.models.generate_content.return_value = SimpleNamespace(text=fake_json)
        parsed = configured.extract_job("Nova AI is hiring a remote ML Engineer.")
        assert parsed.is_job_posting is True
        assert parsed.title == "ML Engineer"

    with patch("app.services.telegram.job_extractor.genai.Client") as mock_cls:
        mock_cls.return_value.models.generate_content.return_value = SimpleNamespace(text="{bad json")
        with pytest.raises(TelegramJobExtractionError):
            configured.extract_job("Hiring ML Engineer")


def test_telegram_status_endpoint_requires_auth_and_hides_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, _ = _make_sqlite_session_factory(tmp_path, monkeypatch)
    settings = _build_settings()
    app = create_app(settings)

    def _override_db():
        with factory() as db:
            yield db

    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = _override_db

    with TestClient(app) as client:
        # Unauthenticated request rejected.
        unauth = client.get("/api/v1/telegram/status")
        assert unauth.status_code == 401

        # Initialize owner and authenticate.
        init = client.post(
            "/api/v1/auth/initialize",
            json={"email": "owner@example.com", "password": "StrongPassword123!"},
        )
        assert init.status_code == 201

        resp = client.get("/api/v1/telegram/status")
        assert resp.status_code == 200
        body = resp.json()
        assert body["configured"] is True
        assert body["token_configured"] is True
        assert body["owner_configured"] is True
        assert body["mode"] == "long_polling"
        assert body["polling_running"] is False  # Never auto-starts in environment="test".
        assert body["telegram_jobs_count"] == 0

        raw_text = resp.text
        assert FAKE_TOKEN not in raw_text
        assert str(OWNER_TG_ID) not in raw_text
        assert "fake-gemini-key" not in raw_text

    app.dependency_overrides.clear()
