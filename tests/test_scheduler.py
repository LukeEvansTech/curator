"""The allow-list refresh runs on fieldkit's scheduler, which waits correctly across a clock change."""

import datetime as dt
import threading
from zoneinfo import ZoneInfo

import pytest
from fieldkit import scheduler

from curator.web import create_app


def test_app_starts_the_allow_refresh_on_the_configured_schedule(env, monkeypatch):
    s, db, _, *_ = env
    calls = []
    monkeypatch.setattr(scheduler, "start", lambda *a, **k: calls.append((a[:2], k)))
    create_app(s, db, start_scheduler=True)
    assert calls[0][0] == (s.allow_schedule, s.timezone)
    assert calls[0][1] == {"name": "allow list refresh"}


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_no_early_run_when_the_clocks_go_back(monkeypatch):
    # 01:45 BST on 2026-10-25: the next 01:30 is 45 minutes away, an hour of wall clock earlier.
    # The old scheduler subtracted same-zone datetimes, read that as overdue, and ran the job at once.
    now = dt.datetime(2026, 10, 25, 0, 45, tzinfo=dt.UTC)
    assert (
        scheduler.next_time("30 1 * * *", "Europe/London", now).timestamp() - now.timestamp()
        == 2700
    )
    assert now.astimezone(ZoneInfo("Europe/London")) > scheduler.next_time(
        "30 1 * * *", "Europe/London", now
    )

    slept, ran = threading.Event(), []
    monkeypatch.setattr(scheduler.time, "time", lambda: now.timestamp())

    def sleep(seconds):
        slept.set()
        raise SystemExit  # ends the scheduler thread

    monkeypatch.setattr(scheduler.time, "sleep", sleep)
    scheduler.start("30 1 * * *", "Europe/London", lambda: ran.append(1)).join(5)
    assert slept.is_set() and not ran
