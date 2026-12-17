"""Idempotent consumers against PostgreSQL and a real Redis stream."""

import os
import uuid
from decimal import Decimal

import pytest
from redis import Redis
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.modules.payment_processing.tests.conftest import engine, reset  # noqa: F401
from app.shared.events import PaymentCompleted
from app.shared.events.bus import RedisEventBus
from app.shared.events.consumer import RedisStreamConsumer
from app.shared.events.idempotency import ProcessedEvent, process_once

EVENT = PaymentCompleted(1, "PL-1", 2, Decimal("350.00"))


@pytest.fixture
def factory(engine):  # noqa: F811
    reset(engine)
    yield sessionmaker(engine, autoflush=False, expire_on_commit=False)
    reset(engine)


def processed(engine):  # noqa: F811
    with Session(engine) as s:
        return s.scalar(select(func.count()).select_from(ProcessedEvent))


def test_the_same_event_is_handled_once_per_consumer(engine, factory):  # noqa: F811
    seen = []

    def handler(session, event):
        seen.append(event)

    assert process_once(factory, "notifications", EVENT, handler) is True
    assert process_once(factory, "notifications", EVENT, handler) is False
    assert process_once(factory, "audit", EVENT, handler) is True
    assert len(seen) == 2


def test_a_failed_handler_leaves_the_event_unprocessed(engine, factory):  # noqa: F811
    def broken(session, event):
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        process_once(factory, "notifications", EVENT, broken)
    assert processed(engine) == 0


@pytest.fixture
def broker():
    url = os.getenv("TEST_REDIS_URL")
    if not url:
        pytest.skip("TEST_REDIS_URL is not set")
    client = Redis.from_url(url, decode_responses=True)
    stream = f"test.{uuid.uuid4()}"
    yield client, stream
    client.delete(stream, f"{stream}.dead")


def consumer(client, stream, factory, handler, **options):
    built = RedisStreamConsumer(
        client,
        stream=stream,
        group="g",
        handler=handler,
        session_factory=factory,
        min_idle_ms=0,
        **options,
    )
    built.ensure_group()
    built.ensure_group()  # a restart must not fail
    return built


def publish(client, stream, event):
    client.xadd(stream, {"event": event.to_json()})


def test_a_duplicate_message_is_handled_once_and_acknowledged(broker, factory):
    client, stream = broker
    seen = []
    worker = consumer(client, stream, factory, lambda s, e: seen.append(e))
    publish(client, stream, EVENT)
    publish(client, stream, EVENT)

    worker.poll_once()

    assert seen == [EVENT]
    assert client.xpending(stream, "g")["pending"] == 0


def test_a_failed_message_is_delivered_again(broker, factory):
    client, stream = broker
    calls = []

    def fails_first(session, event):
        calls.append(event)
        if len(calls) == 1:
            raise RuntimeError("temporary")

    worker = consumer(client, stream, factory, fails_first)
    publish(client, stream, EVENT)

    worker.poll_once()
    worker.poll_once()

    assert len(calls) == 2
    assert client.xpending(stream, "g")["pending"] == 0


def test_a_message_that_always_fails_goes_to_the_dead_stream(broker, factory):
    client, stream = broker

    def broken(session, event):
        raise RuntimeError("always")

    worker = consumer(client, stream, factory, broken, max_deliveries=3)
    publish(client, stream, EVENT)
    client.xadd(stream, {"event": "not json"})

    for _ in range(4):
        worker.poll_once()

    assert client.xlen(f"{stream}.dead") == 2
    assert client.xpending(stream, "g")["pending"] == 0


def test_the_publisher_and_the_consumer_agree(broker, factory):
    client, _ = broker
    event = PaymentCompleted(9, f"PL-{uuid.uuid4().hex}", 2, Decimal("10.00"))
    seen = []
    worker = consumer(client, event.stream, factory, lambda s, e: seen.append(e))
    try:
        RedisEventBus(client).publish(event)
        worker.poll_once(count=100)
        assert event in seen
    finally:
        client.delete(event.stream)
