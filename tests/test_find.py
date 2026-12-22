"""The search boxes: over the rows on This week, and on the server for the lists cut into pages."""

import pytest
from conftest import press, publish, read_now, sample
from curator.arr import TagClient


@pytest.fixture
def gone(env):
    """120 deletions, largest first, so the last ones sit past the first page."""
    _, db, client, *_ = env
    for i in range(1, 121):
        last = i == 120
        db.run(
            "INSERT INTO actions (library, item_id, kind, title, year, size_gb, at, run_key, reason)"
            " VALUES ('film', ?, 'deleted', ?, ?, ?, '2026-11-01T08:00:00+00:00', 'r', ?)",
            i,
            "Amélie's Kettle" if last else f"Filler Film {i:03d}",
            1987 if last else 2001,
            1000 - i,
            "Nobody finished it" if last else "",
        )
    return client


@pytest.mark.parametrize("q", ["amelie", "KETTLE amélie", "finished 1987"])
def test_a_deletion_past_the_first_page_is_found(gone, q):
    assert "Kettle" not in gone.get("/deleted").text
    page = gone.get("/deleted", params={"q": q}).text
    assert "Kettle" in page and "Filler" not in page
    assert "120 deleted in all" in page  # the totals are of every deletion
    answer = gone.get("/api/v1/deleted", params={"q": q, "library": "film"}).json()
    assert [row["title"] for row in answer["items"]] == ["Amélie's Kettle"]
    assert answer["total"] == 1 and answer["summary"] == f"1 matching “{q}”"


def test_every_typed_word_must_match_and_no_match_says_so(gone):
    page = gone.get("/deleted?q=kettle+filler").text
    assert "Nothing deleted matches “kettle filler”" in page
    assert 'id="results"' in page  # what the live search swaps
    answer = gone.get("/api/v1/deleted?q=kettle+filler").json()
    assert answer["items"] == [] and "kettle filler" in answer["empty"]["title"]


def test_each_folded_list_goes_with_its_last_match(env):
    _, _, client, *_ = env
    publish(client, "film", sample("film-v1"))
    page = client.get("/").text
    # the shared style spaces a fold only as the panel's own child
    assert page.count('<section class="panel" data-find-group><details class="fold">') == 3
    assert "/static/folds.js?v=" in page and client.get("/static/folds.js").status_code == 200


def test_a_press_comes_back_to_the_search_it_was_made_in(env):
    _, _, client, *_ = env
    publish(client, "film", sample("film-v1"))
    client.headers["Referer"] = "http://testserver/?q=lava+bear"
    assert press(client, 101, "keep").headers["location"] == "/?q=lava+bear#film-101"


def test_the_deleted_pager_keeps_the_search(gone):
    assert "/deleted?q=filler&amp;page=2" in gone.get("/deleted?q=filler").text


def test_the_allow_list_is_searched_before_it_is_cut(env, monkeypatch):
    _, _, client, *_ = env
    assert read_now(client, follow_redirects=False).status_code == 303
    monkeypatch.setattr("curator.web.ALLOW_PAGE", 1)
    assert "The Slow Detective" not in client.get("/allow").text
    page = client.get("/allow?q=détective+SLOW").text
    assert "The Slow Detective" in page and "Fog Over Fenwick" not in page
    assert 'href="/allow?q=d%C3%A9tective+SLOW&amp;show=all"' in page.replace("%20", "+")
    nothing = client.get("/allow?q=slow+fog").text
    assert "Nothing on the allow list matches “slow fog”" in nothing and 'id="results"' in nothing
    assert "Nothing in the library matches “zzzz”" in client.get("/allow?show=all&q=zzzz").text


def test_this_week_is_searched_by_its_words_and_not_its_buttons(env):
    _, _, client, *_ = env
    assert "data-find=" not in client.get("/").text  # nothing to search yet
    publish(client, "film", sample("film-v1"))
    page = client.get("/").text
    assert 'data-find="film tv"' in page
    words = [part.split('"')[0] for part in page.split('data-q="')[1:]]
    assert len(words) == page.count('<div class="item"')
    title = sample("film-v1")["going"][0]["title"]
    assert any(title in row for row in words)
    assert not any("GB" in row or "Keep forever" in row for row in words)


def test_typing_reuses_the_tags_the_allow_list_was_drawn_with(env, monkeypatch):
    _, _, client, *_ = env
    read_now(client)
    reads = []
    tagged = TagClient.tagged
    monkeypatch.setattr(TagClient, "tagged", lambda self: reads.append(1) or tagged(self))
    client.get("/allow")
    assert len(reads) == 2  # one a library
    assert "Fog Over" in client.get("/allow?q=fog", headers={"Sec-Fetch-Dest": "empty"}).text
    assert len(reads) == 2
    client.get("/allow?q=fog")
    assert len(reads) == 4  # a page opened reads them again
