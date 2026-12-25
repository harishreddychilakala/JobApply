"""Health-check routes for API liveness and database readiness."""

from fastapi import APIRouter, Depends, Response, status

from app.core.config import Settings, get_settings
from app.database.session import db_manager
from app.schemas.health import DatabaseHealthResponse, HealthResponse
from app.services.health_service import get_api_health, get_database_health

router = APIRouter(prefix="/health", tags=["Health"])


@router.get(
    "",
    response_model=HealthResponse,
    status_code=status.HTTP_200_OK,
    summary="API health check",
    description="Returns basic liveness status for the JobPilot AI backend API.",
)
def read_health(settings: Settings = Depends(get_settings)) -> HealthResponse:
    return get_api_health(settings)


@router.get(
    "/database",
    response_model=DatabaseHealthResponse,
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": DatabaseHealthResponse,
            "description": "Database is not configured or cannot be reached.",
        }
    },
    summary="Database health check",
    description="Checks real connectivity to the configured Neon PostgreSQL database.",
)
def read_database_health(
    response: Response,
    settings: Settings = Depends(get_settings),
) -> DatabaseHealthResponse:
    result = get_database_health(settings, db_manager)
    if result.status != "healthy":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return result
