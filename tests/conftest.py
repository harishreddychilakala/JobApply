"""Shared pytest fixtures for JobPilot AI backend tests."""

from collections.abc import Generator

from fastapi.testclient import TestClient
import pytest

from app.core.config import Settings, get_settings
from app.database.session import db_manager
from app.main import create_app


@pytest.fixture
def test_settings() -> Settings:
    """Isolated settings with DATABASE_URL intentionally unset."""
    return Settings(
        _env_file=None,
        environment="test",
        database_url="",
        gemini_api_key="",
        secret_key="test-secret-key",
        frontend_url="http://localhost:5173",
        log_level="WARNING",
    )


@pytest.fixture
def client(test_settings: Settings) -> Generator[TestClient, None, None]:
    """FastAPI TestClient configured with isolated test settings."""
    app = create_app(test_settings)
    app.dependency_overrides[get_settings] = lambda: test_settings

    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.clear()
    db_manager.dispose()
