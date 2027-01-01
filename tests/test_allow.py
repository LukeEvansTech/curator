"""The allow list: read from the services, why each title is on it, and cleanup-keep add and remove."""

from conftest import press, publish, read_now, sample
from curator import allow
from curator.arr import TagClient


def refreshed(env):
    _, db, client, film, tv = env
    assert read_now(client, follow_redirects=False).status_code == 303
    return db, client, film, tv


def test_reasons_follow_the_engines_rules():
    row = {"tags": [], "genres": [], "imdb_score": 6.5, "imdb_votes": 5000}
    assert allow.reasons("film", row) == ["bar"]
    assert allow.reasons("film", {**row, "imdb_votes": 4999}) == []
    assert allow.reasons("film", {**row, "imdb_score": 6.4}) == []
    assert allow.reasons("film", {**row, "imdb_score": None}) == []
    assert (
        allow.reasons("film", {**row, "tags": ["cleanup-eligible"]}) == []
    )  # switches the bar off
    assert allow.reasons("tv", {**row, "genres": ["Reality"]}) == []  # never for reality TV
    assert allow.reasons("film", {**row, "genres": ["Reality"]}) == ["bar"]
    assert allow.reasons("film", {**row, "tags": ["keep", "keep-review", "cleanup-keep"]}) == [
        "keep",
        "cleanup-keep",
        "keep-review",
        "bar",
    ]


def test_allow_list_shows_protected_titles_and_why(env):
    _, client, _, _ = refreshed(env)
    page = client.get("/allow").text
    assert "The Great Kettle Heist" in page  # keep tag and the bar
    assert "Fog Over Fenwick" in page  # cleanup-keep
    assert "The Slow Detective" in page  # TV, over the bar
    assert "Orbit of Small Hours" not in page  # over the bar but cleanup-eligible
    assert "Ninety Weddings in Ninety Days" not in page  # over the bar but Reality
    assert "Mega Gator" not in page
    assert "Mega Gator" in client.get("/allow?show=all&q=gator").text
    only = client.get("/allow?why=cleanup-keep").text
    assert "Fog Over Fenwick" in only and "Kettle" not in only
    assert "Kettle" not in client.get("/allow?library=tv").text
    # a search with LIKE wildcards matches them literally
    assert "Kettle" not in client.get("/allow?q=%25").text


def test_the_list_offers_remove_only_where_this_app_can_take_a_title_off(env):
    _, client, _, _ = refreshed(env)
    page = client.get("/allow").text
    assert 'value="add"' not in page  # nothing on the list needs adding to it
    by_hand = page.split("Added by hand")[1].split("Kept by the keep tag or the rating bar")[0]
    assert "Fog Over Fenwick" in by_hand and ">Remove from allow list</button>" in by_hand
    rest = page.split("Kept by the keep tag or the rating bar")[1]
    assert "The Great Kettle Heist" in rest and "The Slow Detective" in rest
    assert 'action="/allow/act"' not in rest  # the keep tag and the bar are not this app's to undo
    assert "Add a title</a>" in page and 'href="/allow?show=all"' in page


def test_a_list_cut_short_says_so_even_when_the_titles_added_by_hand_fill_it(env, monkeypatch):
    _, client, _, _ = refreshed(env)
    monkeypatch.setattr("curator.web.ALLOW_PAGE", 1)
    page = client.get("/allow").text
    assert "3 titles, the first 1 shown; narrow the search." in page
    assert "Fog Over Fenwick" in page and "The Great Kettle Heist" not in page


def test_add_a_title_searches_the_library_and_offers_only_what_changes_something(env):
    _, client, film, _ = refreshed(env)

    def found(q: str) -> str:
        page = client.get(f"/allow?show=all&q={q}").text
        results = page.split('<div class="panel">')[1]  # the one row, before the refresh form
        return results.split('<form method="post" action="/runs/now">')[0]

    blank = client.get("/allow?show=all").text
    assert "Search for a title, then add it." in blank and '<div class="item">' not in blank
    assert "Not on the allow list" in found("gator")
    assert ">Add to allow list</button>" in found("gator")
    assert "keep tag" in found("kettle") and "<form" not in found("kettle")  # safe for good
    # the rating bar protects only while the rating holds, so a lasting keep is worth offering
    assert "rating bar" in found("slow") and ">Keep forever</button>" in found("slow")
    back = "/allow?show=all&q=gator"
    r = client.post(
        "/allow/act",
        data={"library": "film", "id": "101", "action": "add", "back": back},
        follow_redirects=False,
    )
    assert r.headers["location"] == back and 101 in film.carrying("cleanup-keep")
    assert ">Remove from allow list</button>" in found("gator")  # undone where it was done
    assert "Nothing in the library matches" in client.get("/allow?show=all&q=zzzz").text
    # with the keep tag as well, taking cleanup-keep off leaves it listed, and the button says so
    film.tags["cleanup-keep"][1].add(301)
    assert ">Remove cleanup-keep</button>" in found("kettle")


def test_add_and_remove_cleanup_keep(env):
    db, client, film, _ = refreshed(env)
    back = "/allow?show=all&q=grandma"
    r = client.post(
        "/allow/act",
        data={"library": "film", "id": "303", "action": "add", "back": back},
        follow_redirects=False,
    )
    assert r.status_code == 303 and r.headers["location"] == back
    assert 303 in film.carrying("cleanup-keep")
    assert "Grandma&#39;s Spaceship" in client.get("/allow").text
    r = client.post(
        "/allow/act",
        data={"library": "film", "id": "303", "action": "remove"},
        follow_redirects=False,
    )
    assert r.status_code == 303 and 303 not in film.carrying("cleanup-keep")
    taps = db.all("SELECT action, added FROM taps ORDER BY id")
    assert [(t["action"], t["added"]) for t in taps] == [("allow-add", 1), ("allow-remove", 0)]
    # a cleanup-keep somebody set in Radarr can be removed here too, and nothing else is touched
    client.post("/allow/act", data={"library": "film", "id": "304", "action": "remove"})
    assert 304 not in film.carrying("cleanup-keep") and 301 in film.carrying("keep")


def test_allow_refusals(env):
    _, client, film, _ = refreshed(env)
    assert (
        client.post(
            "/allow/act", data={"library": "film", "id": "999", "action": "add"}
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/allow/act", data={"library": "film", "id": "301", "action": "keep"}
        ).status_code
        == 400
    )
    assert (
        client.post("/allow/act", data={"library": "x", "id": "301", "action": "add"}).status_code
        == 400
    )
    # an off-site redirect target is replaced by the allow list itself
    r = client.post(
        "/allow/act",
        data={"library": "film", "id": "303", "action": "add", "back": "//evil.example/allow"},
        follow_redirects=False,
    )
    assert r.headers["location"] == "/allow"
    assert all(b["tags"] == [2] for m, _, b in film.writes() if m == "PUT")  # only cleanup-keep


def test_removing_on_the_allow_list_closes_a_this_week_keep(env):
    _, db, client, _, _ = env
    publish(client, "film", sample("film-v1"))
    read_now(client)
    assert press(client, 101, "keep").status_code == 303
    client.post("/allow/act", data={"library": "film", "id": "101", "action": "remove"})
    assert (
        db.one("SELECT undo_note FROM taps WHERE page = 'week'")["undo_note"]
        == "removed on the allow list"
    )
    assert press(client, 101, "undo").status_code == 409


def test_a_failed_read_keeps_the_last_good_copy_and_says_so(env):
    db, client, film, _ = refreshed(env)
    film.fail = OSError("down")
    read_now(client)
    assert db.one("SELECT count(*) AS n FROM catalogue WHERE library = 'film'")["n"] == 6
    assert "failed: Radarr could not be reached" in client.get("/allow").text
    assert 'curator_allow_refresh_ok{library="film"} 0' in client.get("/metrics").text


def test_an_empty_read_keeps_the_last_copy_and_undo_until_the_library_recovers(env):
    db, client, film, tv = refreshed(env)
    publish(client, "film", sample("film-v1"))
    assert press(client, 101, "keep").status_code == 303
    query = "SELECT * FROM catalogue WHERE library = 'film' ORDER BY id"
    saved = db.all(query)
    titles, film.titles = film.titles, []
    tv.titles.pop()
    read_now(client)
    assert db.all(query) == saved
    assert db.get("allow_refresh:film", {})["ok"] is False
    last = db.one("SELECT status, listings FROM fk_runs ORDER BY id DESC LIMIT 1")
    assert (last["status"], last["listings"]) == ("partial", 1)
    assert db.one("SELECT count(*) AS n FROM catalogue WHERE library = 'tv'")["n"] == 1

    film.titles = titles
    read_now(client)
    assert db.get("allow_refresh:film", {})["ok"] is True
    assert press(client, 101, "undo").status_code == 303
    assert 101 not in film.carrying("cleanup-keep")


def test_an_empty_first_read_is_valid_without_anything_to_lose(env):
    _, db, client, film, _ = env
    film.titles.clear()
    read_now(client)
    assert db.get("allow_refresh:film", {})["ok"] is True
    assert db.one("SELECT status FROM fk_runs")["status"] == "success"


def test_an_empty_read_keeps_a_cached_library_even_without_presses(env):
    db, client, _, tv = refreshed(env)
    tv.titles.clear()
    read_now(client)
    assert db.one("SELECT count(*) AS n FROM catalogue WHERE library = 'tv'")["n"] == 2
    assert db.get("allow_refresh:tv", {})["ok"] is False
    assert db.get("allow_refresh:film", {})["ok"] is True


def test_a_press_can_precede_the_first_library_read(env):
    _, db, client, film, _ = env
    publish(client, "film", sample("film-v1"))
    assert press(client, 101, "keep").status_code == 303
    film.titles.clear()
    read_now(client)
    assert db.get("allow_refresh:film", {})["ok"] is False
    assert press(client, 101, "undo").status_code == 303
    assert 101 not in film.carrying("cleanup-keep")


def test_an_empty_read_cannot_confirm_a_pending_removal(env):
    _, db, client, film, _ = env
    publish(client, "film", sample("film-v1"))
    assert press(client, 101, "keep").status_code == 303
    film.ignore.add(101)
    assert press(client, 101, "undo").status_code == 502
    film.titles.clear()
    read_now(client)
    assert allow.removals(db, "film") == {101: "cleanup-keep"}


def test_refresh_shares_the_lock_with_tag_changes():
    from curator import buttons

    assert allow.LOCK is buttons.LOCK


def test_a_pending_keep_confirmed_later_joins_the_allow_list(env):
    _, _, client, film, _ = env
    publish(client, "film", sample("film-v1"))
    read_now(client)
    film.ignore.add(101)
    assert press(client, 101, "keep").status_code == 502
    film.ignore.clear()
    film.tags["cleanup-keep"][1].add(101)  # it lands
    client.get("/")  # a page load confirms it
    assert "Mega Gator vs. Lava Bear" in client.get("/allow").text


def test_allow_list_shows_live_decision_tags_without_a_full_refresh(env):
    _, client, film, _ = refreshed(env)
    film.ignore.add(303)
    r = client.post("/allow/act", data={"library": "film", "id": "303", "action": "add"})
    assert r.status_code == 502  # taken, not seen
    assert "Grandma" not in client.get("/allow").text
    film.ignore.clear()
    film.tags["cleanup-keep"][1].add(303)  # it lands
    assert "Grandma" in client.get("/allow").text  # a reload shows it, no refresh needed
    film.tags["cleanup-keep"][1].discard(304)  # removed in Radarr
    assert "Fog Over Fenwick" not in client.get("/allow").text


def test_a_search_read_that_a_press_overtakes_is_not_kept(env, monkeypatch):
    _, client, _, _ = refreshed(env)
    read, pressed = TagClient.tagged, []

    def overtaken(self):
        tags = read(self)
        if not pressed:
            pressed.append(True)  # the press's own reads, and later pages', are ordinary
            data = {"library": "film", "id": "303", "action": "add"}
            reply = client.post("/allow/act", data=data, follow_redirects=False)
            pressed.append(reply.status_code)
        return tags

    monkeypatch.setattr(TagClient, "tagged", overtaken)
    typed = {"Sec-Fetch-Dest": "empty"}  # a search as it is typed: no lock, and the last tags do
    client.get("/allow", headers=typed)
    assert pressed == [True, 303]
    assert (
        "Grandma" in client.get("/allow", headers=typed).text
    )  # not the tags from before the press


def test_an_unconfirmed_allow_list_removal_releases_a_this_week_keep(env):
    _, db, client, film, _ = env
    publish(client, "film", sample("film-v1"))
    read_now(client)
    assert press(client, 101, "keep").status_code == 303
    film.ignore.add(101)
    r = client.post("/allow/act", data={"library": "film", "id": "101", "action": "remove"})
    assert r.status_code == 502
    film.ignore.clear()
    note = db.one("SELECT undo_note FROM taps WHERE page = 'week'")["undo_note"]
    assert note == "removal on the allow list not confirmed"
    assert press(client, 101, "undo").status_code == 409


def test_pages_say_when_live_tags_could_not_be_read(env):
    _, client, film, _ = refreshed(env)
    film.fail = OSError("down")
    page = client.get("/allow").text
    assert "Radarr could not be read just now." in page
    assert "Tags as last read" in client.get("/title/film/301").text
    film.fail = None
    assert "Tags now" in client.get("/title/film/301").text
