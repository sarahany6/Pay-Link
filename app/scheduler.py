"""The in-process scheduler: a background loop started by app/main.py's lifespan.

Every RULES.scheduler_interval_seconds it runs one tick:
  1. the stale SentToBiller sweep (stuck payments -> Unknown),
  2. the due re-queries (one RequeryPaymentCommand per due payment),
  3. once per Cairo day, from RULES.nightly_reconciliation_time, the nightly
     reconciliation of the day before.
A step that raises is logged and the other steps still run; a tick that
raises is logged and the loop goes on. The jobs themselves live in their
modules and are tested without this loop; this file only decides when they
run. It lives at app level, not in a module, because it uses both Payment
Processing and Reconciliation (Reconciliation already imports Payment
Processing, so the other way round would be an import cycle).

The jobs use blocking database and HTTP calls, so each tick runs in a worker
thread (asyncio.to_thread) and never blocks the API's event loop. With more
than one API process, each runs its own loop; the row locks in the jobs keep
that safe (a payment is settled once), it only repeats work.

Switch it off with PAYLINK_SCHEDULER_ENABLED=0 (or false / no / off). The
repository's root conftest.py does that for every test run.
"""

import asyncio
import logging
import os
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.config import RULES
from app.modules.biller_integration import BillerAdapter
from app.modules.payment_processing import (
    PaymentOutcome,
    run_due_requeries,
    sweep_stale_sent_to_biller,
)
from app.modules.reconciliation import run_nightly_reconciliation

logger = logging.getLogger(__name__)

CAIRO = ZoneInfo("Africa/Cairo")
ENABLED_FLAG = "PAYLINK_SCHEDULER_ENABLED"
OFF_VALUES = {"0", "false", "no", "off"}


def scheduler_enabled(environ: Mapping[str, str] = os.environ) -> bool:
    """On unless PAYLINK_SCHEDULER_ENABLED says 0, false, no or off (any case)."""
    return environ.get(ENABLED_FLAG, "").strip().lower() not in OFF_VALUES


class Scheduler:
    """What one tick does. Holds only the date of the last nightly run."""

    def __init__(
        self,
        session_factory: Callable[[], Session],
        *,
        adapter_factory: Callable[[str], BillerAdapter],
        on_outcome: Callable[[PaymentOutcome], None],
        nightly_at: time = RULES.nightly_reconciliation_time,
    ) -> None:
        self._session_factory = session_factory
        self._adapter_factory = adapter_factory
        self._on_outcome = on_outcome
        self._nightly_at = nightly_at
        self.last_nightly_date: date | None = None  # Cairo date it last ran

    def tick(self, now: datetime) -> None:
        factory = self._session_factory
        self._step("stale SentToBiller sweep", sweep_stale_sent_to_biller, factory, now)
        self._step(
            "due re-queries",
            run_due_requeries,
            factory,
            now,
            adapter_factory=self._adapter_factory,
            on_outcome=self._on_outcome,
        )
        cairo_now = now.astimezone(CAIRO)
        if self._nightly_due(cairo_now):
            # marked before it runs: a failing night is logged, not retried every tick
            self.last_nightly_date = cairo_now.date()
            yesterday = cairo_now.date() - timedelta(days=1)
            self._step(
                "nightly reconciliation",
                run_nightly_reconciliation,
                factory,
                yesterday,
                on_outcome=self._on_outcome,
            )

    def _nightly_due(self, cairo_now: datetime) -> bool:
        return (
            cairo_now.time() >= self._nightly_at
            and self.last_nightly_date != cairo_now.date()
        )

    @staticmethod
    def _step(name: str, job: Callable, *args, **kwargs) -> None:
        try:
            job(*args, **kwargs)
        except Exception:  # one failing step must not stop the others
            logger.exception("scheduler step '%s' failed", name)


def _utc_now() -> datetime:
    return datetime.now(UTC)


async def run_forever(
    scheduler: Scheduler,
    *,
    interval_seconds: int = RULES.scheduler_interval_seconds,
    clock: Callable[[], datetime] = _utc_now,
    sleep: Callable = asyncio.sleep,
) -> None:
    """Tick, sleep, tick ... until the task is cancelled (at app shutdown)."""
    while True:
        try:
            await asyncio.to_thread(scheduler.tick, clock())
        except Exception:  # never let one bad tick end the loop
            logger.exception("scheduler tick failed")
        await sleep(interval_seconds)
