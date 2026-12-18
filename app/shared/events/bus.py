"""Where events are published: Redis Streams in the app, memory in tests."""

import os
from collections.abc import Callable
from functools import cache
from typing import Protocol

from redis import Redis
from redis.backoff import NoBackoff
from redis.retry import Retry

from app.shared.events.events import DomainEvent

# A publish runs inside a customer's request, so a dead broker must fail fast.
TIMEOUT_SECONDS = 2


class EventBus(Protocol):
    def publish(self, event: DomainEvent) -> None: ...


class InMemoryEventBus:
    """Delivers at once, in the same process."""

    def __init__(self) -> None:
        self.published: list[DomainEvent] = []
        self._subscribers: list[Callable[[DomainEvent], None]] = []

    def subscribe(self, subscriber: Callable[[DomainEvent], None]) -> None:
        self._subscribers.append(subscriber)

    def publish(self, event: DomainEvent) -> None:
        self.published.append(event)
        for subscriber in self._subscribers:
            subscriber(event)


class RedisEventBus:
    def __init__(self, client: Redis) -> None:
        self._client = client

    def publish(self, event: DomainEvent) -> None:
        self._client.xadd(event.stream, {"event": event.to_json()})


def redis_client(url: str) -> Redis:
    return Redis.from_url(
        url,
        decode_responses=True,
        socket_connect_timeout=TIMEOUT_SECONDS,
        socket_timeout=TIMEOUT_SECONDS,
        retry=Retry(NoBackoff(), 0),
    )


@cache
def event_bus_from_env() -> EventBus | None:
    """The Redis bus named by REDIS_URL, or None when no broker is configured."""
    url = os.getenv("REDIS_URL")
    return RedisEventBus(redis_client(url)) if url else None
