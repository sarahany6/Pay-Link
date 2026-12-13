import pytest

from app.modules.notifications.providers import FakeProvider, ProviderError


def test_fake_provider_records_sent_messages():
    provider = FakeProvider()
    provider.send("01000000000", "hello")
    assert provider.sent == [("01000000000", "hello")]


def test_provider_that_is_down_raises_error():
    provider = FakeProvider(is_down=True)
    with pytest.raises(ProviderError):
        provider.send("01000000000", "hello")
    assert provider.sent == []


def test_provider_can_come_back_up():
    provider = FakeProvider(is_down=True)
    provider.is_down = False
    provider.send("01000000000", "hello")
    assert len(provider.sent) == 1
    