"""Notification providers: the interface and the fake used in tests."""

from app.modules.notifications.providers.base import (
    NotificationProvider,
    ProviderError,
)
from app.modules.notifications.providers.fake import FakeProvider

__all__ = [
    "FakeProvider",
    "NotificationProvider",
    "ProviderError",
]
