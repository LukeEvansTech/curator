"""Runs: the shared page over the allow-list reads, Run now, and the engines' runs beside it."""

# pylint: disable=missing-function-docstring
import pytest
from conftest import publish, read_now, sample
from curator import allow
from curator.arr import ArrError, TagClient, sonarr
from curator.db import ledger
from fieldkit import notify

CROSS = {"origin": "https://elsewhere.example", "sec-fetch-site": "cross-site"}


def test_runs_is_the_shared_page_over_the_allow_list_reads(env):
    _, _, client, _, _ = env
    publish(client, "film", sample("film-v1"))
    assert read_now(client, follow_redirects=False).headers["location"] == "/runs?run=started"
    page = client.get("/runs?run=started").text
    assert "Run started." in page
    assert '<a href="/runs" aria-current="page">' in page
    assert "<th>Read</th>" in page and "8 titles read" in page
    assert '<a href="/runs/engines">Engine runs</a>' in page
    assert 'action="/runs/now"' in page and ">Read now</button>" in page
    assert "Next read " in page  # the allow-list schedule, worded
    assert client.get("/api/v1/runs").json()["items"][0]["summary"] == "8 titles read."
    engines = client.get("/runs/engines").text
    assert "Engine runs</h1>" in engines and "run-" in engines


def test_the_old_refresh_route_is_gone(env):
    _, db, client, _, _ = env
    assert client.post("/allow/refresh").status_code in (404, 405)
    assert db.all("SELECT * FROM fk_runs") == []


def test_a_press_while_a_read_holds_the_lock_starts_nothing(env):
    _, db, client, _, _ = env
    with ledger.only(db):
        reply = read_now(client, follow_redirects=False)
    assert reply.headers["location"] == "/runs?run=busy"
    assert "A run is already going." in client.get("/runs?run=busy").text
    assert db.all("SELECT * FROM fk_runs") == []


def test_a_cross_site_press_starts_nothing(env):
    _, db, client, film, tv = env
    assert read_now(client, headers=CROSS, follow_redirects=False).status_code == 403
    assert db.all("SELECT * FROM fk_runs") == []
    assert not film.requests and not tv.requests


def test_refresh_all_answers_false_when_refused(env):
    _, db, _, _, _ = env
    with ledger.only(db):
        assert allow.refresh_all(db, {}, "manual") is False


class Reader:
    """A library whose read ends as given."""

    def __init__(self, error: Exception):
        self.error = error

    def library(self):
        raise self.error


@pytest.fixture(name="sent")
def _sent(monkeypatch):
    alerts: list[tuple[str, str]] = []
    monkeypatch.setattr(notify, "send", lambda *a, **_: alerts.append(a[1:3]) or "sent")
    return alerts


def test_a_read_that_crashes_says_so_at_once_with_the_error_type_only(env, sent):
    s, db, _, _, _ = env
    with pytest.raises(RuntimeError):
        allow.refresh_all(db, {"film": Reader(RuntimeError("key=abc"))}, "manual", s.common)
    assert sent == [("Problem: the read crashed", "RuntimeError")]
    assert db.one("SELECT status FROM fk_runs")["status"] == "failed"


def test_reads_that_read_nothing_send_one_quiet_alert_until_one_works(env, sent):
    s, db, _, _, _ = env
    down = {"film": Reader(ArrError("Radarr could not be reached"))}
    assert allow.refresh_all(db, down, "manual", s.common) is not False
    assert allow.refresh_all(db, down, "manual", s.common) is not False
    assert [title for title, _ in sent] == ["Problem: the read failed"]
    assert "could not be reached" not in sent[0][1]  # a service's own error is not quoted


def test_a_read_given_no_settings_sends_nothing(env, sent):
    _, db, _, _, _ = env
    with pytest.raises(RuntimeError):
        allow.refresh_all(db, {"film": Reader(RuntimeError("x"))}, "manual")
    assert not sent


def test_a_lock_that_cannot_be_taken_is_a_crash_said_once(env, sent, monkeypatch):
    s, db, _, _, _ = env

    def refuse(_db):
        raise OSError("read-only")

    monkeypatch.setattr(ledger, "only", refuse)
    with pytest.raises(OSError):
        allow.refresh_all(db, {}, "manual", s.common)
    assert sent == [("Problem: the read crashed", "OSError")]


def test_a_library_unread_for_three_days_is_named_by_its_service(env, monkeypatch):
    s, db, _, _, tv = env
    told: list[str] = []
    monkeypatch.setattr(
        notify, "_send", lambda *a, **_: told.append(a[1]) or ("sent", True)  # its title
    )
    readers = {
        "film": Reader(ArrError("Radarr could not be reached")),
        "tv": TagClient(sonarr(s.sonarr_url, s.sonarr_key), send=tv, sleep=lambda _: None),
    }
    for back in (2, 1, 0):  # one partial read on each of three days
        assert allow.refresh_all(db, readers, "manual", s.common) is not False
        newest = db.one("SELECT MAX(id) AS id FROM fk_runs")["id"]
        # at noon, so each is its own day in any time zone and across a clock change
        noon = "datetime('now', 'start of day', '+12 hours', ?)"
        db.run(f"UPDATE fk_runs SET started = {noon} WHERE id = ?", f"-{back} days", newest)
    assert allow.refresh_all(db, readers, "manual", s.common) is not False
    assert told == ["Problem: Radarr (films) has failed for 3 days"]
    assert {r["name"] for r in db.all("SELECT name FROM fk_run_sources")} == {"film", "tv"}
