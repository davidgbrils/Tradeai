"""In-app notification queue with severity levels and acknowledgment state."""

from __future__ import annotations

import threading
from collections import deque
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4

from pydantic import Field

from nexus.schemas.common import NexusSchema, utc_now


class NotificationSeverity(StrEnum):
    INFO = "INFO"
    SUCCESS = "SUCCESS"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


class NotificationItem(NexusSchema):
    notification_id: str = Field(default_factory=lambda: str(uuid4()))
    severity: NotificationSeverity = NotificationSeverity.INFO
    category: str = "system"
    title: str
    message: str
    source: str = "nexus"
    read: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)


class NotificationCenter:
    """Thread-safe bounded in-app notification buffer."""

    def __init__(self, max_items: int = 500) -> None:
        self._items: deque[NotificationItem] = deque(maxlen=max(10, max_items))
        self._lock = threading.Lock()

    def push(
        self,
        title: str,
        message: str,
        *,
        severity: NotificationSeverity = NotificationSeverity.INFO,
        category: str = "system",
        source: str = "nexus",
        metadata: dict[str, Any] | None = None,
    ) -> NotificationItem:
        item = NotificationItem(
            severity=severity,
            category=category,
            title=title,
            message=message,
            source=source,
            metadata=metadata or {},
        )
        with self._lock:
            self._items.appendleft(item)
        return item

    def list_notifications(
        self,
        *,
        unread_only: bool = False,
        severity: NotificationSeverity | None = None,
        limit: int = 100,
    ) -> list[NotificationItem]:
        with self._lock:
            items = list(self._items)
        if unread_only:
            items = [item for item in items if not item.read]
        if severity is not None:
            items = [item for item in items if item.severity == severity]
        return items[: max(0, limit)]

    def mark_read(self, notification_id: str) -> bool:
        with self._lock:
            for idx, item in enumerate(self._items):
                if item.notification_id == notification_id:
                    self._items[idx] = item.model_copy(update={"read": True})
                    return True
        return False

    def mark_all_read(self) -> int:
        updated = 0
        with self._lock:
            for idx, item in enumerate(self._items):
                if not item.read:
                    self._items[idx] = item.model_copy(update={"read": True})
                    updated += 1
        return updated

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def unread_count(self) -> int:
        with self._lock:
            return sum(1 for item in self._items if not item.read)


_default_notifications: NotificationCenter | None = None


def get_notification_center() -> NotificationCenter:
    global _default_notifications
    if _default_notifications is None:
        _default_notifications = NotificationCenter()
    return _default_notifications
