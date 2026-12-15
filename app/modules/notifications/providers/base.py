"""The provider interface: any SMS or push sender must look like this."""

from typing import Protocol


class ProviderError(Exception):
    """The provider could not send the message (for example it is down)."""


class NotificationProvider(Protocol):
    def send(self, recipient: str, message: str) -> None:
        """Send one message. Raise ProviderError when it cannot be sent."""
