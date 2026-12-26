"""The JSON API says what the pages say, and its one write is the pages' own press."""

from conftest import HOSTILE, publish, read_now, sample
from curator import lists, review
from curator.text import cap_text
from fieldkit import pages


def load(client):
    assert publish(client, "film", sample("film-v1")).status_code == 200
    assert publish(client, "tv", sample("tv-v2")).status_code == 200
    assert read_now(client).status_code == 200  # reads the IMDb ids


def week(client, library="film"):
    body = client.get("/api/v1/week").json()
    return next(lib for lib in body["libraries"] if lib["library"] == library)


def act(client, item_id, action, library="film", token=None):
    token = week(client, library)["token"] if token is None else token
    press = {"library": library, "id": item_id, "action": action, "token": token}
    return client.post("/api/v1/act", json=press)


def card(lib, item_id):
    return next(i for s in ("going", "needs_you", "later") for i in lib[s] if i["id"] == item_id)


def test_before_any_document_every_library_is_listed_and_empty(env):
    _, _, client, *_ = env
    body = client.get("/api/v1/week").json()
    assert [lib["library"] for lib in body["libraries"]] == ["film", "tv"]
    assert all(not lib["published"] and lib["going"] == [] for lib in body["libraries"])
    assert body["review_left"] == 0
    assert client.get("/api/v1/review").json()["entries"] == []
    assert client.get("/api/v1/deleted").json()["rows"] == []


def test_the_week_carries_the_page_headline(env):
    s, _, client, *_ = env
    load(client)
    body = client.get("/api/v1/week").json()
    assert body["version"] == s.version
    page = client.get("/").text
    for lib in body["libraries"]:
        section = page.split(f'<section id="{lib["library"]}">')[1].split("</section>")[0]
        assert f'<span class="value num">{lib["going_count"]}</span>' in section
        # The phone words the run's day exactly as the page does.
        assert lib["next_run_day"] == pages.day(lib["next_run_at"], s.timezone) == "Sun 22 Nov 2026"
        assert f'>{lib["next_run_day"]}</time>' in section
        assert lib["cap_text"] == f'at most {lib["cap"]} titles a run'
        assert f'{lib["going_size"]} · {lib["cap_text"]}' in section
        assert (
            f'<span class="label">Later</span><span class="value num">{lib["counts"]["later"]}</span>'
            in section
        )
        for note in lib["notices"]:
            role = "alert" if note["tone"] == "bad" else "status"
            assert f'role="{role}">{note["lead"]}' in section
    film = week(client)
    assert film["rehearsal"] is False and week(client, "tv")["rehearsal"] is True
    assert any(n["lead"] == "Dry run." for n in week(client, "tv")["notices"])


def test_a_title_reads_as_its_card_does(env):
    _, _, client, *_ = env
    load(client)
    gator = card(week(client), 101)
    assert gator["title"] == "Mega Gator vs. Lava Bear" and gator["year"] == 2023
    assert gator["section"] == "going" and gator["stand"] == "wait" and gator["goes"] is True
    assert gator["by"] == "Judge" and gator["reason"].startswith("Straight-to-video")
    assert gator["imdb_url"] == "https://www.imdb.com/title/tt0000101/"
    assert gator["poster"] == "/poster/film/101" and gator["page"] == "/title/film/101"
    assert gator["size"] in gator["facts"]
    assert [b["action"] for b in gator["buttons"]] == ["keep", "pass", "later"]
    assert [b["label"] for b in gator["buttons"]] == [
        "Keep",
        "Let it go",
        "Decide later · still goes next run",
    ]


def test_keep_then_undo_moves_the_headline_and_the_tag(env):
    _, _, client, film, _ = env
    load(client)
    before = week(client)["going_count"]
    done = act(client, 101, "keep")
    assert done.status_code == 200 and done.json()["ok"] is True
    lib = done.json()["library"]
    assert 101 in film.carrying("cleanup-keep")
    assert lib["going_count"] == before - 1 and lib["kept_by_you"] == 1
    gator = card(lib, 101)
    assert gator["stand"] == "keep" and gator["goes"] is False and gator["tone"] == "kept"
    assert [b["action"] for b in gator["buttons"]] == ["undo"]
    assert "1 kept by you" in client.get("/").text  # the page agrees

    lib = act(client, 101, "undo").json()["library"]
    assert 101 not in film.carrying("cleanup-keep")
    assert lib["going_count"] == before and card(lib, 101)["stand"] == "wait"


def test_a_pass_and_a_put_off_change_no_tag_and_leave_the_title_going(env):
    _, _, client, film, _ = env
    load(client)
    left = client.get("/api/v1/week").json()["review_left"]
    done = act(client, 101, "pass").json()
    gator = card(done["library"], 101)
    assert gator["stand"] == "pass" and gator["goes"] is True
    assert [b["action"] for b in gator["buttons"]] == ["keep", "later", "unmark"]
    assert done["review_left"] == left - 1 and film.writes() == []

    gator = card(act(client, 101, "later").json()["library"], 101)
    assert gator["stand"] == "later" and gator["goes"] is True
    assert act(client, 101, "unmark").json()["review_left"] == left
    assert film.writes() == []


def test_review_lists_a_scope_in_page_order_with_its_tally(env):
    _, _, client, *_ = env
    load(client)
    body = client.get("/api/v1/review").json()
    assert body["scope"] == "due" and body["name"] == "Due at the next run"
    assert [s["scope"] for s in body["scopes"]] == ["due", "later", "kept"]
    assert body["total"] == len(body["entries"]) and body["answered"] == 0
    assert {e["section"] for e in body["entries"]} <= {"going", "needs_you"}
    assert set(body["tokens"]) == {"film", "tv"}
    assert body["rehearsal"] == ["tv"]  # the TV sample is a dry run, and the list says so
    assert any(n["lead"] == "Dry run." for n in body["notices"]["tv"])
    assert all(n["lead"] != "Dry run." for n in body["notices"]["film"])
    act(client, 101, "keep")
    body = client.get("/api/v1/review").json()
    assert body["keep"] == 1 and body["answered"] == 1
    later = client.get("/api/v1/review?scope=later").json()
    assert later["scope"] == "later" and {e["section"] for e in later["entries"]} == {"later"}
    assert client.get("/api/v1/review?scope=nonsense").json()["scope"] == "due"


def test_answers_lists_what_was_kept_against_a_proposal_and_what_was_let_go(env):
    _, _, client, *_ = env
    load(client)
    empty = client.get("/api/v1/answers/film").json()
    assert empty == {"library": "film", "kept": [], "let_go": []}
    going = [i["id"] for i in week(client)["going"]]
    kept_id, gone_id, undone_id = going[:3]
    act(client, kept_id, "pass")  # the keep that follows is the answer that counts
    act(client, kept_id, "keep")
    act(client, gone_id, "pass")
    act(client, undone_id, "keep")
    act(client, undone_id, "undo")
    body = client.get("/api/v1/answers/film").json()
    assert [row["id"] for row in body["kept"]] == [kept_id]
    assert [row["id"] for row in body["let_go"]] == [gone_id]
    assert set(body["kept"][0]) == {
        "id",
        "at",
        "title",
        "year",
        "imdb_score",
        "imdb_votes",
    }
    assert body["kept"][0]["title"] == card(week(client), kept_id)["title"]
    assert client.get("/api/v1/answers/tv").json()["kept"] == []
    assert client.get("/api/v1/answers/books").status_code == 400


def test_answers_follow_the_list_when_it_changes_its_mind(env):
    _, db, client, *_ = env
    load(client)
    going = [i["id"] for i in week(client)["going"]]
    gone_id, kept_id = going[:2]
    act(client, gone_id, "pass")
    act(client, kept_id, "keep")
    # The judge now keeps the title that was let go, and had kept the other before the press.
    for item_id, seen in (
        (gone_id, "2999-01-01T00:00:00+00:00"),
        (kept_id, "2000-01-02T00:00:00+00:00"),
    ):
        db.run(
            "INSERT INTO verdicts (library, item_id, section, verdict, by, reason, proposed_at,"
            " due_at, simulated, first_run, last_run, first_seen, last_seen)"
            " VALUES ('film', ?, 'kept', 'keep', 'judge', 'r', ?, ?, 0, 'x', 'x', ?, ?)",
            item_id,
            seen,
            seen,
            seen,
            seen,
        )
    db.run("UPDATE verdicts SET first_seen = '2000-01-01T00:00:00+00:00' WHERE verdict = 'delete'")
    body = client.get("/api/v1/answers/film").json()
    assert body["kept"] == [] and body["let_go"] == []


def test_deleted_matches_the_page_and_says_when_it_is_cut(env):
    _, db, client, *_ = env
    load(client)
    body = client.get("/api/v1/deleted").json()
    page = client.get("/deleted").text
    assert body["rows"] and body["truncated"] is False and body["pages"] == 1
    assert f"{body['deleted_count']} deleted in all, {body['total_size']}" in page
    sizes = [r["size_gb"] or 0 for r in body["rows"]]
    assert sizes == sorted(sizes, reverse=True)  # largest first, as the page
    assert all(
        r["library"] == "tv" for r in client.get("/api/v1/deleted?library=tv").json()["rows"]
    )
    for n in range(150):
        db.run(
            "INSERT INTO actions (library, item_id, kind, title, size_gb, at, run_key)"
            " VALUES ('film', ?, 'deleted', ?, 1, '2026-11-01T08:00:00+00:00', 'run-x')",
            9000 + n,
            f"Filler {n}",
        )
    body = client.get("/api/v1/deleted").json()
    assert body["truncated"] is True and len(body["rows"]) == 100 and body["pages"] >= 2
    last = client.get("/api/v1/deleted?page=2").json()
    assert last["page"] == 2 and last["truncated"] is False  # nothing after the last page
    assert client.get("/api/v1/deleted?page=9").json()["page"] == 2


def test_a_press_is_refused_as_the_page_refuses_it(env):
    _, _, client, film, _ = env
    load(client)
    bad = act(client, 101, "keep", token="not-the-token")
    assert (
        bad.status_code in (400, 403, 409) and set(bad.json()) == {"error"} and bad.json()["error"]
    )
    assert "error" in act(client, 999, "keep").json()  # not on the list
    assert "error" in act(client, 105, "keep").json()  # the list offers no Keep for it
    assert act(client, 101, "keep", library="music", token="x").status_code == 400
    assert act(client, 101, "burn").status_code == 400
    assert client.post("/api/v1/act", json={"library": "film", "id": "101"}).status_code == 400
    assert client.post("/api/v1/act", json={"library": "film", "id": True}).status_code == 400
    big = client.post("/api/v1/act", content=b" " * 5000 + b"{}")
    assert big.status_code == 413 and "error" in big.json()
    lone = b'{"library": "film", "id": 101, "action": "keep", "token": "\\ud800"}'
    assert client.post("/api/v1/act", content=lone).status_code == 400  # not text a token can be
    for body in (b"", b"{not json", b"[1, 2]", b'"keep"'):
        r = client.post("/api/v1/act", content=body, headers={"content-type": "application/json"})
        assert r.status_code == 400 and "error" in r.json(), body
    assert film.writes() == []
    # a page on another site cannot press through a browser
    token = week(client)["token"]
    press = {"library": "film", "id": 101, "action": "keep", "token": token}
    crossed = client.post("/api/v1/act", json=press, headers={"origin": "https://evil.example"})
    assert crossed.status_code == 403 and film.writes() == []


def test_a_second_keep_is_not_an_error(env):
    _, _, client, *_ = env
    load(client)
    assert act(client, 101, "keep").status_code == 200
    assert act(client, 101, "keep").status_code == 200


def test_a_service_that_does_not_answer_is_said_plainly(env):
    _, _, client, film, _ = env
    load(client)
    token = week(client)["token"]
    film.fail = OSError("connection refused")
    done = act(client, 101, "keep", token=token)
    assert done.status_code == 502 and done.json()["error"].startswith("Not done")
    lib = week(client)
    assert any(n["lead"] == "The live tags could not be read." for n in lib["notices"])


def test_outage_qualifies_the_outlook_and_the_decide_later_button(env):
    _, _, client, film, tv = env
    load(client)
    film.tags["cleanup-keep"][1].add(101)
    film.fail = tv.fail = OSError("connection refused")
    item = card(week(client), 101)
    assert item["standing"]["text"] == "Could go on Sun 22 Nov 2026."
    later = next(b for b in item["buttons"] if b["action"] == "later")
    assert later["label"] == "Decide later · could still go next run"
    assert later["said"] == "Put off · could still go next run"
    assert act(client, 101, "later").status_code == 200
    assert (
        card(week(client), 101)["standing"]["text"] == "Put off: could still go on Sun 22 Nov 2026."
    )
    dry = card(week(client, "tv"), 201)
    assert dry["standing"]["text"] == "Could go in a live run on Sun 22 Nov 2026."


def test_hostile_text_travels_as_data(env):
    _, _, client, *_ = env
    doc = sample("film-v1")
    doc["going"][0]["title"] = HOSTILE
    doc["going"][0]["reason"] = HOSTILE
    assert publish(client, "film", doc).status_code == 200
    r = client.get("/api/v1/week")
    assert r.headers["content-type"].startswith("application/json")
    assert r.headers["x-content-type-options"] == "nosniff"
    first = week(client)["going"][0]
    assert first["title"] == HOSTILE.strip() and first["reason"] == HOSTILE.strip()


def test_the_deleted_list_has_the_shape_every_list_has(env):
    _, _, client, *_ = env
    load(client)
    body = client.get("/api/v1/deleted").json()
    assert {"items", "page", "pages", "per_page", "total"} <= set(body)
    assert body["items"] == body["rows"] and body["total"] == body["count"]
    bad = client.get("/api/v1/deleted?page=two")
    assert bad.status_code == 400 and set(bad.json()) == {"error"}


def test_status_and_runs_are_the_ones_every_app_has(env):
    from curator import allow
    from curator.arr import TagClient, radarr, sonarr

    s, db, client, film, tv = env
    status = client.get("/api/v1/status").json()
    assert status["name"] == "curator" and status["version"] == s.version
    assert status["last_run"] is None and status["running"] is False
    assert status["next_run_at"].endswith("Z")
    readers = {
        "film": TagClient(radarr(s.radarr_url, s.radarr_key), send=film, sleep=lambda _: None),
        "tv": TagClient(sonarr(s.sonarr_url, s.sonarr_key), send=tv, sleep=lambda _: None),
    }
    assert allow.refresh_all(db, readers, "manual")
    status = client.get("/api/v1/status").json()
    assert status["last_run"]["status"] == "success" and status["last_success_at"]
    runs = client.get("/api/v1/runs").json()
    assert runs["total"] == 1 and runs["items"][0]["trigger"] == "manual"
    assert {source["name"] for source in runs["items"][0]["sources"]} == {"film", "tv"}


def test_an_unknown_api_path_answers_in_the_api_error_shape(env):
    _, _, client, *_ = env
    missing = client.get("/api/v1/nothing")
    assert missing.status_code == 404 and set(missing.json()) == {"error"}
    assert "error" not in client.get("/nothing").text  # a page's 404 is the page's own


def test_only_configured_hosts_are_answered(tmp_path, monkeypatch):
    from curator import config
    from curator.db import DB, SCHEMA
    from curator.web import create_app
    from fastapi.testclient import TestClient

    monkeypatch.setenv("CURATOR_DATA", str(tmp_path))
    monkeypatch.setenv("CURATOR_PUBLIC_URL", "https://curator.example")
    monkeypatch.setenv("CURATOR_ALLOWED_HOSTS", "curator.custom.svc.cluster.local")
    s = config.load()
    app = create_app(s, DB(s.db_path, SCHEMA), {})

    def get(host: str, path: str = "/api/v1/status") -> int:
        return TestClient(app, base_url=f"http://{host}").get(path).status_code

    assert get("curator.example") == 200  # the public name
    assert get("curator.custom.svc.cluster.local:8080") == 200  # the judges' name for it
    assert get("evil.example") == 400  # a hostile name that resolves here
    assert get("10.0.0.7:8080", "/health") == 200  # a probe calls by pod address
    # the judges' two calls, under the name they use: read, and turned away only for the signature
    service = TestClient(app, base_url="http://curator.custom.svc.cluster.local:8080")
    assert service.get("/api/v1/answers/film").status_code == 200
    unsigned = service.post("/publish/film", content=b"{}")
    assert unsigned.status_code != 400 or unsigned.text != "Invalid host"
    assert unsigned.json()["ok"] is False
    stranger = TestClient(app, base_url="http://evil.example")
    assert stranger.post("/publish/film", content=b"{}").text == "Invalid host"


def test_with_no_host_configured_only_local_names_are_answered(tmp_path, monkeypatch, caplog):
    from curator import config
    from curator.db import DB, SCHEMA
    from curator.web import create_app
    from fastapi.testclient import TestClient

    monkeypatch.setenv("CURATOR_DATA", str(tmp_path))
    monkeypatch.setenv("CURATOR_PUBLIC_URL", "")
    monkeypatch.setenv("CURATOR_ALLOWED_HOSTS", "")
    s = config.load()
    with caplog.at_level("WARNING", logger="curator.web"):
        app = create_app(s, DB(s.db_path, SCHEMA), {})
    assert "only localhost names are answered" in caplog.text

    def get(host: str, path: str = "/api/v1/status") -> int:
        return TestClient(app, base_url=f"http://{host}").get(path).status_code

    for local in ("localhost:8080", "127.0.0.1:8080", "[::1]:8080"):
        assert get(local) == 200
    for other in ("curator.example", "10.0.0.7:8080"):
        assert get(other) == 400
        assert get(other, "/health") == 200  # a probe and the scrape call by any name
        assert get(other, "/metrics") == 200


def test_the_cap_names_what_it_counts():
    assert cap_text(20) == "at most 20 titles a run"
    assert cap_text(1) == "at most 1 title a run"


def test_the_words_a_phone_shows_are_the_servers():
    assert review.badge("wait", "going", True) is None
    assert review.badge("keep", "going", False) == {"text": "Kept", "tone": "ok"}
    assert review.badge("pass", "going", True) == {"text": "Left to go", "tone": "bad"}
    assert review.badge("pass", "kept", False) == {
        "text": "Left for the year",
        "tone": "ok",
    }
    assert review.said("pass", "needs_you", False)["said"] == "Left alone"
    assert review.said("undo", "going", True)["answers"] is False
    day = "Sun 22 Nov 2026"
    assert review.outlook("later", "going", True, True, day, {}) == {
        "text": f"Put off: still would go on {day}.",
        "tone": "bad",
    }
    assert review.outlook("wait", "going", True, False, "", {})["text"] == "Goes."
    kept = {"note": "Kept by you.", "tone": "kept"}
    assert review.outlook("keep", "going", False, False, day, kept)["tone"] == "ok"
    assert review.outlook("wait", "later", False, False, day, {}) is None
    counts = {
        "total": 9,
        "answered": 5,
        "keep": 2,
        "pass": 2,
        "delete": 1,
        "put_off": 1,
    }
    assert review.tally_text(counts) == (
        "4 of 9 to answer · 2 kept · 2 left as listed · 1 put off · 1 marked for deletion"
    )
    assert review.said("delete", "kept", False)["said"] == "Marked for deletion"
    binned = {"kind": "deleted", "in_bin": True}
    binned["badge"] = lists.deleted_badge(binned)
    assert binned["badge"] == {"text": "In the recycle bin", "tone": "ok"}
    assert lists.deleted_status(binned, day)["tone"] == "ok"
    assert lists.deleted_badge({"kind": "dry", "in_bin": False})["tone"] == "warn"


def test_unconfirmed_undo_stays_visible_until_gone_without_claiming_a_later_tag(env):
    _, db, client, film, _ = env
    load(client)
    assert act(client, 105, "delete").status_code == 200
    film.ignore.add(105)
    assert act(client, 105, "undo").status_code == 502
    assert "Removal not confirmed" in client.get("/").text

    def kept():
        rows = client.get("/api/v1/review?scope=kept").json()["entries"]
        return next(i for i in rows if i["library"] == "film" and i["id"] == 105)

    entry = kept()
    assert entry["buttons"] == [] and entry["stand"] == "sent"
    assert "cleanup-eligible is still present" in entry["standing"]["text"]
    assert act(client, 105, "undo").status_code == 409
    film.ignore.clear()
    tagged = film.tags["cleanup-eligible"][1]
    tagged.discard(105)
    assert "Removal not confirmed" not in kept()["note"]
    assert not db.one("SELECT * FROM pending_removals")
    tagged.add(105)
    assert kept()["buttons"] == []
    assert act(client, 105, "undo").status_code == 200  # the phone accepts repeats as no-ops
    assert 105 in tagged
