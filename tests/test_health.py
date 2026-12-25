"""Tests for API and database health-check endpoints."""

from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.database.session import DatabaseCheckResult, db_manager, normalize_database_url
from app.main import create_app


def test_root_endpoint_returns_service_metadata(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    payload = response.json()
    assert payload["service"] == "JobPilot AI API"
    assert payload["health"] == "/api/v1/health"
    assert payload["docs"] == "/docs"


def test_api_health_endpoint_returns_healthy(client: TestClient) -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert "X-Request-ID" in response.headers
    payload = response.json()
    assert payload["status"] == "healthy"
    assert payload["service"] == "JobPilot AI API"
    assert payload["environment"] == "test"
    assert payload["database_configured"] is False
    assert "timestamp" in payload


def test_database_health_reports_not_configured_when_url_missing(client: TestClient) -> None:
    response = client.get("/api/v1/health/database")
    assert response.status_code == 503
    payload = response.json()
    assert payload["status"] == "not_configured"
    assert payload["configured"] is False
    assert payload["connected"] is False
    assert payload["driver"] == "postgresql+psycopg"
    assert "DATABASE_URL" in payload["message"]
    assert payload["latency_ms"] is None
    assert "checked_at" in payload


def test_database_health_handles_invalid_url_gracefully() -> None:
    invalid_settings = Settings(
        _env_file=None,
        environment="test",
        database_url="not-a-valid-database-url",
        frontend_url="http://localhost:5173",
        log_level="WARNING",
    )
    app = create_app(invalid_settings)
    app.dependency_overrides[get_settings] = lambda: invalid_settings

    try:
        with TestClient(app) as test_client:
            response = test_client.get("/api/v1/health/database")
            assert response.status_code == 503
            payload = response.json()
            assert payload["status"] == "unhealthy"
            assert payload["configured"] is True
            assert payload["connected"] is False
            assert payload["error_type"] is not None
            assert "not-a-valid-database-url" not in payload["message"]
    finally:
        app.dependency_overrides.clear()
        db_manager.dispose()


def test_database_health_returns_200_when_probe_succeeds(monkeypatch) -> None:
    configured_settings = Settings(
        _env_file=None,
        environment="test",
        database_url="postgresql://user:pass@localhost:5432/testdb",
        frontend_url="http://localhost:5173",
        log_level="WARNING",
    )

    def fake_check_health(_settings: Settings | None = None) -> DatabaseCheckResult:
        return DatabaseCheckResult(
            status="healthy",
            configured=True,
            connected=True,
            driver="postgresql+psycopg",
            message="Database connection is healthy.",
            latency_ms=12.4,
        )

    monkeypatch.setattr(db_manager, "check_health", fake_check_health)
    app = create_app(configured_settings)
    app.dependency_overrides[get_settings] = lambda: configured_settings

    try:
        with TestClient(app) as test_client:
            response = test_client.get("/api/v1/health/database")
            assert response.status_code == 200
            payload = response.json()
            assert payload["status"] == "healthy"
            assert payload["configured"] is True
            assert payload["connected"] is True
            assert payload["latency_ms"] == 12.4
    finally:
        app.dependency_overrides.clear()
        db_manager.dispose()


def test_cors_allows_configured_frontend_origin(client: TestClient) -> None:
    response = client.options(
        "/api/v1/health",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == "http://localhost:5173"


def test_normalize_database_url_selects_psycopg_driver() -> None:
    assert (
        normalize_database_url("postgres://user:pass@ep-demo.neon.tech/neondb?sslmode=require")
        == "postgresql+psycopg://user:pass@ep-demo.neon.tech/neondb?sslmode=require"
    )
    assert (
        normalize_database_url("postgresql://user:pass@ep-demo.neon.tech/neondb?sslmode=require")
        == "postgresql+psycopg://user:pass@ep-demo.neon.tech/neondb?sslmode=require"
    )
    assert normalize_database_url("") == ""
