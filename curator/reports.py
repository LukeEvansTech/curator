"""The Reports page's figures, as the sections ``fieldkit.reports`` draws and the phone reads.

Space freed counts real deletions only: the titles a run took, never the ones a dry run said it
would. What the judge proposed in a dry run is a proposal all the same, and a press on it set a
real tag, so both are in the figures about the judge. The library is what Radarr and Sonarr last
listed with a file; it is replaced at every read and has no history here, so nothing says how it
has grown."""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from typing import Any
from zoneinfo import ZoneInfo

from fieldkit import pages
from fieldkit import reports as fk

from .arr import ALLOW_TAGS
from .db import DB
from .document import LIBRARIES, moment
from .text import NAMES, gb

RUNS = 26  # the runs a library's chart shows: half a year of weekly ones
GENRES = 12  # the genres the space chart shows
SCORES = [5, 6, 6.5, 7, 7.5, 8, 8.5]  # IMDb band edges: most of a library is between 6 and 8.5
YEARS = range(1880, 2101)  # a year outside it is a mistake in the record, and no decade
# The newest verdict a title had, by a moment when one is given.
LATEST = (
    "(SELECT x.id FROM verdicts x WHERE x.library = {0}.library AND x.item_id = {0}.item_id{1}"
    " ORDER BY x.id DESC LIMIT 1)"
)
# By a press: first listed no later than the document pressed on. The clock decides only when
# a document is not known: one written before a press can arrive after it, and a publisher's
# clock can run ahead of this app's.
PRESSED = (
    " AND CASE WHEN x.first_document IS NULL OR t.document_id IS NULL THEN x.first_seen <= t.at"
    " ELSE x.first_document <= t.document_id END"
)
# The tags that win over a mark for deletion in both engines: the allow list's, and the
# engines' own record that a person dismissed the proposal.
VETO = (*ALLOW_TAGS, "cleanup-dismissed")
GONE = "tag removed outside this app"  # the note `allow.reconcile` closes a press with
# A title, by its alias, that no such tag protected at the last read of the library.
UNPROTECTED = (
    "NOT EXISTS (SELECT 1 FROM catalogue c WHERE c.library = {0}.library AND c.id = {0}.item_id"  # nosec B608
    " AND (" + " OR ".join(f"""c.tags LIKE '%"{tag}"%'""" for tag in VETO) + "))"
)


def titles(n: int) -> str:
    return pages.count(n, "title", sep=True)


def counted(run: dict[str, Any]) -> str:
    """ "2 titles", and how many of them went with no size recorded: those add no space."""
    return titles(run["n"]) + (f", {run['unsized']} with no size" if run["unsized"] else "")


def acted(con: sqlite3.Connection) -> list[dict[str, Any]]:
    """Every run that deleted, and every other run in act mode that took nothing, oldest first,
    with how many titles it took and their size. A dry run, a blocked run and a run capped at
    no titles could not, and a title a run only said it would delete is not counted. A deletion
    once recorded stays a run's own, at the time it was made, whatever a later copy of the run
    says of its mode or its time: Deleted counts it too. ``unsized`` is how many had no size
    recorded."""
    rows = con.execute(
        "SELECT r.library, r.document_id, COALESCE(MIN(a.at), r.generated_at) generated_at,"
        " COUNT(a.id) n, COALESCE(SUM(a.size_gb), 0.0) gb, COUNT(a.id) - COUNT(a.size_gb) unsized"
        " FROM runs r LEFT JOIN actions a ON a.library = r.library AND a.run_key = r.run_key"
        " AND a.kind = 'deleted' GROUP BY r.library, r.run_key"
        " HAVING COUNT(a.id) > 0 OR (r.mode = 'act' AND r.cap > 0 AND r.blocks IN ('[]', ''))"
    )
    out = [dict(r) | {"at": moment(r["generated_at"])} for r in rows]
    # two runs at one instant are in the order their documents came, as `latest_doc` has them
    return sorted((r for r in out if r["at"]), key=lambda r: (r["at"], r["document_id"]))


def library(con: sqlite3.Connection) -> list[dict[str, Any]]:
    """Every title the services last listed with a file: what the library holds now."""
    out = []
    for r in con.execute(
        "SELECT year, size_gb, imdb_score, genres FROM catalogue WHERE size_gb > 0"
    ):
        try:
            genres = json.loads(r["genres"])
        except (TypeError, ValueError):
            genres = []
        named = genres if isinstance(genres, list) else []
        out.append(
            {
                "year": r["year"],
                "size": r["size_gb"],
                "score": r["imdb_score"],
                # a set: a genre listed twice for a title is its size once
                "genres": {g.strip() for g in named if isinstance(g, str) and g.strip()},
            }
        )
    return out


def space(runs: list[dict[str, Any]], held: list[dict[str, Any]], tz: str) -> dict[str, Any]:
    """The tiles: what the runs have freed, in all and for each library, and what is still held."""

    def freed(some: list[dict[str, Any]]) -> tuple[str, int]:
        return gb(sum(r["gb"] for r in some)), sum(r["n"] for r in some)

    tiles: list[tuple[Any, ...]] = []
    if held or any(r["n"] for r in runs):
        size, n = freed(runs)
        took = pages.count(sum(1 for r in runs if r["n"]), "run")
        tiles = [("Freed so far", size, f"{titles(n)} in {took}")]
        for lib in LIBRARIES:
            size, n = freed([r for r in runs if r["library"] == lib])
            tiles.append((NAMES[lib], size, titles(n)))
        still: tuple[Any, str] = None, "no title with a file is listed"
        if held:
            still = gb(sum(t["size"] for t in held)), f"{titles(len(held))} with a file"
        tiles.append(("Still in the library", *still))
    first = next((r["at"] for r in runs if r["n"]), None)  # oldest first
    since = f" since {dmy(first, ZoneInfo(tz))}" if first else ""
    note = (
        f"What the runs took{since}. A dry run deleted nothing and is not counted. The library is the"
        " titles Radarr and Sonarr last listed with a file."
    )
    unsized = sum(r["unsized"] for r in runs)
    if unsized:
        note += f" {titles(unsized)} went with no size recorded, so more was freed than this."
    return fk.stats(
        "Space freed",
        tiles,
        note=note,
        empty="No run has deleted anything, and no title with a file is listed.",
    )


def dmy(at: dt.datetime, zone: ZoneInfo) -> str:
    day = at.astimezone(zone)
    return f"{day.day} {day:%b %Y}"


def each_run(runs: list[dict[str, Any]], tz: str) -> dict[str, Any]:
    """What each run freed, a chart a library. ``fk.trend`` words a value with no unit, so the
    sentence and each point's words are written here, in GB and titles."""
    zone = ZoneInfo(tz)
    empty = "No run that could delete has been published yet."
    panels = []
    for lib in LIBRARIES:
        shown = [r for r in runs if r["library"] == lib][-RUNS:]
        said = ""
        if shown:
            last = shown[-1]
            took = f"freed {gb(last['gb'])} ({counted(last)})" if last["n"] else "deleted nothing"
            said = f"The {'last' if len(shown) > 1 else 'only'} run, on {dmy(last['at'], zone)}, {took}"
            if len(shown) > 1:
                some = sum(1 for r in shown if r["n"])
                said += f"; {some} of the {len(shown)} runs shown deleted something"
            said += "."
        one = fk.panel(
            f"{NAMES[lib]} (GB)",
            [(r["at"], r["gb"]) for r in shown],
            sentence=said,
            empty=empty,
            join=True,
        )
        for point, r in zip(one["points"], shown):  # both oldest first
            point["label"] = f"{dmy(r['at'], zone)} · {gb(r['gb'])} · {counted(r)}"
        panels.append(one)
    note = (
        "Each point is a run, at the size of the titles it took; one that took nothing is a"
        " point at 0. A dry run, a blocked run and a run capped at no titles could not delete"
        f" and are left out. The last {RUNS} runs of each library at most."
    )
    return fk.trend("Freed each run", [], note=note, empty=empty) | {"panels": panels}


def against(con: sqlite3.Connection) -> dict[str, Any]:
    """How often a person overruled the judge, each way, beside how often they let it stand.
    A press is set against the verdict the title had when it was made, as `lists.answers` sets
    it. A Keep counts while it stands. A Delete instead counts while it stands on a title no
    tag protects, and once a read has closed it because its tag went (`GONE`) and the title is
    recorded as deleted since the press. That says the title was marked against the judge and
    is gone, and claims no more: which run took it, and why, is the engines' to say. A press
    taken back with Undo is closed with another note, and counts for nothing."""
    proposed = dict(
        con.execute(
            "SELECT verdict, COUNT(DISTINCT library || ':' || item_id) FROM verdicts"
            " WHERE by = 'judge' AND verdict IN ('delete', 'keep') GROUP BY verdict"
        ).fetchall()
    )
    pressed = dict(
        con.execute(
            "SELECT t.action, COUNT(DISTINCT t.library || ':' || t.item_id) FROM taps t"  # nosec B608
            f" JOIN verdicts v ON v.id = {LATEST.format('t', PRESSED)}"
            " WHERE t.added = 1 AND t.confirmed = 1 AND v.by = 'judge'"
            " AND ((t.action = 'keep' AND v.verdict = 'delete' AND t.undone_at IS NULL)"
            " OR (t.action = 'delete' AND v.verdict = 'keep' AND CASE WHEN t.undone_at IS NULL"
            f" THEN {UNPROTECTED.format('t')}"
            f" ELSE t.undo_note = '{GONE}' AND EXISTS (SELECT 1 FROM actions a"
            " WHERE a.library = t.library AND a.item_id = t.item_id AND a.kind = 'deleted'"
            # as instants: a press is stamped ...Z and a deletion ...+00:00, to the microsecond
            " AND julianday(a.at) >= julianday(t.at)) END))"
            " GROUP BY t.action"
        ).fetchall()
    )
    # reviews holds one row a title; a Keep that still stands, or a tag that protects the title,
    # wins over a pass left beside it
    let_go = con.execute(
        "SELECT COUNT(*) FROM reviews r"  # nosec B608
        f" JOIN verdicts v ON v.id = {LATEST.format('r', '')}"
        " WHERE r.mark = 'pass' AND r.section IN ('going', 'later')"
        f" AND v.by = 'judge' AND v.verdict = 'delete' AND {UNPROTECTED.format('r')}"
        " AND NOT EXISTS (SELECT 1 FROM taps k"
        " WHERE k.library = r.library AND k.item_id = r.item_id AND k.action = 'keep'"
        " AND k.added = 1 AND k.confirmed = 1 AND k.undone_at IS NULL)"
    ).fetchone()[0]
    tiles = []
    if proposed:
        tiles = [
            ("Kept by you", pressed.get("keep", 0))
            + (f"of {proposed.get('delete', 0):,} it proposed to delete",),
            ("Deleted by you", pressed.get("delete", 0))
            + (f"of {proposed.get('keep', 0):,} it proposed to keep",),
            ("Let go by you", let_go, "reviewed and left to go"),
        ]
    return fk.stats(
        "You against the judge",
        tiles,
        note="Each figure counts titles, not presses, and a press taken back counts for nothing."
        " Kept and deleted are set against the verdict the judge held when the press was made."
        " Deleted is a title you marked for deletion that is still marked or has since gone."
        " Let go is a title seen in review and left as the judge proposed.",
        empty="The judge has proposed nothing yet.",
    )


def by_genre(held: list[dict[str, Any]]) -> dict[str, Any]:
    """The space each genre's titles take, the largest first, against the whole library."""
    total = sum(t["size"] for t in held)
    sizes: dict[str, float] = {}
    for t in held:
        for genre in t["genres"]:
            sizes[genre] = sizes.get(genre, 0.0) + t["size"]
    top = sorted(sizes, key=lambda g: (-sizes[g], g))[:GENRES]
    note = (
        f"Each bar is a genre's titles against the {gb(total)} the library holds. A title with"
        " several genres counts under each, so the bars can add up to more than the library."
    )
    if len(sizes) > len(top):
        note += f" The {len(top)} largest of {len(sizes)} genres."
    bare = sum(1 for t in held if not t["genres"])
    if bare:
        note += f" {titles(bare)} with no genre {'is' if bare == 1 else 'are'} in none."
    return fk.bars(
        "Where the space is",
        [(g, sizes[g], gb(sizes[g])) for g in top],
        of=total,
        note=note,
        empty="No title with a file has a genre yet.",
    )


def ratings(held: list[dict[str, Any]]) -> dict[str, Any]:
    """How many titles the library holds in each band of IMDb score."""
    rows = fk.bands([t["score"] for t in held], SCORES)
    scored = sum(n for _, n in rows)
    note = f"{scored:,} of the {titles(len(held))} with a file, by IMDb score."
    if scored < len(held):
        note += f" {len(held) - scored:,} with no score {'is' if len(held) - scored == 1 else 'are'} left out."
    return fk.bars(
        "Library ratings", rows, note=note, empty="No title with a file has an IMDb score yet."
    )


def decades(held: list[dict[str, Any]]) -> dict[str, Any]:
    """How many titles the library holds from each decade, and the space they take."""
    groups: dict[int, list[float]] = {}
    for t in held:
        if t["year"] in YEARS:
            groups.setdefault(t["year"] // 10 * 10, []).append(t["size"])
    dated = sum(len(sizes) for sizes in groups.values())
    note = "Titles with a file by the decade of their year, then the space they take."
    if dated < len(held):
        note += f" {len(held) - dated:,} with no year {'is' if len(held) - dated == 1 else 'are'} left out."
    return fk.bars(
        "Library by decade",
        [
            (f"{d}s", len(groups[d]), f"{len(groups[d]):,} · {gb(sum(groups[d]))}")
            for d in sorted(groups)
        ],
        note=note,
        empty="No title with a file has a year yet.",
    )


def build(con: sqlite3.Connection, *, tz: str = "UTC") -> list[dict[str, Any]]:
    """Every section, the most telling first, each read on the one connection ``mount`` gives."""
    runs, held = acted(con), library(con)
    return [
        space(runs, held, tz),
        each_run(runs, tz),
        against(con),
        by_genre(held),
        ratings(held),
        decades(held),
    ]


def mount(app: Any, templates: Any, db: DB, tz: str, context: Any) -> None:
    """The Reports page and the phone's route. fieldkit calls ``build`` inside one read
    transaction, so every query runs on the connection it is given."""
    fk.mount(app, templates, build=lambda con: build(con, tz=tz), db=db, context=context)
