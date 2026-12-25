"""FastAPI application entrypoint for JobPilot AI."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import logging
import time
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.router import api_router
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.database.session import db_manager
from app.services.agent_orchestrator.workflow_recovery import recover_interrupted_workflows
from app.services.job_discovery.scheduler import DiscoveryScheduler
from app.services.notifications.notification_worker import NotificationDeliveryWorker
from app.services.telegram.polling_worker import TelegramPollingWorker

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage startup and shutdown resources cleanly."""
    settings: Settings = app.state.settings
    app.state.started_at = datetime.now(timezone.utc)
    logger.info(
        "Starting JobPilot AI backend.",
        extra={
            "event": "app.startup",
            "version": settings.app_version,
            "environment": settings.environment,
            "database_configured": settings.is_database_configured,
        },
    )
    db_manager.configure(settings)
    if settings.is_database_configured and settings.environment != "test" and db_manager.session_factory is not None:
        try:
            with db_manager.session_factory() as rec_db:
                recover_interrupted_workflows(rec_db)
        except Exception:
            logger.warning("Startup workflow recovery skipped.", extra={"event": "agent.recovery_skipped"})
    scheduler = DiscoveryScheduler(settings)
    telegram_worker = TelegramPollingWorker(settings)
    notification_worker = NotificationDeliveryWorker(settings)
    app.state.telegram_worker = telegram_worker
    app.state.notification_worker = notification_worker
    await scheduler.start()
    await telegram_worker.start()
    await notification_worker.start()
    yield
    await notification_worker.stop()
    await telegram_worker.stop()
    await scheduler.stop()
    db_manager.dispose()
    logger.info("Shutting down JobPilot AI backend.", extra={"event": "app.shutdown"})


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure a FastAPI application instance."""
    active_settings = settings or get_settings()
    active_settings.validate_production_readiness()
    configure_logging(active_settings.log_level)

    is_prod = active_settings.environment == "production"
    app = FastAPI(
        title=active_settings.app_name,
        version=active_settings.app_version,
        description="Personal AI-powered autonomous job discovery and application assistant API.",
        debug=False if is_prod else active_settings.debug,
        docs_url=None if is_prod else "/docs",
        redoc_url=None if is_prod else "/redoc",
        lifespan=lifespan,
    )
    app.state.settings = active_settings
    app.state.started_at = datetime.now(timezone.utc)

    if active_settings.trusted_host_list:
        app.add_middleware(
            TrustedHostMiddleware,
            allowed_hosts=active_settings.trusted_host_list,
        )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=active_settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def security_and_logging_middleware(request: Request, call_next) -> Response:
        request_id = request.headers.get("X-Request-ID") or uuid4().hex[:12]
        started_at = time.perf_counter()
        response = await call_next(request)
        duration_ms = round((time.perf_counter() - started_at) * 1000, 2)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        logger.info(
            "HTTP request completed.",
            extra={
                "event": "http.request",
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
                "duration_ms": duration_ms,
            },
        )
        return response

    app.include_router(api_router, prefix=active_settings.api_v1_prefix)

    @app.get("/", tags=["Root"], summary="Service metadata")
    def read_root() -> dict[str, str]:
        return {
            "service": active_settings.app_name,
            "version": active_settings.app_version,
            "docs": "disabled" if is_prod else "/docs",
            "health": f"{active_settings.api_v1_prefix}/health",
        }

    return app


app = create_app()
