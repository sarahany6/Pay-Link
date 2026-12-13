"""Notifications models.

Importing this package registers the table on the shared Base.metadata.
"""

from app.modules.notifications.models.notification import Notification

__all__ = [
    "Notification",
]
