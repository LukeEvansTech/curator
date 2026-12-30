"""Every page renders from a realistic document, and untrusted text never reaches the markup raw."""

from conftest import HOSTILE, press, publish, read_now, sample


def load(client):
    assert publish(client, "film", sample("film-v1")).status_code == 200
    assert publish(client, "tv", sample("tv-v2")).status_code == 200
    assert read_now(client).status_code == 200  # follows the redirect to /runs


def test_pages_render(env):
    _, _, client, *_ = env
    for path in ("/", "/runs", "/runs/engines", "/allow", "/deleted", "/ops"):
        assert client.get(path).status_code == 200, path  # before anything has arrived
    load(client)
    for path in (
        "/",
        "/runs",
        "/runs/engines",
        "/runs/engines?library=tv",
        "/run/film/run-20261115T080000-f1lm01",
        "/run/tv/run-20261115T081500-tv0001",
        "/title/film/101",
        "/title/film/301",
        "/title/tv/202",
        "/allow",
        "/allow?show=all&q=gator",
        "/allow?why=bar&library=film",
        "/deleted",
        "/deleted?library=tv",
        "/ops",
    ):
        r = client.get(path)
        assert r.status_code == 200, path
        policy = r.headers["content-security-policy"]
        assert policy.startswith("default-src 'none'")
        # The Runs refresh reads the current page. Only this origin can receive requests.
        assert "connect-src 'self';" in policy
        # The shared filter script loads; an injected inline script still cannot run.
        assert "script-src 'self';" in policy and "unsafe" not in policy
        assert "script-src-" not in policy  # a narrower directive would win over script-src
    assert client.get("/title/film/999").status_code == 404
    assert client.get("/run/film/nope").status_code == 404
    assert client.get("/title/music/1").status_code == 404
    assert client.get("/health").json()["ok"] is True


def test_a_missing_page_is_the_shared_not_found_page(env):
    _, _, client, *_ = env
    html = {"accept": "text/html"}
    missing = client.get("/no-such-page", headers=html)
    assert missing.status_code == 404
    assert "Page not found" in missing.text and 'href="/"' in missing.text
    title = client.get("/title/film/999", headers=html)
    assert title.status_code == 404 and "Title not found." in title.text
    assert '<a class="btn" href="/">Open This week</a>' in title.text
    run = client.get("/run/film/nope", headers=html)
    assert run.status_code == 404 and "Run not found." in run.text
    assert '<a class="btn" href="/runs/engines">Open Engine runs</a>' in run.text
    api = client.get("/api/v1/no-such-thing", headers=html)
    assert api.status_code == 404 and set(api.json()) == {"error"}  # the phone's answer as before


def test_this_week_shows_every_section(env):
    _, _, client, *_ = env
    load(client)
    page = client.get("/").text
    day = 'on <time class="when" datetime="2026-11-22">Sun 22 Nov 2026</time>'
    assert f"Going</span> {day}" in page and f"Would go</span> {day}" in page
    assert "Mega Gator vs. Lava Bear" in page and "Judge</span> Straight-to-video" in page
    assert "You</span> Marked for deletion by a person." in page
    assert "requested by housemate" in page
    assert "Needs you" in page and "Could not be assessed</span>" in page
    assert "Later" in page and "Being kept" in page and "Deleted last run" in page
    assert '<details class="fold">\n  <summary>Later<span class="muted num">' in page
    assert "<small>Due " in page  # a card inside the fold still knows its section
    assert "Dry run." in page and "The last run was blocked" in page
    # buttons offered only as each entry allows
    card = page.split('id="film-105"')[1].split("\n</div>")[0]
    assert 'value="delete"' in card and 'value="keep"' not in card
    card = page.split('id="film-107"')[1].split("\n</div>")[0]
    assert 'value="keep"' in card and 'value="delete"' not in card
    card = page.split('id="film-108"')[1].split("\n</div>")[0]
    assert "<form" not in card  # gone already: nothing to press


def test_run_page_shows_funnel_judge_cost_and_digest(env):
    _, _, client, *_ = env
    load(client)
    page = client.get("/run/tv/run-20261115T081500-tv0001").text
    assert "<dt>candidate</dt>" in page and "98" in page and "judge limit" in page
    assert "1 of 7 batches failed" in page
    assert "184,000" in page and "21,500" in page and "claude-opus" in page
    # 0.184 M in at $4 + 0.0215 M out at $20 = $0.736 + $0.43
    assert "$1.17" in page
    assert "Bake or Bust: Lighthouse Edition" in page and "Open the review page" in page
    raw = client.get("/run/tv/run-20261115T081500-tv0001/document")
    assert raw.headers["content-type"].startswith("application/json")
    assert raw.json()["summary"]["judge"]["batches"] == 7
    v1 = client.get("/run/film/run-20261115T080000-f1lm01").text
    assert "no plan counts" in v1 and "no digest text" in v1


def test_title_page_has_verdicts_actions_taps_and_link(env):
    _, _, client, *_ = env
    load(client)
    page = client.get("/title/film/101").text
    assert "Straight-to-video creature filler" in page
    assert 'href="https://radarr.example/movie/slug-101"' in page
    assert press(client, 101, "keep").status_code == 303
    page = client.get("/title/film/101").text
    assert "Added cleanup-keep" in page
    assert "Deleted" in client.get("/title/film/108").text


def test_deleted_page_says_what_a_restore_needs(env):
    _, _, client, *_ = env
    load(client)
    page = client.get("/deleted").text
    assert "Shark Tornado 7: Final Spin" in page
    row = page.split("Shark Tornado 7")[1].split("\n</div>")[0]
    assert "In the recycle bin</span> until" in row or "Past the recycle bin</span> since" in row
    assert "Dry run</span> Nothing was deleted." in page  # the TV run's would-delete


def test_ops_shows_documents_rejects_and_tags(env):
    _, _, client, *_ = env
    load(client)
    publish(client, "film", sample("film-v1"), key="wrong")
    page = client.get("/ops").text
    assert (
        'cleanup-keep <span class="num">1</span> · cleanup-eligible <span class="num">1</span>'
        in page
    )
    assert "signature missing or wrong" in page
    assert "6 titles read" in page


def test_hostile_text_is_escaped_everywhere(env):
    _, _, client, *_ = env
    doc = sample("film-v1")
    for section in ("going", "kept", "needs_you", "deleted"):
        for item in doc[section]:
            item.update(title=HOSTILE, reason=HOSTILE, overview=HOSTILE, requested_by=HOSTILE)
    doc["blocks"] = [HOSTILE]
    doc["run_id"] = HOSTILE[:90]
    assert publish(client, "film", doc).status_code == 200
    tv = sample("tv-v2")
    tv["summary"]["digest"] = {"title": HOSTILE, "message": HOSTILE, "text": HOSTILE}
    tv["summary"]["judge"]["model"] = HOSTILE
    tv["summary"]["plan"] = {"x": HOSTILE}
    assert publish(client, "tv", tv).status_code == 200
    for path in (
        "/",
        "/runs/engines",
        "/run/film/doc-1",
        "/run/tv/run-20261115T081500-tv0001",
        "/title/film/101",
        "/deleted",
    ):
        page = client.get(path).text
        assert "<script>alert(1)" not in page, path
        assert "<img src=x" not in page, path
        if path != "/runs/engines":  # the runs list shows none of the document's text
            assert "&lt;script&gt;" in page, path


def test_judge_figures_render_on_their_own(env):
    _, _, client, *_ = env
    tv = sample("tv-v2")
    tv["summary"] = {"judge": {"output_tokens": 50000, "batches_failed": 2}}
    assert publish(client, "tv", tv).status_code == 200
    page = client.get("/run/tv/run-20261115T081500-tv0001").text
    assert "no judge figures" not in page
    assert "50,000" in page and "$1.00" in page and "Failed batches" in page


def test_deleted_pages_through_everything_and_totals_it_all(env):
    _, db, client, *_ = env
    for i in range(1, 251):
        db.run(
            "INSERT INTO actions (library, item_id, kind, title, size_gb, at, run_key)"
            " VALUES ('film', ?, 'deleted', ?, ?, '2026-11-01T08:00:00+00:00', 'r')",
            i,
            f"Filler Film {i:03d}",
            1000 - i,
        )
    first = client.get("/deleted").text
    assert "250 deleted in all" in first and "Showing 1 to 100 of 250 entries" in first
    assert "Filler Film 001" in first and "Filler Film 250" not in first
    last = client.get("/deleted?page=3").text
    assert "Filler Film 250" in last and "Filler Film 001" not in last
    assert client.get("/deleted?page=99").status_code == 200  # clamped to the last page


def test_runs_page_through_the_whole_history(env):
    _, _, client, *_ = env
    doc = sample("film-v1")
    for day in range(1, 61):
        stamp = f"2026-{9 + (day - 1) // 30:02d}-{(day - 1) % 30 + 1:02d}T08:00:00+00:00"
        assert (
            publish(
                client, "film", {**doc, "generated_at": stamp, "run_id": f"run-{day:03d}"}
            ).status_code
            == 200
        )
    first = client.get("/runs/engines").text
    assert "Showing 1 to 50 of 60 runs" in first and "run-060" in first and "run-001" not in first
    second = client.get("/runs/engines?page=2").text
    assert "run-001" in second and "run-060" not in second


def test_wording_says_the_judge_keeps_for_a_year(env):
    _, _, client, *_ = env
    load(client)
    page = client.get("/").text
    assert "Being kept for a year" in page and "Kept for a year</span>" in page
    assert "The judge chose to keep these for a year, then judges them again." in page
    assert "gets the keep tag" not in page
    assert "Keep and Keep forever add cleanup-keep" in page
    assert "held for a year, then judged again" in page
    title = client.get("/title/film/105").text
    assert "on this week's list (kept for a year)" in title
    assert "Kept for a year" in client.get("/run/film/run-20261115T080000-f1lm01").text


def test_this_week_opens_with_a_way_to_each_library(env):
    _, _, client, *_ = env
    assert 'href="#film"' in client.get("/").text  # there before any document has arrived
    load(client)
    strip = client.get("/").text.split('<nav class="filter-links"')[1].split("</nav>")[0]
    for library, name in (("film", "Films"), ("tv", "TV")):
        going = len(sample("film-v1" if library == "film" else "tv-v2")["going"])
        assert f'href="#{library}"' in strip and f'{name} <b class="num">{going}</b>' in strip


def test_the_home_screen_icon_and_manifest_come_from_this_app(env):
    _, _, client, *_ = env
    r = client.get("/")
    assert 'rel="manifest" href="/design/icons/curator.webmanifest"' in r.text
    assert 'rel="apple-touch-icon" href="/design/icons/curator.png"' in r.text
    assert "manifest-src 'self'" in r.headers["content-security-policy"]
    manifest = client.get("/design/icons/curator.webmanifest").json()
    assert (manifest["display"], manifest["start_url"]) == ("standalone", "/")
    for src in [i["src"] for i in manifest["icons"]] + [
        "/design/icons/curator-favicon.svg",
    ]:
        icon = client.get(src)
        assert icon.status_code == 200 and icon.headers["content-type"].startswith("image/"), src


def test_a_poster_keeps_its_width_beside_long_text(env):
    """The link is the row's flex item, so it carries the shared class that does not shrink."""
    _, _, client, *_ = env
    load(client)
    for path in ("/", "/deleted", "/allow"):
        page = client.get(path).text
        links = page.count('<a class="thumb" href="')
        assert links and links == page.count('<img class="thumb"'), path
