"""Idempotent consumer: a consumer handles each event id once.

The "processed" row and the handler's database work share one transaction, so
both are saved or neither is, and a failed event can be delivered again.
"""

from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import DateTime, String
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.shared.database.base import Base
from app.shared.events.events import DomainEvent

# Work a handler wants done only after the commit (e.g. publishing what changed).
AfterCommit = Callable[[], None]
Handler = Callable[[Session, DomainEvent], AfterCommit | None]


class ProcessedEvent(Base):
    __tablename__ = "processed_events"

    consumer: Mapped[str] = mapped_column(String(50), primary_key=True)
    event_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    event_type: Mapped[str] = mapped_column(String(50))
    processed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


def process_once(
    session_factory: Callable[[], Session],
    consumer: str,
    event: DomainEvent,
    handler: Handler,
) -> bool:
    """Run handler unless this consumer already did this event. True if it ran.

    The handler must not commit. A second worker with the same event waits on
    the primary key until the first one commits, then skips it.
    """
    with session_factory() as session:
        claimed = session.execute(
            insert(ProcessedEvent)
            .values(
                consumer=consumer,
                event_id=event.event_id,
                event_type=event.event_type,
                processed_at=datetime.now(UTC),
            )
            .on_conflict_do_nothing()
            .returning(ProcessedEvent.event_id)
        ).first()
        if claimed is None:
            return False
        after_commit = handler(session, event)
        session.commit()
    if after_commit is not None:
        after_commit()
    return True
