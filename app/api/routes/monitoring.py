"""Authenticated operational monitoring endpoints (Milestone 10)."""

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.core.config import Settings, get_settings
from app.database.session import get_db
from app.models.user import User
from app.services.monitoring.monitoring_service import (
    get_applications_monitoring,
    get_backend_health_report,
    get_discovery_monitoring,
    get_notification_delivery_monitoring,
    get_workers_report,
)

router = APIRouter(prefix="/monitoring", tags=["Monitoring"])


@router.get("/health")
def monitoring_health(
    request: Request,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    started_at = getattr(request.app.state, "started_at", None)
    return get_backend_health_report(db, settings, started_at)


@router.get("/workers")
def monitoring_workers(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    workers = get_workers_report(
        db,
        settings,
        current_user.id,
        telegram_worker=getattr(request.app.state, "telegram_worker", None),
        notification_worker=getattr(request.app.state, "notification_worker", None),
    )
    return {"workers": workers}


@router.get("/discovery")
def monitoring_discovery(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    return get_discovery_monitoring(db, settings, current_user.id)


@router.get("/applications")
def monitoring_applications(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    return get_applications_monitoring(db, current_user.id, settings)


@router.get("/notifications/delivery")
def monitoring_notification_delivery(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    return get_notification_delivery_monitoring(db, settings, current_user.id)


@router.get("/overview")
def monitoring_overview(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    started_at = getattr(request.app.state, "started_at", None)
    health = get_backend_health_report(db, settings, started_at)
    workers = get_workers_report(
        db,
        settings,
        current_user.id,
        telegram_worker=getattr(request.app.state, "telegram_worker", None),
        notification_worker=getattr(request.app.state, "notification_worker", None),
    )
    discovery = get_discovery_monitoring(db, settings, current_user.id)
    applications = get_applications_monitoring(db, current_user.id, settings)
    delivery = get_notification_delivery_monitoring(db, settings, current_user.id)

    has_unavailable = health["status"] == "unavailable" or any(w["status"] == "unavailable" for w in workers)
    has_degraded = (
        health["status"] == "degraded"
        or any(w["status"] == "degraded" for w in workers)
        or discovery["stuck_runs"] > 0
        or applications["stuck_attempts"] > 0
        or delivery["stuck_pending_count"] > 0
    )
    overall = "unavailable" if has_unavailable else ("degraded" if has_degraded else "healthy")

    return {
        "overall_status": overall,
        "health": health,
        "workers": workers,
        "discovery": discovery,
        "applications": applications,
        "notification_delivery": delivery,
    }
