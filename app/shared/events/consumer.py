"""Read one Redis stream as a consumer group, with at-least-once delivery.

A message is acknowledged only after it was handled. A failed one stays pending
and is claimed again after min_idle_ms; after max_deliveries it is moved to
"<stream>.dead" so it cannot block the consumer for ever.
"""

import logging
import threading
from collections.abc import Callable

from redis import Redis
from redis.exceptions import RedisError, ResponseError
from sqlalchemy.orm import Session

from app.shared.events.events import event_from_json
from app.shared.events.idempotency import Handler, process_once

logger = logging.getLogger(__name__)


class RedisStreamConsumer:
    def __init__(
        self,
        client: Redis,
        *,
        stream: str,
        group: str,
        handler: Handler,
        session_factory: Callable[[], Session],
        name: str = "worker-1",
        min_idle_ms: int = 30_000,
        max_deliveries: int = 5,
    ) -> None:
        self._client = client
        self._stream = stream
        self._group = group
        self._handler = handler
        self._session_factory = session_factory
        self._name = name
        self._min_idle_ms = min_idle_ms
        self._max_deliveries = max_deliveries

    def ensure_group(self) -> None:
        """Create the group (and the stream) once; it starts at the oldest message."""
        try:
            self._client.xgroup_create(self._stream, self._group, id="0", mkstream=True)
        except ResponseError as error:
            if "BUSYGROUP" not in str(error):
                raise

    def poll_once(self, *, block_ms: int | None = None, count: int = 10) -> None:
        """Retry what is pending and old enough, then read new messages."""
        claimed = self._client.xautoclaim(
            self._stream,
            self._group,
            self._name,
            min_idle_time=self._min_idle_ms,
            start_id="0-0",
            count=count,
        )[1]
        for message_id, data in claimed:
            self._handle(message_id, data)
        reply = self._client.xreadgroup(
            self._group, self._name, {self._stream: ">"}, count=count, block=block_ms
        )
        # RESP2 gives [[stream, messages]], RESP3 gives {stream: [messages]}
        if isinstance(reply, dict):
            batches = [batch for groups in reply.values() for batch in groups]
        else:
            batches = [messages for _stream, messages in reply or []]
        for messages in batches:
            for message_id, data in messages:
                self._handle(message_id, data)

    def run_forever(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                self.ensure_group()
                self.poll_once(block_ms=1000)
            except RedisError:
                logger.exception("broker unavailable; %s will try again", self._group)
                stop.wait(2)

    def _handle(self, message_id: str, data: dict) -> None:
        try:
            event = event_from_json(data["event"])
        except (ValueError, KeyError, TypeError, ArithmeticError):
            logger.exception("unreadable message %s", message_id)
            self._dead_letter(message_id, data)
            return
        try:
            process_once(self._session_factory, self._group, event, self._handler)
        except Exception:
            logger.exception("%s failed on %s %s", self._group, event.event_type, message_id)
            pending = self._client.xpending_range(
                self._stream, self._group, min=message_id, max=message_id, count=1
            )
            if pending and pending[0]["times_delivered"] >= self._max_deliveries:
                self._dead_letter(message_id, data)
            return
        self._client.xack(self._stream, self._group, message_id)

    def _dead_letter(self, message_id: str, data: dict) -> None:
        self._client.xadd(f"{self._stream}.dead", data or {"event": ""})
        self._client.xack(self._stream, self._group, message_id)
