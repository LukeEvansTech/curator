"""The phone's allow list, engine runs and title history say what their pages say."""

# pylint: disable=missing-function-docstring  # one-line tests

import html
import re

import pytest
from conftest import publish, read_now, sample, token_of
from curator import allow, buttons


def words(page: str) -> str:
    """The page's text as it is read: no markup, single spaces."""
    text = html.unescape(re.sub(r"<[^>]+>", " ", page))
    return re.sub(r"\s+", " ", text)


@pytest.fixture(name="loaded")
def _loaded(env):
    _, db, client, film, tv = env
    assert publish(client, "film", sample("film-v1")).status_code == 200
    assert publish(client, "tv", sample("tv-v2")).status_code == 200
    assert read_now(client).status_code == 200
    return db, client, film, tv


def listed(client, query=""):
    return client.get(f"/api/v1/allow{query}").json()


def row(client, item_id, query=""):
    return next(i for i in listed(client, query)["items"] if i["id"] == item_id)


def act(client, item_id, action, library="film", **more):
    press = {"library": library, "id": item_id, "action": action, **more}
    return client.post("/api/v1/allow", json=press)


def test_the_allow_list_is_the_pages_list_in_the_pages_order(loaded):
    _, client, _, _ = loaded
    body, page = listed(client), client.get("/allow").text
    names = [i["title"] for i in body["items"]]
    assert names == ["Fog Over Fenwick", "The Great Kettle Heist", "The Slow Detective"]
    assert [page.index(n) for n in names] == sorted(page.index(n) for n in names)
    assert body["total"] == 3 and body["summary"] == "3 titles" and body["summary"] in words(page)
    for group in body["groups"].values():
        assert group["title"] in words(page) and group["text"] in words(page)
    for item in body["items"]:
        assert all(why in words(page) for why in item["why"]) and item["why"]
        assert item["imdb_url"] in html.unescape(page) and item["page"] in page
    fog, kettle = body["items"][:2]
    assert fog["by_hand"] is True and fog["button"]["action"] == "remove"
    assert f'>{fog["button"]["label"]}</button>' in page
    assert kettle["by_hand"] is False and kettle["button"] is None
    assert body["notices"] == []


def test_the_allow_list_is_searched_and_narrowed(loaded):
    _, client, _, _ = loaded
    assert [i["id"] for i in listed(client, "?q=kettle")["items"]] == [301]
    assert [i["id"] for i in listed(client, "?library=tv")["items"]] == [202]
    empty = listed(client, "?q=gator")
    assert empty["items"] == [] and empty["summary"] == ""
    assert empty["empty"]["title"] in words(client.get("/allow?q=gator").text)


def test_adding_searches_the_whole_library_and_shows_nothing_until_it_is_searched(loaded):
    _, client, _, _ = loaded
    blank = listed(client, "?show=all")
    assert blank["items"] == [] and blank["empty"]["title"] in words(
        client.get("/allow?show=all").text
    )
    gator = row(client, 101, "?show=all&q=gator")
    page = client.get("/allow?show=all&q=gator").text
    assert gator["button"] == {"action": "add", "label": "Add to allow list"}
    assert gator["button"]["label"] in page and gator["note"] in page
    # over the bar already: adding still changes something, and is worded as the page words it
    detective = row(client, 202, "?show=all&q=detective")["button"]
    assert detective["label"] in client.get("/allow?show=all&q=detective").text
    # the keep tag already does it, so there is nothing to press
    assert row(client, 301, "?show=all&q=kettle")["button"] is None
    missing = listed(client, "?show=all&q=zzz&library=film")["empty"]
    assert missing["title"] in words(client.get("/allow?show=all&q=zzz&library=film").text)


def test_removing_protection_warns_about_the_delete_tag_on_the_page_and_phone(loaded):
    _, client, film, _ = loaded
    assert row(client, 304)["note"] == ""
    film.tags["cleanup-eligible"][1].add(304)
    fog = row(client, 304)
    assert fog["button"]["action"] == "remove"
    assert "next run" in fog["note"] and "delete" in fog["note"]
    assert fog["note"] in words(client.get("/allow?q=fog").text)
    assert fog["note"] == row(client, 304, "?show=all&q=fog")["note"]
    assert fog["note"] not in words(client.get("/allow?q=kettle").text)
    film.tags["cleanup-eligible"][1].discard(304)
    assert row(client, 304)["note"] == ""
    assert not film.writes()


def test_adding_protection_to_a_marked_title_warns_before_removal(loaded):
    _, client, _, _ = loaded
    protected = act(client, 302, "add").json()["item"]
    assert protected["button"]["action"] == "remove"
    assert "cleanup-eligible" in protected["note"]
    removed = act(client, 302, "remove").json()["item"]
    assert removed["button"]["action"] == "add"
    assert removed["note"] == "Not on the allow list"


def test_a_title_is_added_and_taken_off_with_the_one_tag(loaded):
    db, client, film, _ = loaded
    added = act(client, 101, "add")
    assert added.status_code == 200 and added.json()["ok"] is True
    assert added.json()["item"]["button"]["action"] == "remove"
    assert 101 in film.carrying("cleanup-keep")
    assert db.one("SELECT page, tag FROM taps")["page"] == "allow"
    removed = act(client, 101, "remove").json()
    assert removed["said"] and removed["item"]["button"]["action"] == "add"
    assert 101 not in film.carrying("cleanup-keep")
    assert [b["applyTags"] for _, _, b in film.writes()] == ["add", "remove"]
    assert all(b["movieIds"] == [101] and len(b["tags"]) == 1 for _, _, b in film.writes())


def test_removing_a_title_this_app_does_not_hold_leaves_its_keep_tag(loaded):
    _, client, film, _ = loaded
    act(client, 301, "remove")
    assert 301 in film.carrying("keep")


@pytest.mark.parametrize(
    "press, status",
    [
        ({"library": "music", "id": 101, "action": "add"}, 400),
        ({"library": "film", "id": 0, "action": "add"}, 400),
        ({"library": "film", "id": -5, "action": "add"}, 400),
        ({"library": "film", "id": 10**15, "action": "add"}, 400),
        ({"library": "film", "id": 101, "action": "delete"}, 400),
        ({"library": "film", "id": "101", "action": "add"}, 400),
        ({"library": "film", "id": True, "action": "add"}, 400),
        ({"library": "film", "id": 101, "action": "add", "tag": "cleanup-eligible"}, 400),
        ({"library": "film", "id": 101}, 400),
    ],
)
def test_a_malformed_press_is_refused_and_writes_nothing(loaded, press, status):
    _, client, film, tv = loaded
    done = client.post("/api/v1/allow", json=press)
    assert done.status_code == status and set(done.json()) == {"error"}
    assert film.writes() == [] and tv.writes() == []


def test_a_press_made_during_a_long_library_read_gives_up_and_never_lands(loaded, monkeypatch):
    db, client, film, _ = loaded
    monkeypatch.setattr(buttons, "PRESS_WAIT", 0.05)
    token = token_of(client, "film")
    with buttons.LOCK:  # the read holds it
        allow = act(client, 304, "remove")
        week = {
            action: client.post(
                "/api/v1/act",
                json={"library": "film", "id": 101, "action": action, "token": token},
            )
            for action in ("keep", "pass", "unmark")
        }
        page = client.post("/allow/act", data={"library": "film", "id": "304", "action": "remove"})
    for answer in (allow, *week.values()):
        assert answer.status_code == 503 and "Try again" in answer.json()["error"]
    assert page.status_code == 503
    assert film.writes() == [] and db.all("SELECT 1 FROM taps") == []
    assert act(client, 304, "remove").status_code == 200  # the lock was left free


def test_a_press_the_service_was_too_slow_for_is_not_sent(loaded, monkeypatch):
    db, client, film, _ = loaded
    monkeypatch.setattr(buttons, "PRESS_LIMIT", -1)  # the reads before the change took too long
    slow = act(client, 304, "remove")
    assert slow.status_code == 502 and "too slow" in slow.json()["error"]
    assert film.writes() == [] and db.all("SELECT 1 FROM taps") == []


def test_a_press_too_large_to_be_one_is_refused(loaded):
    _, client, film, _ = loaded
    press = '{"library": "film", "id": 101, "action": "add"' + " " * 5000 + "}"
    done = client.post("/api/v1/allow", content=press, headers={"content-type": "application/json"})
    assert done.status_code == 413 and set(done.json()) == {"error"}
    assert film.writes() == []


def test_a_search_right_after_a_press_shows_the_press(loaded):
    _, client, _, _ = loaded
    search = "?show=all&q=gator"  # a search reads the tags last read, not the service
    assert row(client, 101, search)["button"]["action"] == "add"
    act(client, 101, "add")
    assert row(client, 101, search)["button"]["action"] == "remove"


def test_a_press_from_another_site_is_refused(loaded):
    _, client, film, _ = loaded
    press = {"library": "film", "id": 101, "action": "add"}
    crossed = client.post("/api/v1/allow", json=press, headers={"origin": "https://evil.example"})
    assert crossed.status_code == 403 and film.writes() == []


def test_a_removal_the_service_did_not_apply_is_said_and_offers_no_button(loaded):
    _, client, film, _ = loaded
    film.ignore.add(304)
    done = act(client, 304, "remove")
    assert done.status_code >= 400 and done.json()["error"]
    fog = row(client, 304)
    assert fog["button"] is None and fog["note"].startswith("Removal not confirmed.")
    assert fog["note"] in words(client.get("/allow").text)


def test_a_removal_that_lands_late_gives_a_search_its_button_back(loaded):
    _, client, film, _ = loaded
    film.ignore.add(304)
    assert act(client, 304, "remove").status_code == 502
    assert row(client, 304, "?show=all&q=fog")["button"] is None
    film.tags["cleanup-keep"][1].discard(304)  # the service gets to it
    found = row(client, 304, "?show=all&q=fog")
    assert found["note"] == "Not on the allow list" and found["button"]["action"] == "add"


def test_a_service_that_does_not_answer_is_said_on_the_list_and_the_press(loaded):
    _, client, film, _ = loaded
    film.fail = OSError("connection refused")
    done = act(client, 101, "add")
    assert done.status_code == 502 and done.json()["error"].startswith("Not done")
    notices = listed(client)["notices"]
    assert [n["tone"] for n in notices] == ["bad"]
    assert notices[0]["text"] in words(client.get("/allow").text)


def test_the_allow_list_comes_a_page_at_a_time(loaded, monkeypatch):
    _, client, _, _ = loaded
    monkeypatch.setattr("curator.records.PER_PAGE", 2)
    first, second = listed(client), listed(client, "?page=2")
    assert (first["pages"], first["total"], second["page"]) == (2, 3, 2)
    assert len(first["items"]) == 2 and [i["id"] for i in second["items"]] == [202]
    assert client.get("/api/v1/allow?page=two").status_code == 400


def test_before_the_libraries_are_read_the_list_says_so(env):
    _, _, client, *_ = env
    body = listed(client)
    assert body["items"] == [] and body["empty"]["title"] in words(client.get("/allow").text)


def test_the_engine_runs_are_the_pages_runs(loaded):
    _, client, _, _ = loaded
    body, page = client.get("/api/v1/engine-runs").json(), words(client.get("/runs/engines").text)
    assert body["total"] == 2 and {i["library"] for i in body["items"]} == {"film", "tv"}
    for item in body["items"]:
        assert item["badges"][0]["text"] in page
        assert client.get(f"/api/v1/engine-runs/{item['library']}/{item['key']}").status_code == 200
    only = client.get("/api/v1/engine-runs?library=tv").json()["items"]
    assert [i["library"] for i in only] == ["tv"]


def test_a_runs_page_past_the_end_shows_the_last(loaded):
    _, client, _, _ = loaded
    first = client.get("/runs/engines").text.count('href="/run/')
    for page in (2, 99, 10**18):
        assert client.get(f"/runs/engines?page={page}").text.count('href="/run/') == first > 0
    assert client.get("/api/v1/engine-runs?page=9").json()["items"] == []


def test_a_run_shows_every_label_and_figure_of_its_page(loaded):
    _, client, _, _ = loaded
    for item in client.get("/api/v1/engine-runs").json()["items"]:
        body = client.get(f"/api/v1/engine-runs/{item['library']}/{item['key']}").json()
        raw = client.get(body["page"])
        assert raw.status_code == 200
        page = words(raw.text)
        assert body["title"] in page and body["deleted_title"] in page
        for section in body["sections"]:
            assert section["title"] in page and section["empty"] in page
            assert bool(section["facts"]) != bool(section["empty"]) or section["title"] == "Run"
            for fact in section["facts"]:
                assert f"{fact['label']} {fact['value']}" in page, fact
        # and the other way round: the page has no label the phone leaves out
        shown = {f["label"] for s in body["sections"] for f in s["facts"]}
        assert set(re.findall(r"<dt>([^<]+)</dt>", raw.text)) <= shown
        for gone in body["deleted"]:
            assert gone["title"] in page and gone["size"] in page
        assert all(n["text"] in page for n in body["notices"])
        assert words(body["digest"]).strip() in page


def test_a_blocked_run_says_so_first(loaded):
    _, client, _, _ = loaded
    doc = sample("film-v1") | {"blocks": ["Too few titles were read."]}
    doc["run_id"] = "blocked-run"
    assert publish(client, "film", doc).status_code == 200
    item = next(
        i
        for i in client.get("/api/v1/engine-runs?library=film").json()["items"]
        if any(b["text"] == "Blocked" for b in i["badges"])
    )
    body = client.get(f"/api/v1/engine-runs/film/{item['key']}").json()
    assert [n["tone"] for n in body["notices"]] == ["bad", "warn"]
    assert body["notices"][1]["text"] == "Too few titles were read."


def test_a_titles_history_is_its_page(loaded):
    _, client, _, _ = loaded
    act(client, 101, "add")
    act(client, 101, "remove")
    for library, item_id in (("film", 101), ("film", 301), ("tv", 202)):
        body = client.get(f"/api/v1/titles/{library}/{item_id}").json()
        raw = client.get(body["page"]).text
        page = words(raw)
        assert body["title"] in page and body["imdb_url"] in html.unescape(raw)
        assert body["overview"] in page
        for fact in body["standing"]:
            assert f"{fact['label']} {fact['value']}" in page, fact
        assert set(re.findall(r"<dt>([^<]+)</dt>", raw)) == {f["label"] for f in body["standing"]}
        assert [s["title"] for s in body["sections"]] == ["Verdicts", "Done to it", "Taps"]
        for section in body["sections"]:
            assert section["title"] in page and section["empty"] in page
            for entry in section["items"]:
                for key in ("title", "by", "text", "note"):
                    assert words(entry[key]).strip() in page, entry
    record = client.get("/api/v1/titles/film/101").json()
    # its button is the one a search of the allow list offers
    assert record["allow"] == row(client, 101, "?show=all&q=gator")
    taps = record["sections"][2]["items"]
    assert taps[0]["title"].startswith(("Added", "Removed"))


def test_what_nothing_knows_is_a_plain_404(loaded):
    _, client, _, _ = loaded
    for path in (
        "titles/film/999",
        "titles/film/0",
        "titles/music/101",
        "engine-runs/film/none",
        "engine-runs/music/x",
    ):
        r = client.get(f"/api/v1/{path}")
        assert r.status_code == 404 and set(r.json()) == {"error"}


def test_reading_the_records_writes_nothing(loaded):
    _, client, film, tv = loaded
    for path in ("allow", "allow?show=all&q=a", "engine-runs", "titles/film/101"):
        assert client.get(f"/api/v1/{path}").status_code == 200
    assert film.writes() == [] and tv.writes() == []
    assert set(allow.WHY) >= {"keep", "cleanup-keep", "bar"}
