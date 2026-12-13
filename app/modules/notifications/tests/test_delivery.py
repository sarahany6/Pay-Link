from app.modules.notifications.delivery import deliver
from app.modules.notifications.providers import FakeProvider, ProviderError


class FlakyProvider:
    """Fails the first failures calls, then works."""

    def __init__(self, failures):
        self.failures = failures
        self.calls = 0

    def send(self, recipient, message):
        self.calls += 1
        if self.calls <= self.failures:
            raise ProviderError("temporary failure")


def test_message_is_sent_on_first_attempt():
    result = deliver(FakeProvider(), "01000000000", "hello")
    assert (result.status, result.attempts) == ("Sent", 1)


def test_provider_down_gives_undelivered_after_three_attempts():
    result = deliver(FakeProvider(is_down=True), "01000000000", "hello")
    assert (result.status, result.attempts) == ("Undelivered", 3)


def test_success_on_third_attempt_is_sent():
    provider = FlakyProvider(failures=2)
    result = deliver(provider, "01000000000", "hello")
    assert (result.status, result.attempts) == ("Sent", 3)
    assert provider.calls == 3


def test_provider_failure_never_reaches_the_caller():
    deliver(FakeProvider(is_down=True), "01000000000", "hello")
