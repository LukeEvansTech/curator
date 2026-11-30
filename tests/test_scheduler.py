"""The allow-list refresh runs on fieldkit's scheduler, which waits correctly across a clock change."""

import datetime as dt
from zoneinfo import ZoneInfo

from fieldkit import scheduler

from curator.web import create_app

LONDON = ZoneInfo("Europe/London")


def test_app_starts_the_allow_refresh_on_the_configured_schedule(env, monkeypatch):
    s, db, _, *_ = env
    calls = []
    monkeypatch.setattr(scheduler, "start", lambda *a, **k: calls.append((a[:2], k)))
    create_app(s, db, start_scheduler=True)
    assert calls[0][0] == (s.allow_schedule, s.timezone)
    assert calls[0][1] == {"name": "allow list refresh"}


def old_wait(at: dt.datetime, now: dt.datetime) -> float:
    """The wait the deleted curator/scheduler.py computed: same-zone datetimes subtract by wall clock."""
    return (at - now.astimezone(LONDON)).total_seconds()


def test_wait_is_right_when_the_clocks_go_back():
    # 01:45 BST on 2026-10-25. The next 01:30 is the one an hour later, in GMT: 45 minutes away,
    # though on the wall clock it reads 15 minutes earlier.
    now = dt.datetime(2026, 10, 25, 1, 45, tzinfo=LONDON)
    assert now.utcoffset() == dt.timedelta(hours=1)  # still BST
    at = scheduler.next_time("30 1 * * *", "Europe/London", now)
    assert at.utcoffset() == dt.timedelta(0)  # GMT: the second 01:30
    assert at.timestamp() - now.timestamp() == 2700
    # The old arithmetic read this as overdue, so the job ran at once.
    assert old_wait(at, now) == -900
