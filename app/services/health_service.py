"""Service layer for application and database health checks."""

from datetime import datetime, timezone

from app.core.config import Settings
from app.database.session import DatabaseManager
from app.schemas.health import DatabaseHealthResponse, HealthResponse


def get_api_health(settings: Settings) -> HealthResponse:
    """Build the API liveness response."""
    return HealthResponse(
        status="healthy",
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
        timestamp=datetime.now(timezone.utc),
        database_configured=settings.is_database_configured,
    )


def get_database_health(
    settings: Settings,
    manager: DatabaseManager,
) -> DatabaseHealthResponse:
    """Execute a live database probe and map it to the API response schema."""
    result = manager.check_health(settings)
    return DatabaseHealthResponse(
        status=result.status,
        configured=result.configured,
        connected=result.connected,
        driver=result.driver,
        message=result.message,
        latency_ms=result.latency_ms,
        error_type=result.error_type,
        checked_at=datetime.now(timezone.utc),
    )
