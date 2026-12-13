"""Runs: the shared page over the allow-list reads, Run now, and the engines' runs beside it."""

# pylint: disable=missing-function-docstring
from conftest import publish, read_now, sample
from curator import allow
from curator.db import ledger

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
