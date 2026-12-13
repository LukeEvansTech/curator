"""Each allow-list refresh is a run in the ledger, kept beside the engine's own `runs` table."""

# pylint: disable=missing-function-docstring
from types import SimpleNamespace

from conftest import publish, read_now, sample
from curator import web
from curator.db import ledger


def sources(db):
    return {r["name"]: r for r in db.all("SELECT * FROM fk_run_sources ORDER BY name")}


def test_a_refresh_is_recorded_and_the_engine_runs_are_left_alone(env):
    _, db, client, _, _ = env
    publish(client, "film", sample("film-v1"))
    engine_runs = db.all("SELECT * FROM runs")
    assert engine_runs
    read_now(client)
    run = db.one("SELECT * FROM fk_runs")
    assert (run["status"], run["trigger"], run["listings"]) == ("success", "manual", 8)
    assert {k: v["count"] for k, v in sources(db).items()} == {"film": 6, "tv": 2}
    assert [dict(r) for r in db.all("SELECT * FROM runs")] == [dict(r) for r in engine_runs]
    assert ledger.last_success(db) > 0


def test_a_library_that_could_not_be_read_is_a_failed_source_not_an_empty_one(env):
    _, db, client, film, tv = env
    film.fail = OSError("down")
    read_now(client)
    run = db.one("SELECT * FROM fk_runs")
    assert (run["status"], run["listings"]) == ("partial", 2)
    assert sources(db)["film"]["count"] is None
    assert "Radarr could not be reached" in sources(db)["film"]["error"]
    tv.fail = OSError("down")
    read_now(client)
    last = db.one("SELECT * FROM fk_runs ORDER BY id DESC LIMIT 1")
    assert (last["status"], last["listings"]) == ("failed", 0)
    # only the first run delivered, so the last-success time is that run's
    first = db.one("SELECT min(id) AS i FROM fk_runs")["i"]
    assert ledger.last_success(db) == ledger.last_success(db, f"id = {first}")


def test_runs_shows_what_the_last_read_covered(env):
    _, _, client, film, _ = env
    page = client.get("/runs").text
    assert "No reads yet" in page
    assert "every 6 hours at 23 minutes past" in page  # the schedule in words, from the library
    film.fail = OSError("down")
    read_now(client)
    text = client.get("/runs").text
    assert "film: FAILED (Radarr could not be reached" in text
    assert "tv: ok, 2 titles" in text


def test_a_read_in_progress_turns_the_button_away_and_records_nothing(env):
    _, db, client, _, _ = env
    with ledger.only(db) as mine:
        assert mine
        reply = read_now(client, follow_redirects=False)
        assert reply.headers["location"] == "/runs?run=busy"
        assert "disabled" in client.get("/ops").text
        assert 'disabled aria-pressed="true">Reading</button>' in client.get("/runs").text
    assert db.all("SELECT * FROM fk_runs") == []


def test_start_up_reads_once_with_no_history_and_not_again_after_a_recent_read(env, monkeypatch):
    """No history reads once, as before; a read that just ran has missed no scheduled time."""
    s, db, _, _, _ = env
    started = []
    monkeypatch.setattr("fieldkit.scheduler.start", lambda *a, **k: None)
    monkeypatch.setattr(
        web.threading,
        "Thread",
        lambda **k: SimpleNamespace(start=lambda: started.append(k["name"])),
    )
    web.create_app(s, db, start_scheduler=True)
    assert started == ["allow-first-read"]
    ledger.finish(db, ledger.start(db), status="success")
    web.create_app(s, db, start_scheduler=True)
    assert len(started) == 1
