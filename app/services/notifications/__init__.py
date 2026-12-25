"""Centralized Notifications package (Milestone 10)."""

from app.services.notifications.notification_service import (
    EVENT_CATEGORY_MAP,
    create_notification,
    deliver_pending_telegram_notifications,
    get_or_create_notification_preferences,
    get_unread_count,
    is_event_enabled,
    mark_all_notifications_read,
    mark_notification_read,
)
from app.services.notifications.notification_worker import NotificationDeliveryWorker

__all__ = [
    "EVENT_CATEGORY_MAP",
    "NotificationDeliveryWorker",
    "create_notification",
    "deliver_pending_telegram_notifications",
    "get_or_create_notification_preferences",
    "get_unread_count",
    "is_event_enabled",
    "mark_all_notifications_read",
    "mark_notification_read",
]
