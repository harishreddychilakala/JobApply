"""SQLAlchemy engine, session factory, and Neon PostgreSQL health checks."""

from collections.abc import Generator
from dataclasses import dataclass
import logging
import time
from typing import Literal

from fastapi import HTTPException, status
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

DRIVER_NAME = "postgresql+psycopg"

DatabaseHealthStatus = Literal["healthy", "not_configured", "unhealthy"]


@dataclass(frozen=True)
class DatabaseCheckResult:
    """Structured outcome of a live database connectivity probe."""

    status: DatabaseHealthStatus
    configured: bool
    connected: bool
    driver: str | None
    message: str
    latency_ms: float | None = None
    error_type: str | None = None


def normalize_database_url(raw_url: str) -> str:
    """Normalize PostgreSQL URLs to use the psycopg v3 SQLAlchemy driver."""
    cleaned = raw_url.strip()
    if not cleaned:
        return ""
    if cleaned.startswith("postgres://"):
        return cleaned.replace("postgres://", f"{DRIVER_NAME}://", 1)
    if cleaned.startswith("postgresql://"):
        return cleaned.replace("postgresql://", f"{DRIVER_NAME}://", 1)
    return cleaned


def _extract_driver_name(url: str) -> str | None:
    try:
        return make_url(url).drivername
    except (ArgumentError, ValueError):
        return None


class DatabaseManager:
    """Manages SQLAlchemy engine and session lifecycle safely."""

    def __init__(self) -> None:
        self._engine: Engine | None = None
        self._session_factory: sessionmaker[Session] | None = None
        self._configured_url: str = ""
        self._init_error_type: str | None = None

    def _reset(self) -> None:
        if self._engine is not None:
            self._engine.dispose()
        self._engine = None
        self._session_factory = None
        self._configured_url = ""
        self._init_error_type = None

    def configure(self, settings: Settings | None = None) -> None:
        """Initialize or re-initialize the SQLAlchemy engine from settings."""
        active_settings = settings or get_settings()
        normalized_url = normalize_database_url(active_settings.database_url)

        if normalized_url == self._configured_url and (
            self._engine is not None or self._init_error_type is not None or not normalized_url
        ):
            return

        self._reset()
        self._configured_url = normalized_url

        if not normalized_url:
            logger.info(
                "Database URL is not configured; application starting without database engine.",
                extra={"event": "database.unconfigured"},
            )
            return

        try:
            engine = create_engine(
                normalized_url,
                pool_pre_ping=True,
                pool_recycle=300,
                pool_size=active_settings.db_pool_size,
                max_overflow=active_settings.db_max_overflow,
                connect_args=(
                    {"connect_timeout": 5, "prepare_threshold": None}
                    if normalized_url.startswith("postgresql+psycopg")
                    else ({"connect_timeout": 5} if normalized_url.startswith("postgresql") else {})
                ),
            )
            self._engine = engine
            self._session_factory = sessionmaker(
                bind=engine,
                autoflush=False,
                autocommit=False,
                expire_on_commit=False,
            )
            logger.info(
                "Database engine initialized.",
                extra={
                    "event": "database.engine_initialized",
                    "driver": _extract_driver_name(normalized_url),
                },
            )
        except (ArgumentError, SQLAlchemyError, ModuleNotFoundError, ValueError) as exc:
            self._init_error_type = type(exc).__name__
            logger.warning(
                "Failed to initialize database engine from DATABASE_URL.",
                extra={
                    "event": "database.engine_init_failed",
                    "error_type": self._init_error_type,
                },
            )

    @property
    def engine(self) -> Engine | None:
        return self._engine

    @property
    def session_factory(self) -> sessionmaker[Session] | None:
        return self._session_factory

    def dispose(self) -> None:
        """Dispose active database connections on shutdown."""
        if self._engine is not None:
            logger.info("Disposing database engine.", extra={"event": "database.engine_disposed"})
        self._reset()

    def check_health(self, settings: Settings | None = None) -> DatabaseCheckResult:
        """Perform a real database connectivity check without exposing credentials."""
        active_settings = settings or get_settings()
        if not active_settings.is_database_configured:
            return DatabaseCheckResult(
                status="not_configured",
                configured=False,
                connected=False,
                driver=DRIVER_NAME,
                message="DATABASE_URL is not configured. Add it to backend/.env to connect Neon PostgreSQL.",
            )

        self.configure(active_settings)
        driver = _extract_driver_name(self._configured_url) or DRIVER_NAME

        if self._engine is None:
            return DatabaseCheckResult(
                status="unhealthy",
                configured=True,
                connected=False,
                driver=driver,
                message="Database engine could not be initialized from DATABASE_URL.",
                error_type=self._init_error_type or "EngineInitializationError",
            )

        started_at = time.perf_counter()
        try:
            with self._engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            latency_ms = round((time.perf_counter() - started_at) * 1000, 2)
            logger.info(
                "Database health check succeeded.",
                extra={
                    "event": "database.health_ok",
                    "driver": driver,
                    "latency_ms": latency_ms,
                },
            )
            return DatabaseCheckResult(
                status="healthy",
                configured=True,
                connected=True,
                driver=driver,
                message="Database connection is healthy.",
                latency_ms=latency_ms,
            )
        except (SQLAlchemyError, OSError) as exc:
            latency_ms = round((time.perf_counter() - started_at) * 1000, 2)
            error_type = type(exc).__name__
            logger.warning(
                "Database health check failed.",
                extra={
                    "event": "database.health_failed",
                    "driver": driver,
                    "latency_ms": latency_ms,
                    "error_type": error_type,
                },
            )
            return DatabaseCheckResult(
                status="unhealthy",
                configured=True,
                connected=False,
                driver=driver,
                message="Unable to connect to the configured database.",
                latency_ms=latency_ms,
                error_type=error_type,
            )


db_manager = DatabaseManager()


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a SQLAlchemy session when database is configured."""
    settings = get_settings()
    if not settings.is_database_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database is not configured. Set DATABASE_URL in backend/.env.",
        )

    db_manager.configure(settings)
    if db_manager.session_factory is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database engine could not be initialized. Verify DATABASE_URL configuration.",
        )

    session = db_manager.session_factory()
    try:
        yield session
    finally:
        session.close()
