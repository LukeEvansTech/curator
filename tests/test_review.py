"""One at a time: each press answers the title on screen and the next one is drawn."""

import json

from conftest import HOSTILE, own, publish, sample
from curator import review
from curator.migrate import open_db

NEXT_WEEK = {"generated_at": "2026-11-22T08:00:00+00:00", "run_id": "run-20261122T080000-f1lm02"}


def setup(env):
    _, db, client, film, tv = env
    assert publish(client, "film", sample("film-v1")).status_code == 200
    assert publish(client, "tv", sample("tv-v2")).status_code == 200
    return db, client, film, tv


def url(scope: str = "") -> str:
    return f"/review?scope={scope}" if scope else "/review"


def fields(page: str) -> dict[str, str]:
    """What the answers under the title on screen send back with a press."""
    form = page.split('aria-label="Answers"')[1].split("</form>")[0]
    names = ("library", "id", "token", "scope")
    return {name: form.split(f'name="{name}" value="')[1].split('"')[0] for name in names}


def asked(client, scope: str = "") -> tuple[str, int] | None:
    """The title the page is asking about, or None when it asks about nothing."""
    page = client.get(url(scope)).text
    if 'aria-label="Answers"' not in page:
        return None
    sent = fields(page)
    return sent["library"], int(sent["id"])


def press(client, action: str, scope: str = "", **over):
    sent = {**fields(client.get(url(scope)).text), "action": action, **over}
    return client.post("/review/act", data=sent, follow_redirects=False)


def labels(page: str) -> list[str]:
    form = page.split('aria-label="Answers"')[1].split("</form>")[0]
    return [part.split("</button>")[0].split(">")[-1] for part in form.split("<button")[1:]]


def test_it_asks_about_the_first_title_due_with_its_poster_and_buttons(env):
    _, client, *_ = setup(env)
    week = client.get("/").text
    strip = week.split('<nav class="filter-links"')[1].split("</nav>")[0]
    assert 'href="/review"' in strip and 'Review <b class="num">6</b>' in strip
    r = client.get("/review")
    page = r.text
    assert r.headers["content-security-policy"].startswith("default-src 'none'")
    assert "<script" not in own(page)
    assert asked(client) == ("film", 101)
    assert "Mega Gator vs. Lava Bear" in page and "Straight-to-video" in page
    assert 'src="/poster/film/101"' in page
    assert "0 of 6 done" in page
    assert labels(page) == ["Keep", "Let it go", "Decide later · still goes next run"]


def test_keep_tags_the_title_and_draws_the_next(env):
    db, client, film, _ = setup(env)
    r = press(client, "keep")
    assert r.status_code == 303 and r.headers["location"] == "/review?last=film-101"
    assert 101 in film.carrying("cleanup-keep")
    tap = db.one("SELECT item_id, tag, page FROM taps")
    assert tuple(tap) == (101, "cleanup-keep", "week")  # the same press This week makes
    page = client.get(r.headers["location"]).text
    assert fields(page)["id"] == "102" and "1 of 6 done" in page
    said = page.split('aria-label="Last answer"')[1].split("</form>")[0]
    assert (
        '<span class="badge ok">Kept</span> <span>Mega Gator vs. Lava Bear' in said
        and 'value="undo"' in said
    )
    # and This week shows the same answer
    card = client.get("/").text.split('id="film-101"')[1].split("\n</div>")[0]
    assert "Kept. It will not be deleted." in card


def test_let_it_go_changes_no_tag_and_is_not_asked_twice(env):
    db, client, film, _ = setup(env)
    r = press(client, "pass")
    assert r.status_code == 303 and r.headers["location"] == "/review?last=film-101"
    assert film.writes() == [] and db.one("SELECT count(*) AS n FROM taps")["n"] == 0
    mark = db.one("SELECT item_id, mark, section FROM reviews")
    assert tuple(mark) == (101, "pass", "going")
    page = client.get(r.headers["location"]).text
    assert (
        '<span class="badge">Left to go</span> <span>Mega Gator vs. Lava Bear' in page
        and 'value="unmark"' in page
    )
    assert asked(client) == ("film", 102)
    # next week's list still means to delete it, so the answer stands
    assert publish(client, "film", {**sample("film-v1"), **NEXT_WEEK}).status_code == 200
    assert asked(client) == ("film", 102)


def test_a_pass_is_asked_again_once_the_list_changes_its_mind(env):
    _, client, *_ = setup(env)
    assert asked(client, "kept") == ("film", 105)
    assert labels(client.get(url("kept")).text) == [
        "Fine for a year",
        "Delete instead",
        "Decide later",
    ]
    assert press(client, "pass", "kept").headers["location"] == "/review?scope=kept&last=film-105"
    assert asked(client, "kept") == ("tv", 202)
    # a year on the judge turns on it: agreeing to keep it was not agreeing to this
    doc = {**sample("film-v1"), **NEXT_WEEK}
    doc["going"] = [{**doc["kept"][0], "actions": ["keep"]}]
    doc["kept"] = []
    assert publish(client, "film", doc).status_code == 200
    assert asked(client) == ("film", 105)


def test_a_pass_answers_one_proposal_not_every_later_one(env):
    _, client, *_ = setup(env)
    assert press(client, "pass").status_code == 303 and asked(client) == ("film", 102)
    first = sample("film-v1")
    # the judge keeps it for a while, then proposes its deletion a second time
    kept = {**first, "generated_at": "2026-11-22T08:00:00+00:00", "run_id": "run-2"}
    kept["kept"] = first["kept"] + [{**first["going"][0], "actions": ["delete"]}]
    kept["going"] = first["going"][1:]
    assert publish(client, "film", kept).status_code == 200
    again = {**first, "generated_at": "2026-11-29T08:00:00+00:00", "run_id": "run-3"}
    again["going"] = [{**first["going"][0], "proposed_at": "2026-11-28T08:00:00+00:00"}]
    again["going"] += first["going"][1:]
    assert publish(client, "film", again).status_code == 200
    assert asked(client) == ("film", 101)


def test_a_pass_still_answers_a_proposal_that_lapsed_and_came_back_with_a_new_date(env):
    _, client, *_ = setup(env)
    assert press(client, "pass").status_code == 303 and asked(client) == ("film", 102)
    first = sample("film-v1")
    again = {**first, "generated_at": "2026-11-29T08:00:00+00:00", "run_id": "run-2"}
    again["going"] = [{**first["going"][0], "proposed_at": "2026-11-28T08:00:00+00:00"}]
    again["going"] += first["going"][1:]
    assert publish(client, "film", again).status_code == 200
    assert asked(client) == ("film", 102)


def test_a_pass_from_before_the_judge_kept_the_title_is_dropped_at_start(env):
    db, client, *_ = setup(env)
    assert press(client, "pass").status_code == 303 and asked(client) == ("film", 102)
    mark = dict(db.one("SELECT * FROM reviews WHERE library = 'film' AND item_id = 101"))
    first = sample("film-v1")
    kept = {**first, "generated_at": "2026-11-22T08:00:00+00:00", "run_id": "run-2"}
    kept["kept"] = first["kept"] + [{**first["going"][0], "actions": ["delete"]}]
    kept["going"] = first["going"][1:]
    assert publish(client, "film", kept).status_code == 200
    # as an older version left it: the pass still on record after the keep
    db.run(
        "INSERT INTO reviews (library, item_id, mark, section, proposed_at, document_id, at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        *(
            mark[k]
            for k in ("library", "item_id", "mark", "section", "proposed_at", "document_id", "at")
        ),
    )
    open_db(db.path)
    assert db.one("SELECT 1 FROM reviews WHERE library = 'film' AND item_id = 101") is None


def tied(run: str, section: str, cap: int = 5) -> dict:
    """A document of one shared moment that lists title 101 under `section`."""
    doc = {**sample("film-v1"), "run_id": run, "cap": cap}
    first, *rest = doc["going"]
    if section == "kept":
        doc["going"], doc["kept"] = rest, [{**first, "actions": ["delete"]}, *doc["kept"]]
    return doc


def has_pass(db) -> bool:
    return db.one("SELECT 1 FROM reviews WHERE item_id = 101 AND mark = 'pass'") is not None


def test_a_pass_outlives_a_later_document_of_the_same_moment_that_says_the_same(env):
    _, db, client, *_ = env
    assert publish(client, "film", tied("run-1", "kept")).status_code == 200
    assert publish(client, "film", tied("run-2", "going")).status_code == 200
    assert asked(client) == ("film", 101) and press(client, "pass").status_code == 303
    assert publish(client, "film", tied("run-3", "going", cap=6)).status_code == 200
    assert has_pass(db)
    open_db(db.path)
    assert has_pass(db) and asked(client) == ("film", 102)


def test_a_pass_ends_when_a_later_document_of_the_same_moment_keeps_the_title(env):
    _, db, client, *_ = env
    assert publish(client, "film", tied("run-1", "kept")).status_code == 200
    assert publish(client, "film", tied("run-2", "going")).status_code == 200
    assert press(client, "pass").status_code == 303 and has_pass(db)
    assert publish(client, "film", tied("run-3", "kept", cap=6)).status_code == 200
    assert not has_pass(db)


def test_an_older_database_learns_which_document_began_a_verdict_unless_two_could_have(env):
    _, db, client, *_ = env
    assert publish(client, "film", tied("run-1", "kept")).status_code == 200
    assert publish(client, "film", tied("run-2", "going")).status_code == 200
    assert press(client, "pass").status_code == 303
    assert publish(client, "film", {**tied("run-3", "kept"), **NEXT_WEEK}).status_code == 200
    assert publish(client, "tv", sample("tv-v2")).status_code == 200
    mark = "INSERT INTO reviews (library, item_id, mark, section, document_id)"
    db.run("DELETE FROM reviews")
    db.run(f"{mark} VALUES ('film', 101, 'pass', 'going', 2)")
    db.run("DELETE FROM verdicts WHERE first_document = 3")  # as before the third document
    db.run("ALTER TABLE verdicts DROP COLUMN first_document")
    for _ in range(2):
        open_db(db.path)
        began = "SELECT DISTINCT first_document AS d FROM verdicts WHERE library = ?"
        assert [r["d"] for r in db.all(began, "film")] == [None]
        assert [r["d"] for r in db.all(began, "tv")] == [4]
        assert has_pass(db)  # a tie alone does not end it


def test_a_keep_from_this_week_answers_over_a_pass_and_undo_asks_again(env):
    db, client, film, _ = setup(env)
    assert press(client, "pass").status_code == 303 and asked(client) == ("film", 102)
    token = fields(client.get("/review").text)["token"]
    sent = {"library": "film", "id": "101", "token": token}
    r = client.post("/act", data={**sent, "action": "keep"}, follow_redirects=False)
    assert r.status_code == 303 and 101 in film.carrying("cleanup-keep")
    assert db.one("SELECT count(*) AS n FROM reviews")["n"] == 0
    r = client.post("/act", data={**sent, "action": "undo"}, follow_redirects=False)
    assert r.status_code == 303 and asked(client) == ("film", 101)


def test_a_keep_the_service_refuses_leaves_the_earlier_answer_alone(env, monkeypatch):
    import io
    import urllib.error

    db, client, film, _ = setup(env)
    assert press(client, "pass").status_code == 303
    token = fields(client.get("/review").text)["token"]
    real_open = film.open

    def refuse_put(request, timeout=None):
        if request.get_method() == "PUT":
            raise urllib.error.HTTPError(request.full_url, 500, "boom", None, io.BytesIO())  # type: ignore[arg-type]
        return real_open(request, timeout)

    monkeypatch.setattr(film, "open", refuse_put)
    sent = {"library": "film", "id": "101", "action": "keep", "token": token}
    assert client.post("/act", data=sent).status_code == 502
    assert db.one("SELECT mark FROM reviews WHERE item_id = 101")["mark"] == "pass"
    assert asked(client) == ("film", 102)  # "Not done" left the title as it was: let go


def test_a_dry_run_says_so_on_every_title_it_asks_about(env):
    _, client, *_ = setup(env)
    assert "Dry run." not in client.get(url("kept")).text  # the film list acts
    assert press(client, "pass", "kept").status_code == 303
    page = client.get(url("kept")).text  # on to television, whose list is a rehearsal
    assert fields(page)["library"] == "tv"
    assert ">Dry run. Nothing is deleted yet; the buttons still set real tags.</p>" in page


def test_decide_later_cannot_promise_deletion_without_live_tags(env):
    _, client, film, _ = setup(env)
    film.tags["cleanup-keep"][1].add(101)  # set outside Curator
    film.fail = OSError("down")
    assert labels(client.get("/review").text)[-1] == "Decide later · could still go next run"
    assert press(client, "later").status_code == 303
    assert "Put off · could still go next run" in client.get("/review?last=film-101").text
    assert film.writes() == []


def test_decide_later_respects_an_external_keep_and_a_dry_run():
    item = {"id": 101}
    view = {"doc": {"mode": "dry-run"}, "live": None}
    assert review.later_note(view, item, "going", "wait") == " · could still go in a live run"
    view["live"] = {"cleanup-keep": set()}
    assert review.later_note(view, item, "going", "wait") == " · would still go in a live run"
    view["live"] = {"cleanup-keep": {101}}
    assert not review.later_note(view, item, "going", "sent")
    view["doc"] = {"mode": "act"}
    assert not review.later_note(view, item, "going", "keep")


def test_decide_later_goes_to_the_end_and_comes_back(env):
    db, client, film, _ = setup(env)
    assert press(client, "later").headers["location"] == "/review?last=film-101"
    page = client.get("/review?last=film-101").text
    assert (
        '<span class="badge">Put off · still goes next run</span> <span>Mega Gator vs. Lava Bear'
        in page
    )
    assert "0 of 6 done · 1 put off" in page and fields(page)["id"] == "102"
    for _ in range(5):
        assert press(client, "pass").status_code == 303
    assert film.writes() == []
    done = client.get("/review").text
    assert asked(client) is None
    assert "5 of 6 answered" in done and "Go through the 1 put off" in done
    assert "does not hold it back" in done
    assert 'Review <b class="num">1</b>' in client.get("/").text  # still one to answer
    r = client.post("/review/again", data={"scope": "due"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/review"
    assert asked(client) == ("film", 101)
    # a put-off lasts for the list it was made on: the next list asks again without being told
    assert press(client, "later").status_code == 303 and asked(client) is None
    assert publish(client, "film", {**sample("film-v1"), **NEXT_WEEK}).status_code == 200
    assert asked(client) == ("film", 101)
    assert db.one("SELECT count(*) AS n FROM reviews WHERE mark = 'pass'")["n"] == 5


def test_undo_takes_the_last_answer_back(env):
    db, client, film, _ = setup(env)
    token = fields(client.get("/review").text)["token"]
    sent = {"library": "film", "id": "101", "token": token, "scope": "due"}
    assert press(client, "keep").status_code == 303
    for _ in range(2):  # the second press of Undo finds nothing left to take back
        r = client.post("/review/act", data={**sent, "action": "undo"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/review"
    assert 101 not in film.carrying("cleanup-keep") and asked(client) == ("film", 101)
    assert len(film.writes()) == 2
    assert press(client, "pass").status_code == 303 and asked(client) == ("film", 102)
    r = client.post("/review/act", data={**sent, "action": "unmark"}, follow_redirects=False)
    assert r.status_code == 303 and asked(client) == ("film", 101)
    assert db.one("SELECT count(*) AS n FROM reviews")["n"] == 0


def test_a_keep_the_service_never_shows_is_not_an_answer(env):
    db, client, film, _ = setup(env)
    film.ignore.add(101)  # Radarr takes the change and never applies it
    sent = {**fields(client.get("/review").text), "action": "keep"}
    r = client.post("/review/act", data=sent)
    assert r.status_code == 502 and "the tag did not land" in r.text
    assert 'href="/review">Back to the review</a>' in r.text
    # a second press does not pass for done while the first is still unconfirmed
    r = client.post("/review/act", data=sent)
    assert r.status_code == 409 and "Still waiting for the service" in r.text
    page = client.get("/review?last=film-101").text
    assert fields(page)["id"] == "102" and "0 of 6 done · 1 not shown yet" in page
    assert '<span class="badge">Sent, not shown yet</span> <span>Mega Gator vs. Lava Bear' in page
    for _ in range(5):
        assert press(client, "pass").status_code == 303
    done = client.get("/review").text
    assert "All 6 answered" not in done and "5 of 6 answered" in done
    assert (
        ">1 not shown yet. The service took a tag" in done
        and '<span class="label">Kept</span><span class="value num">0</span>' in done
    )
    assert 'Review <b class="num">1</b>' in client.get("/").text
    # once the wait is over the press is given up, and the title is asked about again
    db.run("UPDATE taps SET at = '2026-01-01T00:00:00Z'")
    assert asked(client) == ("film", 101)


def test_a_tag_answers_over_an_earlier_pass(env):
    db, client, film, _ = setup(env)
    token = fields(client.get("/review").text)["token"]
    sent = {"library": "film", "id": "101", "token": token, "scope": "due"}
    assert press(client, "pass").status_code == 303
    r = client.post("/review/act", data={**sent, "action": "keep"}, follow_redirects=False)
    assert r.status_code == 303 and 101 in film.carrying("cleanup-keep")
    assert db.one("SELECT count(*) AS n FROM reviews")["n"] == 0


def test_a_second_press_of_the_same_button_is_harmless(env):
    _, client, film, _ = setup(env)
    sent = {**fields(client.get("/review").text), "action": "keep"}
    for _ in range(2):  # a double tap sends the same form twice
        r = client.post("/review/act", data=sent, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/review?last=film-101"
    assert len(film.writes()) == 1 and asked(client) == ("film", 102)
    sent = {**fields(client.get("/review").text), "action": "pass"}
    for _ in range(2):
        assert client.post("/review/act", data=sent, follow_redirects=False).status_code == 303
    assert asked(client) == ("film", 103)


def test_a_title_tagged_elsewhere_is_not_asked_about(env):
    _, client, film, _ = setup(env)
    film.tags["cleanup-keep"][1].add(101)  # kept in Radarr itself
    film.tags["cleanup-eligible"][1].add(102)  # and one marked for deletion there
    page = client.get("/review").text
    assert fields(page)["id"] == "103" and "2 of 6 done" in page
    # said back if asked, but a tag this app did not add is not its to take off
    said = client.get("/review?last=film-101").text.split('aria-label="Last answer"')[1]
    assert "Kept</span>" in said.split("</form>")[0] and "<button" not in said.split("</form>")[0]


def test_refusals(env):
    _, client, film, _ = setup(env)
    sent = fields(client.get("/review").text)
    r = client.post("/review/act", data={**sent, "action": "keep", "token": "stale"})
    assert r.status_code == 409 and "The list has changed" in r.text
    assert 'href="/review">Back to the review</a>' in r.text
    r = client.post("/review/act", data={**sent, "action": "pass", "token": "stale"})
    assert r.status_code == 409
    assert client.post("/review/act", data={**sent, "action": "purge"}).status_code == 400
    assert (
        client.post("/review/act", data={**sent, "action": "pass", "id": "999"}).status_code == 404
    )
    assert (
        client.post("/review/act", data={**sent, "action": "unmark", "id": "999"}).status_code
        == 404
    )
    assert (
        client.post("/review/act", data={**sent, "action": "pass", "library": "music"}).status_code
        == 400
    )
    assert client.post("/review/act", data={**sent, "action": "pass", "id": "x"}).status_code == 400
    # the list does not offer Delete instead for a title that is going
    assert client.post("/review/act", data={**sent, "action": "delete"}).status_code == 403
    r = client.post(
        "/review/act", data={**sent, "action": "pass"}, headers={"origin": "https://elsewhere.test"}
    )
    assert r.status_code == 403
    assert film.writes() == [] and asked(client) == ("film", 101)
    assert client.get("/review?scope=nonsense&last=<b>-9").status_code == 200


def test_the_kept_list_offers_every_answer_in_the_same_places(env):
    _, _, client, film, _ = env
    doc = sample("film-v1")
    doc["kept"][0]["actions"] = ["keep", "delete"]
    assert publish(client, "film", doc).status_code == 200
    page = client.get(url("kept")).text
    assert labels(page) == ["Keep forever", "Delete instead", "Fine for a year", "Decide later"]
    assert "<dd>Films</dd>" in page and "Kept for a year</span>" in page
    r = press(client, "delete", "kept")
    assert r.headers["location"] == "/review?scope=kept&last=film-105"
    assert 105 in film.carrying("cleanup-eligible")
    said = client.get(r.headers["location"]).text.split('aria-label="Last answer"')[1]
    assert '<span class="badge bad">Marked for deletion</span>' in said.split("</form>")[0]
    assert 'name="scope" value="kept"' in said.split("</form>")[0]


def test_needs_you_and_later_titles_get_their_own_words(env):
    _, client, *_ = setup(env)
    for _ in range(3):
        assert press(client, "pass").status_code == 303
    page = client.get("/review").text
    assert fields(page)["id"] == "106" and "<dd>Films</dd>" in page and "Needs you</span>" in page
    assert labels(page) == ["Keep", "Delete instead", "Leave it", "Decide later · waits for you"]
    assert press(client, "pass").status_code == 303
    assert labels(client.get("/review").text) == [
        "Keep",
        "Leave it",
        "Decide later · waits for you",
    ]
    later = client.get(url("later")).text
    assert fields(later)["id"] == "104" and "<dd>Films</dd>" in later and "Later</span>" in later
    assert labels(later) == ["Keep", "Let it go", "Decide later"]


def test_the_end_says_what_was_answered_and_what_is_left(env):
    _, _, client, *_ = env
    empty = client.get("/review").text
    assert "Nothing to go through yet" in empty and 'aria-label="Answers"' not in empty
    setup(env)
    assert press(client, "keep").status_code == 303
    for _ in range(5):
        assert press(client, "pass").status_code == 303
    done = client.get("/review").text
    assert (
        "All 6 answered" in done
        and '<span class="label">Kept</span><span class="value num">1</span>' in done
    )
    assert 'href="/review?scope=later">Later</a></b><small><span class="num">1</span> left' in done
    assert (
        'href="/review?scope=kept">Being kept for a year</a></b><small><span class="num">2</span> left'
        in done
    )
    assert 'Review <b class="num">0</b>' in client.get("/").text


def test_hostile_text_is_escaped(env):
    _, _, client, *_ = env
    doc = sample("film-v1")
    for item in doc["going"]:
        item.update(title=HOSTILE, reason=HOSTILE, overview=HOSTILE, requested_by=HOSTILE)
    assert publish(client, "film", doc).status_code == 200
    assert press(client, "pass").status_code == 303
    page = client.get("/review?last=film-101").text
    assert "<script>alert(1)" not in page and "<img src=x" not in page
    assert page.count("&lt;script&gt;") >= 4  # the answer said back, then the next title's text


def headline(client) -> tuple[int, str]:
    """The first library's big count on This week, and the line under it."""
    lead = client.get("/").text.split('<span class="value num">')[1]
    return int(lead.split("</span>")[0]), lead.split('<span class="label">')[1].split("</span>")[0]


def test_a_kept_title_leaves_the_headline_count(env):
    _, client, _, _ = setup(env)
    before, line = headline(client)
    assert before and "kept by you" not in line
    assert press(client, "keep").status_code == 303
    after, line = headline(client)
    assert after == before - 1 and "1 kept by you" in line
    assert press(client, "pass").status_code == 303  # letting one go changes nothing
    assert headline(client)[0] == after


def answer_enough(db, film, kept_votes: int, gone_votes: int) -> None:
    """Forty answered films on record: ten kept on `kept_votes`, thirty let go on `gone_votes`."""
    number, held = film.tags.get("cleanup-keep", (len(film.tags) + 1, set()))
    film.tags["cleanup-keep"] = (number, held | set(range(9000, 9010)))  # the keeps' tags stand
    for n in range(40):
        item_id, kept = 9000 + n, n < 10
        db.run(
            "INSERT INTO titles (library, id, title, year, imdb_score, imdb_votes, first_seen,"
            " last_seen, document_id) VALUES ('film', ?, ?, 2020, 6.2, ?, 'x', 'x', 1)",
            item_id,
            f"Answered {n}",
            kept_votes if kept else gone_votes,
        )
        db.run(
            "INSERT INTO verdicts (library, item_id, section, verdict, by, reason, proposed_at,"
            " due_at, simulated, first_run, last_run, first_seen, last_seen) VALUES"
            " ('film', ?, 'going', 'delete', 'judge', 'r', 'x', 'x', 0, 'x', 'x', '2000', 'x')",
            item_id,
        )
        if kept:
            db.run(
                "INSERT INTO taps (library, item_id, page, action, tag, added)"
                " VALUES ('film', ?, 'week', 'keep', 'cleanup-keep', 1)",
                item_id,
            )
        else:
            db.run(
                "INSERT INTO reviews (library, item_id, mark, section, document_id)"
                " VALUES ('film', ?, 'pass', 'going', 1)",
                item_id,
            )


def test_with_answers_enough_the_likeliest_keep_is_asked_first(env):
    _, db, client, film, _ = env
    setup(env)
    first = client.get("/api/v1/review").json()["entries"]
    assert all(e["kept_alike"] is None for e in first)
    plain = [e["id"] for e in first if e["library"] == "film" and e["section"] == "going"]
    last = plain[-1]
    doc = db.one("SELECT id, doc FROM documents WHERE library = 'film' ORDER BY id DESC LIMIT 1")
    body = json.loads(doc["doc"])
    for section in ("going", "needs_you", "later"):
        for item in body[section]:
            item["imdb_votes"] = 200_000 if item["id"] == last else 1_000
    db.run("UPDATE documents SET doc = ? WHERE id = ?", json.dumps(body), doc["id"])
    answer_enough(db, film, kept_votes=200_000, gone_votes=1_000)

    entries = [e for e in client.get("/api/v1/review").json()["entries"] if e["library"] == "film"]
    going = [e for e in entries if e["section"] == "going"]
    assert going[0]["id"] == last
    assert going[0]["kept_alike"] == [10, 30] and going[-1]["kept_alike"] == [0, 30]
    assert [e["id"] for e in going[1:]] == plain[:-1]  # ties stay in the list's own order
    assert going[0]["facts"][-1] == "You kept 10 of the 30 answered titles most like this"
    assert all(e["kept_alike"] is None for e in entries if e["section"] == "needs_you")
    page = client.get(url()).text
    assert f'/title/film/{last}"' in page
    assert '<p class="muted">You kept 10 of the 30 answered titles most like this</p>' in page


def test_a_fault_in_the_estimate_leaves_the_list_in_its_own_order(env):
    _, db, client, film, _ = env
    setup(env)
    plain = [e["id"] for e in client.get("/api/v1/review").json()["entries"]]
    answer_enough(db, film, kept_votes=200_000, gone_votes=1_000)
    db.run("UPDATE catalogue SET genres = 'not json'")
    db.run(
        "INSERT OR REPLACE INTO catalogue (library, id, title, genres, tags, slug)"
        " VALUES ('film', 9000, 'Answered 0', 'not json', '[]', 'answered-0')"
    )
    body = client.get("/api/v1/review").json()
    assert [e["id"] for e in body["entries"]] == plain
    assert all(e["kept_alike"] is None for e in body["entries"])
    assert client.get(url()).status_code == 200
