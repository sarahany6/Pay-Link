"""A fake provider for tests and local runs. It can be switched off on purpose."""

from app.modules.notifications.providers.base import ProviderError


class FakeProvider:
    def __init__(self, is_down: bool = False) -> None:
        self.is_down = is_down
        self.sent: list[tuple[str, str]] = []

    def send(self, recipient: str, message: str) -> None:
        if self.is_down:
            raise ProviderError("provider is down")
        self.sent.append((recipient, message))
