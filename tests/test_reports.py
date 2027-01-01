"""The Reports page: each section's figures on a small invented library, and its empty words.
``tests/fixtures/phone/reports.json`` is the phone's exact answer to the same data; every title
and figure here is made up.

``CURATOR_WRITE_FIXTURES=1 python -m pytest tests/test_reports.py`` writes it again; format it
with Prettier afterwards."""

# pylint: disable=missing-function-docstring,redefined-outer-name  # one-line tests, a fixture

import pytest
from curator import reports
from test_phone import same

GENERATED = "2026-11-16T09:00:00Z"  # stands in for when the answer was built, which is now
TZ = "Europe/London"
FILM_1, FILM_2, FILM_3 = (f"2026-03-{day}T08:30:00+00:00" for day in ("07", "14", "21"))
TV_0, TV_1 = "2026-02-21T09:30:00+00:00", "2026-03-07T09:30:00+00:00"
RUNS = [  # library, key, mode, when, blocks, cap
    ("film", "dry-1", "dry-run", "2026-03-01T08:00:00+00:00", "[]", 10),
    ("film", "act-1", "act", FILM_1, "[]", 10),
    ("film", "act-2", "act", FILM_2, "[]", 10),
    ("film", "blocked", "act", "2026-03-17T08:30:00+00:00", '["Too many titles to delete"]', 10),
    ("film", "capped", "act", "2026-03-18T08:30:00+00:00", "[]", 0),  # at most 0 titles a run
    ("film", "act-3", "act", FILM_3, "[]", 10),
    # published as a run that deleted, then a week on as a dry run: what it took is still gone
    ("tv", "again", "dry-run", "2026-02-28T09:30:00+00:00", "[]", 10),
    ("tv", "act-1", "act", TV_1, "[]", 10),
    ("tv", "act-2", "act", "2026-06-06T23:30:00+00:00", "[]", 10),  # the 7th in London, in summer
]
ACTIONS = [  # library, id, kind, title, GB, run, when
    (
        "film",
        901,
        "would-delete",
        "The Dry Run Picnic",
        999.0,
        "dry-1",
        "2026-03-01T08:00:00+00:00",
    ),
    ("film", 902, "deleted", "Mega Gator Returns", 40.0, "act-1", FILM_1),
    ("film", 903, "deleted", "Lava Bear at Sea", 60.5, "act-1", FILM_1),
    (
        "film",
        904,
        "would-delete",
        "Only Pretend",
        500.0,
        "act-2",
        FILM_2,
    ),  # simulated in a real run
    ("film", 905, "deleted", "Every Cut of Fog", 1200.0, "act-3", FILM_3),
    ("film", 908, "deleted", "No Size Given", None, "act-3", FILM_3),
    ("tv", 906, "deleted", "Ninety More Weddings", 250.0, "act-1", TV_1),
    ("tv", 907, "deleted", "The Slower Detective", 50.0, "again", TV_0),  # when it was made
]
CATALOGUE = [  # library, id, title, year, GB, score, genres
    ("film", 1, "Harbour of Paper Boats", 1994, 20.0, 7.2, '["Drama", "Crime"]'),
    ("film", 2, "The Clockmaker's Picnic", 2003, 30.0, 6.4, '["Comedy"]'),
    ("film", 3, "Salt Road North", 2011, 50.0, 8.1, '["Drama", "Adventure"]'),
    ("film", 4, "Unfilmed Sequel", 2027, 0.0, None, "[]"),  # listed with no file: in nothing
    ("film", 5, "A Reel With No Year", 0, 10.0, None, "not JSON"),
    ("film", 6, "Quiet Engines", 2018, 40.0, 4.9, '["Science Fiction", "Drama", "Drama"]'),
    ("tv", 7, "The Long Allotment", 2015, 100.0, 8.6, '["Drama"]'),
    ("tv", 8, "Kettle Weather", 1988, 50.0, 7.5, '["Comedy", "Reality"]'),
]
FIRST = "2026-03-01T08:00:00+00:00"
VERDICTS = [  # library, id, section, verdict, by, first seen, the document that first listed it
    ("film", 101, "going", "delete", "judge", FIRST, None),
    ("film", 102, "going", "delete", "judge", FIRST, None),
    ("film", 103, "later", "delete", "judge", FIRST, None),
    ("film", 104, "kept", "keep", "judge", FIRST, None),
    ("film", 105, "kept", "keep", "judge", FIRST, None),
    ("film", 106, "needs_you", "review", "engine", FIRST, None),
    ("film", 107, "going", "delete", "judge", FIRST, None),
    (
        "film",
        107,
        "kept",
        "keep",
        "judge",
        "2026-03-14T08:30:00+00:00",
        None,
    ),  # it changed its mind
    ("film", 902, "kept", "keep", "judge", FIRST, None),
    ("film", 903, "kept", "keep", "judge", FIRST, None),
    ("film", 903, "going", "delete", "judge", "2026-03-04T08:00:00+00:00", None),  # of its own
    ("film", 110, "going", "delete", "judge", FIRST, 1),
    # written before the press on document 2, and received after it
    ("film", 110, "kept", "keep", "judge", "2026-03-02T09:00:00+00:00", 3),
    # its publisher's clock ran half a minute ahead of the press made on it
    ("film", 111, "going", "delete", "judge", "2026-03-02T10:00:30+00:00", 2),
    ("tv", 201, "going", "delete", "judge", "2026-03-01T09:00:00+00:00", None),
]
PRESSED = "2026-03-02T10:00:00Z"
GONE = "tag removed outside this app"
TAPS = [  # library, id, page, action, confirmed, at, undone, its note, the document pressed on
    ("film", 101, "week", "keep", 1, PRESSED, None, "", None),
    ("film", 101, "week", "keep", 1, "2026-03-03T10:00:00Z", None, "", None),  # twice: one title
    ("film", 102, "week", "keep", 1, PRESSED, "2026-03-02T10:05:00Z", "undone", None),
    ("film", 104, "week", "delete", 1, PRESSED, None, "", None),  # marked, its run still to come
    ("film", 105, "week", "keep", 1, PRESSED, None, "", None),  # Keep forever: it agreed
    ("film", 106, "week", "keep", 1, PRESSED, None, "", None),  # no verdict of the judge's
    ("film", 107, "week", "keep", 1, PRESSED, None, "", None),  # while it meant to delete
    ("film", 107, "week", "delete", 1, "2026-03-20T10:00:00Z", None, "", None),  # once it kept
    # the run took it, and a read closed the press before the run's report was written at 08:30
    ("film", 902, "week", "delete", 1, PRESSED, "2026-03-07T06:23:00Z", GONE, None),
    # its tag was taken off in the service; the judge then proposed to delete it itself
    ("film", 903, "week", "delete", 1, PRESSED, "2026-03-02T10:05:00Z", GONE, None),
    ("film", 110, "week", "keep", 1, PRESSED, None, "", 2),
    ("film", 111, "week", "keep", 1, PRESSED, None, "", 2),
    ("tv", 201, "week", "keep", 0, PRESSED, None, "", None),  # the service never showed it
    ("film", 103, "allow", "add", 1, PRESSED, None, "", None),  # an allow-list press
]
REVIEWS = [  # library, id, mark, section
    ("film", 103, "pass", "going"),
    ("tv", 201, "pass", "going"),
    ("film", 102, "later", "going"),  # put off, not let go
    ("film", 105, "pass", "kept"),
    ("film", 107, "pass", "going"),  # the judge keeps it now
    ("film", 101, "pass", "going"),  # left beside a Keep that stands: kept, not let go
]


def add_runs(con, runs, document=1):
    con.executemany(
        "INSERT INTO runs (library, run_key, run_id, document_id, version, mode, generated_at,"
        " received_at, next_run_at, cap, blocks, going_n, going_gb, later_n, kept_n, needs_n,"
        " deleted_n, deleted_gb, summary) VALUES (?, ?, ?, ?, 2, ?, ?, ?, '', ?, ?, 0, 0, 0, 0,"
        " 0, 0, 0, '{}')",
        [
            (lib, key, key, document, mode, at, at, cap, blocks)
            for lib, key, mode, at, blocks, cap in runs
        ],
    )


def seed(db):
    with db.tx() as con:
        add_runs(con, RUNS)
        con.executemany(
            "INSERT INTO actions (library, item_id, kind, title, size_gb, run_key, at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            ACTIONS,
        )
        con.executemany(
            "INSERT INTO catalogue (library, id, title, year, size_gb, imdb_score, genres, tags,"
            " slug) VALUES (?, ?, ?, ?, ?, ?, ?, '[]', '')",
            CATALOGUE,
        )
        con.executemany(
            "INSERT INTO verdicts (library, item_id, section, verdict, by, reason, proposed_at,"
            " due_at, simulated, first_run, last_run, first_seen, last_seen, first_document)"
            " VALUES (?, ?, ?, ?, ?, '', '', '', 0, '', '', ?, ?, ?)",
            [(*row[:6], row[5], row[6]) for row in VERDICTS],
        )
        con.executemany(
            "INSERT INTO taps (library, item_id, page, action, tag, added, confirmed, at,"
            " undone_at, undo_note, document_id) VALUES (?, ?, ?, ?, 'cleanup-keep', 1, ?, ?, ?,"
            " ?, ?)",
            TAPS,
        )
        con.executemany(
            "INSERT INTO reviews (library, item_id, mark, section, document_id)"
            " VALUES (?, ?, ?, ?, 1)",
            REVIEWS,
        )


def built(db):
    with db.tx() as con:
        return {s["title"]: s for s in reports.build(con, tz=TZ)}


@pytest.fixture(autouse=True)
def london(monkeypatch):
    monkeypatch.setenv("CURATOR_TZ", TZ)  # before `env` builds the app: the fixture's days are its


@pytest.fixture
def seeded(env):
    _, db, client, *_ = env
    seed(db)
    return db, client


def tiles(section):
    return [(i["label"], i["value"], i.get("note", "")) for i in section["items"]]


def bars(section):
    return [(r["label"], r["value"], r["text"], r["share"]) for r in section["rows"]]


def test_space_freed_counts_real_deletions_only(seeded):
    assert tiles(built(seeded[0])["Space freed"]) == [
        ("Freed so far", "1.60 TB", "6 titles in 4 runs"),  # neither would-delete is in it
        ("Films", "1.30 TB", "4 titles"),
        ("TV", "300.0 GB", "2 titles"),  # with what the run published again took
        ("Still in the library", "300.0 GB", "7 titles with a file"),
    ]


def test_deletions_with_no_library_listed_say_so(seeded):
    seeded[0].run("DELETE FROM catalogue")
    assert tiles(built(seeded[0])["Space freed"])[-1] == (
        "Still in the library",
        "none",
        "no title with a file is listed",
    )


def test_each_run_is_a_point_in_its_library_and_a_dry_or_blocked_run_is_none(seeded):
    section = built(seeded[0])["Freed each run"]
    assert section["kind"] == "trend" and section["figuresLabel"] == "Show the figures"
    film, tv = section["panels"]
    assert (film["title"], tv["title"]) == ("Films (GB)", "TV (GB)")
    assert [(p["at"], p["value"], p["label"]) for p in film["points"]] == [
        ("2026-03-07T08:30:00Z", 100.5, "7 Mar 2026 · 100.5 GB · 2 titles"),
        ("2026-03-14T08:30:00Z", 0.0, "14 Mar 2026 · 0.0 GB · 0 titles"),
        ("2026-03-21T08:30:00Z", 1200.0, "21 Mar 2026 · 1.20 TB · 2 titles, 1 with no size"),
    ]
    assert film["line"]["points"] == [{"at": p["at"], "value": p["value"]} for p in film["points"]]
    assert film["sentence"] == (
        "The last run, on 21 Mar 2026, freed 1.20 TB (2 titles, 1 with no size);"
        " 2 of the 3 runs shown deleted something."
    )
    # a point is at its instant, and is named for its day where the app is
    assert (tv["points"][-1]["at"], tv["points"][-1]["label"]) == (
        "2026-06-06T23:30:00Z",
        "7 Jun 2026 · 0.0 GB · 0 titles",
    )
    # published again a week on as a dry run: its deletion stands, on the day it was made
    assert tv["points"][0]["label"] == "21 Feb 2026 · 50.0 GB · 1 title"
    assert tv["sentence"] == (
        "The last run, on 7 Jun 2026, deleted nothing; 2 of the 3 runs shown deleted something."
    )


def test_a_chart_shows_a_librarys_latest_runs(seeded, monkeypatch):
    monkeypatch.setattr(reports, "RUNS", 1)
    film, _ = built(seeded[0])["Freed each run"]["panels"]
    assert [p["at"] for p in film["points"]] == ["2026-03-21T08:30:00Z"]
    assert film["sentence"] == (
        "The only run, on 21 Mar 2026, freed 1.20 TB (2 titles, 1 with no size)."
    )


def test_runs_at_one_instant_are_in_the_order_their_documents_came(seeded):
    db = seeded[0]
    at = "2026-07-04T09:30:00+00:00"
    with db.tx() as con:
        add_runs(con, [("tv", "z-first", "act", at, "[]", 10)], document=5)
        add_runs(con, [("tv", "a-second", "act", at, "[]", 10)], document=6)
        con.execute(
            "INSERT INTO actions (library, item_id, kind, title, size_gb, run_key, at)"
            " VALUES ('tv', 909, 'deleted', 'Tied for Last', 30.0, 'a-second', ?)",
            (at,),
        )
    _, tv = built(db)["Freed each run"]["panels"]
    assert tv["sentence"].startswith("The last run, on 4 Jul 2026, freed 30.0 GB (1 title);")


def test_a_library_with_no_run_that_could_delete_says_so(seeded):
    seeded[0].run("DELETE FROM runs WHERE library = 'tv'")
    _, tv = built(seeded[0])["Freed each run"]["panels"]
    assert (
        tv["points"] == [] and tv["emptyText"] == "No run that could delete has been published yet."
    )


def test_against_the_judge_counts_titles_by_the_verdict_held_at_the_press(seeded):
    assert tiles(built(seeded[0])["You against the judge"]) == [
        ("Kept by you", "4", "of 8 it proposed to delete"),  # 101, 107, 110 and 111
        ("Deleted by you", "3", "of 6 it proposed to keep"),  # 104, 107 and 902
        ("Let go by you", "2", "reviewed and left to go"),  # 103 and 201
    ]


def test_a_deletion_is_credited_to_the_press_that_stood_and_to_no_other(seeded):
    db = seeded[0]
    with db.tx() as con:
        # 112: Delete instead, taken back with Undo; deleted later from another list
        con.execute(
            "INSERT INTO verdicts (library, item_id, section, verdict, by, reason, proposed_at,"
            " due_at, simulated, first_run, last_run, first_seen, last_seen)"
            " VALUES ('film', 112, 'kept', 'keep', 'judge', '', '', '', 0, '', '', ?, ?)",
            (FIRST, FIRST),
        )
        con.execute(
            "INSERT INTO taps (library, item_id, page, action, tag, added, at, undone_at, undo_note)"
            " VALUES ('film', 112, 'week', 'delete', 'cleanup-eligible', 1, ?, ?, 'undone')",
            (PRESSED, "2026-03-02T10:05:00Z"),
        )
        con.execute(
            "INSERT INTO actions (library, item_id, kind, title, size_gb, run_key, at)"
            " VALUES ('film', 112, 'deleted', 'Gone Another Way', 1.0, 'act-2', ?)",
            (FILM_2,),
        )
        # 902 went by its mark; the judge proposing to delete it long after takes nothing back
        con.execute(
            "INSERT INTO verdicts (library, item_id, section, verdict, by, reason, proposed_at,"
            " due_at, simulated, first_run, last_run, first_seen, last_seen)"
            " VALUES ('film', 902, 'going', 'delete', 'judge', '', '', '', 0, '', '', ?, ?)",
            ("2026-05-01T08:00:00+00:00", "2026-05-01T08:00:00+00:00"),
        )
        # 113: its mark was taken off in the service; it went later by a mark from Needs you,
        # when the judge's verdict was no longer the one that stood
        for section, verdict, by, seen in (
            ("kept", "keep", "judge", FIRST),
            ("needs_you", "review", "engine", "2026-03-04T08:00:00+00:00"),
        ):
            con.execute(
                "INSERT INTO verdicts (library, item_id, section, verdict, by, reason,"
                " proposed_at, due_at, simulated, first_run, last_run, first_seen, last_seen)"
                " VALUES ('film', 113, ?, ?, ?, '', '', '', 0, '', '', ?, ?)",
                (section, verdict, by, seen, seen),
            )
        for at, undone in ((PRESSED, "2026-03-03T06:23:00Z"), ("2026-03-05T10:00:00Z", None)):
            con.execute(
                "INSERT INTO taps (library, item_id, page, action, tag, added, at, undone_at,"
                " undo_note) VALUES ('film', 113, 'week', 'delete', 'cleanup-eligible', 1, ?, ?, ?)",
                (at, undone, GONE if undone else ""),
            )
        con.execute(
            "INSERT INTO actions (library, item_id, kind, title, size_gb, run_key, at)"
            " VALUES ('film', 113, 'deleted', 'Sent From Needs You', 1.0, 'act-1', ?)",
            (FILM_1,),
        )
    assert tiles(built(db)["You against the judge"])[1] == (
        "Deleted by you",
        "3",  # 104, 107 and 902 still, and neither 112 nor 113
        "of 8 it proposed to keep",
    )


@pytest.mark.parametrize("tag", reports.VETO)
def test_a_delete_mark_under_a_tag_that_protects_is_no_deletion(seeded, tag):
    seeded[0].run(  # 104 is marked for deletion; a tag that protects it wins in both engines
        "UPDATE catalogue SET id = 104, tags = ? WHERE library = 'film' AND id = 1",
        f'["cleanup-eligible", "{tag}"]',
    )
    assert tiles(built(seeded[0])["You against the judge"])[1][:2] == ("Deleted by you", "2")


def test_deletions_with_no_size_are_counted_and_said(seeded):
    assert built(seeded[0])["Space freed"]["note"].endswith(
        " 1 title went with no size recorded, so more was freed than this."
    )
    seeded[0].run("DELETE FROM actions WHERE size_gb IS NULL")
    assert built(seeded[0])["Space freed"]["note"].endswith("last listed with a file.")


def test_space_by_genre_is_measured_against_the_library(seeded):
    section = built(seeded[0])["Where the space is"]
    assert bars(section) == [
        ("Drama", 210.0, "210.0 GB", 0.7),  # listed twice for one title, counted once
        ("Comedy", 80.0, "80.0 GB", 0.2667),
        ("Adventure", 50.0, "50.0 GB", 0.1667),
        ("Reality", 50.0, "50.0 GB", 0.1667),
        ("Science Fiction", 40.0, "40.0 GB", 0.1333),
        ("Crime", 20.0, "20.0 GB", 0.0667),
    ]
    assert "against the 300.0 GB the library holds" in section["note"]
    assert "can add up to more than the library" in section["note"]
    assert section["note"].endswith(" 1 title with no genre is in none.")


def test_only_the_largest_genres_are_shown_and_the_note_says_of_how_many(seeded, monkeypatch):
    monkeypatch.setattr(reports, "GENRES", 2)
    section = built(seeded[0])["Where the space is"]
    assert [r["label"] for r in section["rows"]] == ["Drama", "Comedy"]
    assert " The 2 largest of 6 genres." in section["note"]


def test_ratings_are_bands_of_imdb_score_and_say_how_many_have_none(seeded):
    section = built(seeded[0])["Library ratings"]
    assert [(r["label"], r["value"]) for r in section["rows"]] == [
        ("Under 5", 1),
        ("5 to 6", 0),
        ("6 to 6.5", 1),
        ("6.5 to 7", 0),
        ("7 to 7.5", 1),
        ("7.5 to 8", 1),  # a score on an edge is in the band that starts there
        ("8 to 8.5", 1),
        ("8.5 or more", 1),
    ]
    assert section["note"] == (
        "6 of the 7 titles with a file, by IMDb score. 1 with no score is left out."
    )


def test_decades_are_in_order_with_the_space_they_take(seeded):
    section = built(seeded[0])["Library by decade"]
    assert [(r["label"], r["value"], r["text"]) for r in section["rows"]] == [
        ("1980s", 1, "1 · 50.0 GB"),
        ("1990s", 1, "1 · 20.0 GB"),
        ("2000s", 1, "1 · 30.0 GB"),
        ("2010s", 3, "3 · 190.0 GB"),
    ]
    assert section["note"].endswith(" 1 with no year is left out.")


def test_an_empty_database_gives_every_section_its_empty_words(env):
    _, db, client, *_ = env
    sections = built(db)
    assert list(sections) == [
        "Space freed",
        "Freed each run",
        "You against the judge",
        "Where the space is",
        "Library ratings",
        "Library by decade",
    ]
    page = client.get("/reports")
    assert page.status_code == 200
    for section in sections.values():
        full = section.get("items") or section.get("rows")
        full = full or [p for p in section.get("panels", ()) if p["points"]]
        assert not full, section["title"]
        assert section["empty"] != "Nothing to show yet." and section["empty"] in page.text


def test_the_page_and_the_phone_show_the_same_sections(seeded):
    db, client = seeded
    page = client.get("/reports")
    assert page.status_code == 200
    assert '<a href="/reports" aria-current="page">' in page.text
    nav = client.get("/").text
    assert nav.index('href="/ops"') < nav.index('href="/reports"') < nav.index('href="/runs"')
    answer = client.get("/api/v1/reports").json()
    assert answer["sections"] == list(built(db).values())
    for section in answer["sections"]:
        assert f">{section['title']}</h2>" in page.text
    assert "1.60 TB" in page.text and "against the 300.0 GB the library holds" in page.text
    same("reports", answer | {"generated": GENERATED})


def test_only_the_reports_page_may_set_a_style_attribute(seeded):
    _, client = seeded
    page = client.get("/reports")
    assert 'style="width: 70.0%"' in page.text  # what the policy has to let through
    policy = page.headers["content-security-policy"]
    assert "style-src 'self'" in policy and policy.endswith("; style-src-attr 'unsafe-inline'")
    for path in ("/", "/deleted", "/api/v1/reports"):
        assert "unsafe-inline" not in client.get(path).headers["content-security-policy"], path
