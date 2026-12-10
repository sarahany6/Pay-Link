"""Notifications module: customer notifications and their delivery status.

Public interface for now: the models. Observers, providers and templates will
be added here later and exposed through this file.
"""

from app.modules.notifications.models import Notification

__all__ = [
    "Notification",
]
