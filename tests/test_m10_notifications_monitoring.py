"""Comprehensive mocked tests for Milestone 10 Notifications, Monitoring & Hardening."""

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings, get_settings
from app.database.session import get_db
from app.main import create_app
from app.models.autonomous_application import ApplicationAttempt
from app.models.job import DiscoveryRun, Job
from app.models.notification import NotificationDelivery
from app.models.user import User
from app.services.notifications.notification_service import (
    create_notification,
    deliver_pending_telegram_notifications,
)
from app.services.telegram.telegram_client import TelegramApiError, TelegramAuthError

BACKEND_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def m10_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_m10.sqlite3"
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
        secret_key="test-secret-key-for-m10-suite-hs256-32bytes",
        frontend_url="http://localhost:5173",
        log_level="WARNING",
        telegram_bot_token="123456:AAFakeTokenForM10TestingOnly",
        telegram_owner_user_id="987654321",
        notification_max_retries=2,
    )

    yield engine, factory, settings, alembic_cfg
    engine.dispose()


class _StubTelegramClient:
    def __init__(self, behavior="ok"):
        self.behavior = behavior
        self.sent: list[tuple[int, str]] = []

    async def send_message(self, chat_id: int, text: str, **_kwargs) -> dict:
        if self.behavior == "auth_error":
            raise TelegramAuthError("Telegram rejected bot token 123456:AAFakeTokenForM10TestingOnly")
        if self.behavior == "temp_error":
            raise TelegramApiError("Temporary timeout")
        self.sent.append((chat_id, text))
        return {"message_id": len(self.sent)}


def test_m10_migration_tables_and_downgrade(m10_env) -> None:
    engine, _factory, _settings, alembic_cfg = m10_env
    tables = set(inspect(engine).get_table_names())
    for expected in (
        "notifications",
        "notification_preferences",
        "notification_deliveries",
        "worker_heartbeats",
    ):
        assert expected in tables

    command.downgrade(alembic_cfg, "0007_autonomous_applications")
    command.upgrade(alembic_cfg, "head")


def test_m10_production_config_validation() -> None:
    unsafe = Settings(
        _env_file=None,
        environment="production",
        database_url="",
        secret_key="short",
        debug=True,
        cookie_secure=False,
        frontend_url="http://localhost:5173",
    )
    with pytest.raises(ValueError) as exc:
        unsafe.validate_production_readiness()
    msg = str(exc.value)
    assert "DATABASE_URL" in msg
    assert "SECRET_KEY" in msg
    assert "DEBUG" in msg
    assert "COOKIE_SECURE" in msg
    assert "FRONTEND_URL" in msg

    safe = Settings(
        _env_file=None,
        environment="production",
        database_url="postgresql://u:p@db.example.com/app?sslmode=require",
        secret_key="a" * 40,
        debug=False,
        cookie_secure=True,
        frontend_url="https://jobpilot.example.com",
    )
    safe.validate_production_readiness()
    app = create_app(safe)
    assert app.docs_url is None


def test_m10_notifications_preferences_dedup_and_telegram_delivery(m10_env) -> None:
    _engine, factory, settings, _cfg = m10_env
    with factory() as db:
        owner = User(email="owner@example.com", password_hash="hashed", is_active=True)
        db.add(owner)
        db.commit()
        db.refresh(owner)

        # 1. Create notification + duplicate suppression.
        n1 = create_notification(
            db,
            owner.id,
            settings,
            event_type="high_quality_match",
            title="Great Match Found",
            message="92% match at Acme",
            severity="success",
            dedup_key="match:job-1",
            match_score=92.0,
            safe_telegram_link="https://careers.acme.example/1",
        )
        n_dup = create_notification(
            db,
            owner.id,
            settings,
            event_type="high_quality_match",
            title="Duplicate Match",
            message="Should not duplicate",
            severity="success",
            dedup_key="match:job-1",
            match_score=92.0,
        )
        assert n1 is not None and n_dup is not None
        assert n1.id == n_dup.id

        # 2. Match below min_match_score_alert (75.0) is suppressed by preference.
        n_low = create_notification(
            db,
            owner.id,
            settings,
            event_type="new_matching_job",
            title="Low match",
            message="Below threshold",
            match_score=40.0,
        )
        assert n_low is None

        # 3. Telegram delivery succeeds.
        stub_ok = _StubTelegramClient("ok")
        stats = asyncio.run(deliver_pending_telegram_notifications(db, settings, telegram_client=stub_ok))
        assert stats["sent"] == 1
        assert len(stub_ok.sent) == 1
        assert stub_ok.sent[0][0] == 987654321
        assert "Great Match Found" in stub_ok.sent[0][1]

        # 4. Unconfigured Telegram still persists in-app and marks telegram delivery skipped.
        no_tg_settings = settings.model_copy(update={"telegram_bot_token": ""})
        n_notg = create_notification(
            db,
            owner.id,
            no_tg_settings,
            event_type="application_manual_action_required",
            title="Manual action needed",
            message="Open portal to complete.",
            severity="warning",
        )
        assert n_notg is not None
        deliveries = list(
            db.scalars(
                select(NotificationDelivery).where(NotificationDelivery.notification_id == n_notg.id)
            ).all()
        )
        by_ch = {d.channel: d.status for d in deliveries}
        assert by_ch["in_app"] == "sent"
        assert by_ch["telegram"] == "skipped"

        # 5. Transient Telegram error retries up to max_attempts=2 then marks failed.
        n_retry = create_notification(
            db,
            owner.id,
            settings,
            event_type="job_discovery_failed",
            title="Discovery error",
            message="Provider timeout",
            severity="error",
        )
        assert n_retry is not None
        stub_fail = _StubTelegramClient("temp_error")
        s1 = asyncio.run(deliver_pending_telegram_notifications(db, settings, telegram_client=stub_fail))
        assert s1["retried"] == 1
        d_row = db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.notification_id == n_retry.id,
                NotificationDelivery.channel == "telegram",
            )
        )
        assert d_row.status == "pending"
        # Move retry timestamp to past and hit final failure.
        d_row.next_retry_at = datetime.now(timezone.utc) - timedelta(seconds=5)
        db.commit()
        s2 = asyncio.run(deliver_pending_telegram_notifications(db, settings, telegram_client=stub_fail))
        assert s2["failed"] == 1
        db.refresh(d_row)
        assert d_row.status == "failed"


def test_m10_api_endpoints_monitoring_stuck_detection_and_security_headers(m10_env) -> None:
    _engine, factory, settings, _cfg = m10_env
    app = create_app(settings)

    def _override_db():
        with factory() as db:
            yield db

    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = _override_db

    with TestClient(app) as client:
        # Public health check still works and includes hardened headers.
        pub_h = client.get("/api/v1/health")
        assert pub_h.status_code == 200
        assert pub_h.headers.get("X-Content-Type-Options") == "nosniff"
        assert pub_h.headers.get("X-Frame-Options") == "DENY"

        # Monitoring & notifications require authentication.
        assert client.get("/api/v1/monitoring/overview").status_code == 401
        assert client.get("/api/v1/notifications").status_code == 401

        assert (
            client.post(
                "/api/v1/auth/initialize",
                json={"email": "owner@example.com", "password": "StrongPassword123!"},
            ).status_code
            == 201
        )
        csrf = client.cookies.get(settings.csrf_cookie_name) or ""
        headers = {settings.csrf_header_name: csrf}

        # Seed stuck discovery run, stuck attempt, and notification.
        with factory() as db:
            owner = db.scalar(select(User).limit(1))
            old_ts = datetime.now(timezone.utc) - timedelta(hours=2)
            db.add(
                DiscoveryRun(
                    user_id=owner.id,
                    trigger_type="manual",
                    status="running",
                    started_at=old_ts,
                    provider_results=[{"source": "adzuna", "status": "failed", "error": "HTTP 503"}],
                )
            )
            job = Job(
                user_id=owner.id,
                source="greenhouse",
                source_job_id="99",
                title="SWE",
                company_name="Acme",
                dedup_key=uuid4().hex + uuid4().hex,
                is_active=True,
            )
            db.add(job)
            db.flush()
            db.add(
                ApplicationAttempt(
                    user_id=owner.id,
                    job_id=job.id,
                    provider="greenhouse",
                    state="submitting",
                    idempotency_key="jp-stuck-1",
                    requires_status_verification=True,
                    updated_at=old_ts,
                )
            )
            db.commit()
            create_notification(
                db,
                owner.id,
                settings,
                event_type="application_status_verification_required",
                title="Verify status",
                message="Uncertain timeout detected.",
                severity="warning",
            )

        # Notification Center APIs.
        assert client.get("/api/v1/notifications/unread-count").json()["unread_count"] == 1
        list_resp = client.get("/api/v1/notifications").json()
        assert list_resp["total"] == 1
        nid = list_resp["items"][0]["id"]
        assert client.post(f"/api/v1/notifications/{nid}/read", headers=headers).json()["is_read"] is True
        assert client.get("/api/v1/notifications/unread-count").json()["unread_count"] == 0
        assert client.post("/api/v1/notifications/read-all", headers=headers).status_code == 200

        # Monitoring overview detects stuck executions, never exposes secrets, and marks disabled workers accurately.
        ov_resp = client.get("/api/v1/monitoring/overview")
        assert ov_resp.status_code == 200
        raw_text = ov_resp.text
        assert "AAFakeTokenForM10TestingOnly" not in raw_text
        assert settings.secret_key not in raw_text

        ov = ov_resp.json()
        assert ov["overall_status"] in {"degraded", "unavailable"}
        assert ov["discovery"]["stuck_runs"] == 1
        assert ov["applications"]["stuck_attempts"] == 1
        assert ov["applications"]["uncertain_timeout_count"] == 1
        assert ov["applications"]["submitted_count"] == 0  # Submitting != submitted!

        workers = {w["worker_name"]: w for w in ov["workers"]}
        assert workers["discovery_scheduler"]["status"] == "disabled"
        assert workers["autonomous_engine"]["status"] == "disabled"

    app.dependency_overrides.clear()
