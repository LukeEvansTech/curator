"""A scheduled read that finds another one going waits for it; one started by hand does not."""

import datetime as dt
import threading

from conftest import read_now
from curator import web
from curator.db import ledger
from fastapi.testclient import TestClient
from fieldkit import runs


def test_a_scheduled_read_waits_for_the_lock_and_read_now_is_refused_at_once(env, monkeypatch):
    """One read follows, once the lock is free."""
    s, db, shared, _, _ = env
    jobs = []
    far = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=8)  # the wait is a part of this
    monkeypatch.setattr(runs, "EVERY", 0.02)
    monkeypatch.setattr(web.scheduler, "next_time", lambda *_: far)
    monkeypatch.setattr(web.scheduler, "start", lambda _e, _tz, job, **_: jobs.append(job))
    monkeypatch.setattr(web.scheduler, "missed", lambda *_: False)
    app = web.create_app(s, db, start_scheduler=True)
    client = TestClient(app, base_url=shared.base_url, headers=shared.headers)
    due = threading.Thread(target=jobs[0], daemon=True)
    with ledger.only(db) as mine:
        assert mine
        due.start()
        due.join(0.5)
        assert due.is_alive()  # refused, and still waiting
        pressed = read_now(client, follow_redirects=False)
        assert pressed.headers["location"] == "/runs?run=busy"
        assert not db.all("SELECT * FROM fk_runs")
    due.join(10)
    assert not due.is_alive()
    assert [r["trigger"] for r in db.all("SELECT * FROM fk_runs")] == ["schedule"]
