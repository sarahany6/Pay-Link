"""app/scheduler.py: the in-process runner of the re-query scheduler.

No database: the three jobs are replaced with recorders (monkeypatch), so
these tests check only the runner's own rules:
  - scheduler_enabled(environ): PAYLINK_SCHEDULER_ENABLED switches it off with
    0 / false / no / off (any case); unset or anything else means on.
  - Scheduler.tick(now): the stale SentToBiller sweep first, then the due
    re-queries; then, once per Cairo day, when Cairo time has reached
    RULES.nightly_reconciliation_time, the nightly reconciliation of
    yesterday (Cairo date) with the same on_outcome. A step that raises is
    logged and the other steps still run.
  - run_forever(scheduler, interval_seconds=..., clock=..., sleep=...): tick,
    sleep the interval, tick again ... until cancelled; a tick that raises is
    logged and the loop goes on.
"""

import asyncio
import logging
from datetime import UTC, date, datetime, time

import pytest

import app.scheduler as scheduler_module
from app.config import RULES
from app.scheduler import Scheduler, run_forever, scheduler_enabled

FLAG = "PAYLINK_SCHEDULER_ENABLED"
# 23:30 UTC on 16 Dec is 01:30 on 17 Dec in Cairo (UTC+2): before the nightly time.
BEFORE_NIGHTLY = datetime(2026, 12, 16, 23, 30, tzinfo=UTC)
# 00:30 UTC on 17 Dec is 02:30 in Cairo: the nightly run of 16 Dec is due.
AFTER_NIGHTLY = datetime(2026, 12, 17, 0, 30, tzinfo=UTC)


def session_factory():
    raise AssertionError("the jobs are replaced; nothing opens a session here")


def on_outcome(outcome):
    raise AssertionError("not called in these tests")


def adapter_factory(key):
    raise AssertionError("not called in these tests")


@pytest.fixture
def calls(monkeypatch):
    """Replace the three jobs with recorders; return the list of calls."""
    recorded = []

    def sweep(factory, now):
        recorded.append(("sweep", factory, now))
        return []

    def requeries(factory, now, *, adapter_factory, on_outcome):
        recorded.append(("requery", factory, now, adapter_factory, on_outcome))
        return []

    def nightly(factory, business_date, *, on_outcome):
        recorded.append(("nightly", factory, business_date, on_outcome))
        return []

    monkeypatch.setattr(scheduler_module, "sweep_stale_sent_to_biller", sweep)
    monkeypatch.setattr(scheduler_module, "run_due_requeries", requeries)
    monkeypatch.setattr(scheduler_module, "run_nightly_reconciliation", nightly)
    return recorded


def make_scheduler():
    return Scheduler(session_factory, adapter_factory=adapter_factory, on_outcome=on_outcome)


def names(calls):
    return [call[0] for call in calls]


# ---- configuration and the switch ------------------------------------------------------
def test_the_runner_settings_are_in_the_configuration():
    assert isinstance(RULES.scheduler_interval_seconds, int)
    assert RULES.scheduler_interval_seconds > 0
    assert RULES.nightly_reconciliation_time == time(2, 0)


@pytest.mark.parametrize("value", ["0", "false", "False", "no", "OFF", " off "])
def test_the_flag_switches_the_scheduler_off(value):
    assert scheduler_enabled({FLAG: value}) is False


@pytest.mark.parametrize("environ", [{}, {FLAG: "1"}, {FLAG: "true"}, {FLAG: "yes"}])
def test_the_scheduler_is_on_unless_switched_off(environ):
    assert scheduler_enabled(environ) is True


# ---- one tick --------------------------------------------------------------------------
def test_a_tick_sweeps_first_then_runs_the_due_requeries(calls):
    make_scheduler().tick(BEFORE_NIGHTLY)

    assert calls == [
        ("sweep", session_factory, BEFORE_NIGHTLY),
        ("requery", session_factory, BEFORE_NIGHTLY, adapter_factory, on_outcome),
    ]


def test_the_nightly_run_waits_for_the_cairo_time(calls):
    make_scheduler().tick(BEFORE_NIGHTLY)

    assert "nightly" not in names(calls)


def test_the_nightly_run_reconciles_yesterday_in_cairo_once_a_day(calls):
    scheduler = make_scheduler()

    scheduler.tick(AFTER_NIGHTLY)
    scheduler.tick(AFTER_NIGHTLY.replace(hour=5))  # same Cairo day: not again
    scheduler.tick(datetime(2026, 12, 18, 0, 30, tzinfo=UTC))  # next Cairo day

    nightly = [call for call in calls if call[0] == "nightly"]
    assert nightly == [
        ("nightly", session_factory, date(2026, 12, 16), on_outcome),
        ("nightly", session_factory, date(2026, 12, 17), on_outcome),
    ]
    assert names(calls)[:3] == ["sweep", "requery", "nightly"]


def test_a_failing_step_is_logged_and_the_other_steps_still_run(calls, monkeypatch, caplog):
    def broken_sweep(factory, now):
        raise RuntimeError("database went away")

    monkeypatch.setattr(scheduler_module, "sweep_stale_sent_to_biller", broken_sweep)

    with caplog.at_level(logging.ERROR, logger=scheduler_module.__name__):
        make_scheduler().tick(AFTER_NIGHTLY)

    assert names(calls) == ["requery", "nightly"]
    assert any(record.levelno == logging.ERROR for record in caplog.records)


# ---- the loop --------------------------------------------------------------------------
class FakeTicker:
    """Stands in for a Scheduler: records each tick; can fail the first one."""

    def __init__(self, fail_first=False):
        self.ticks = []
        self.fail_first = fail_first

    def tick(self, now):
        self.ticks.append(now)
        if self.fail_first and len(self.ticks) == 1:
            raise RuntimeError("tick failed")


def run_two_ticks(ticker):
    """Run the loop until its second sleep; return the sleeps it asked for."""
    sleeps = []
    clock_values = iter([BEFORE_NIGHTLY, AFTER_NIGHTLY])

    async def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 2:
            raise asyncio.CancelledError  # what the lifespan does at shutdown

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            run_forever(
                ticker, interval_seconds=7, clock=lambda: next(clock_values), sleep=sleep
            )
        )
    return sleeps


def test_the_loop_ticks_then_sleeps_the_interval_until_cancelled():
    ticker = FakeTicker()

    sleeps = run_two_ticks(ticker)

    assert ticker.ticks == [BEFORE_NIGHTLY, AFTER_NIGHTLY]
    assert sleeps == [7, 7]


def test_a_tick_that_raises_does_not_stop_the_loop():
    ticker = FakeTicker(fail_first=True)

    run_two_ticks(ticker)

    assert len(ticker.ticks) == 2
