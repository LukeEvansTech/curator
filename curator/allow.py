"""The allow list: read from Radarr and Sonarr, cached in `catalogue`, never stored as truth here."""

from __future__ import annotations

import datetime as dt
import json
import logging
import time
from typing import Literal

from fieldkit import notify
from fieldkit.config import Common

from .arr import TAG_DELETE, TAGS, ArrError, TagClient
from .db import DB, ledger
from .ingest import LOCK

log = logging.getLogger(__name__)

# The engines' rating bar (planner.py KEEP_BAR_*): IMDb 6.5 or higher on 5,000 or more votes.
BAR_SCORE = 6.5
BAR_VOTES = 5000
# What an alert calls each library; the ledger and the Runs pages keep `film` and `tv`.
SHOWN = {"film": "Radarr (films)", "tv": "Sonarr (TV)"}
WHY = {
    "keep": "keep tag",
    "cleanup-keep": "cleanup-keep tag",
    "keep-review": "keep-review tag (legacy)",
    "bar": "rating bar",
}


def meets_bar(library: str, row: dict) -> bool:
    """Whether the rating bar protects a title, as the engines decide it.

    `cleanup-eligible` switches the bar off; on TV the bar never protects a Reality series.
    """
    tags = row["tags"]
    if TAG_DELETE in tags:
        return False
    if library == "tv" and any(g.strip().lower() == "reality" for g in row["genres"]):
        return False
    score, votes = row.get("imdb_score"), row.get("imdb_votes")
    return score is not None and votes is not None and votes >= BAR_VOTES and score >= BAR_SCORE


def reasons(library: str, row: dict) -> list[str]:
    """Why a title is on the allow list; empty when it is not."""
    out = [t for t in ("keep", "cleanup-keep", "keep-review") if t in row["tags"]]
    if meets_bar(library, row):
        out.append("bar")
    return out


def decode(row) -> dict:
    r = dict(row)
    r["tags"] = json.loads(r["tags"])
    r["genres"] = json.loads(r["genres"])
    return r


def read(db: DB, library: str, client: TagClient) -> tuple[int | None, str]:
    """Replace one library's cached copy from its service: (titles read, a line for /ops). The
    count is None when the service could not be read."""
    # Under the lock the buttons hold, so a tag change cannot land between the read and the write
    # and then be wiped by an older snapshot.
    with LOCK:
        return _refresh(db, library, client)


def refresh(db: DB, library: str, client: TagClient) -> str:
    """Replace one library's cached copy from its service. Returns a line for /ops."""
    return read(db, library, client)[1]


def refresh_all(
    db: DB, clients: dict[str, TagClient], trigger: str = "schedule", common: Common | None = None
) -> dict[str, str] | Literal[False]:
    """Read every library under the run ledger's lock and record the run. False when another
    read holds the lock. A library that could not be read is a failed source, not an empty one.

    With ``common`` a read that crashes sends its alert at once, and one that reads nothing, or
    leaves a library unread for three days, sends a quiet one, naming the library as ``SHOWN``
    does.
    """
    said = False
    try:
        with ledger.only(db) as mine:
            if not mine:
                return False
            run_id = None
            out: dict[str, str] = {}
            error = None
            try:
                run_id = ledger.start(db, trigger)  # no write transaction is open here
                for library, client in clients.items():
                    began = time.monotonic()
                    try:
                        count, out[library] = read(db, library, client)
                    except Exception as exc:  # recorded, then raised as it always was
                        error = f"{library}: {exc}"
                        ledger.source(db, run_id, library, error=str(exc))
                        raise
                    ledger.source(
                        db,
                        run_id,
                        library,
                        count=count,
                        error=None if count is not None else out[library],
                        seconds=time.monotonic() - began,
                    )
                ledger.finish(db, run_id, common=common, noun="read", shown=SHOWN.get)
            except Exception as exc:
                # said first, so a ledger that cannot be written cannot silence it; still under
                # the lock, so no other read takes this one for interrupted
                said = True
                if common:
                    notify.crashed(db, common, exc, "read")
                if run_id is not None:
                    # no common: the crash has been said, and its reason may quote anything
                    ledger.finish(db, run_id, error=error or type(exc).__name__, noun="read")
                raise
            return out
    except Exception as exc:
        if common and not said:  # the lock itself could not be taken
            notify.crashed(db, common, exc, "read")
        raise


def removals(db: DB, library: str) -> dict[int, str]:
    """An unverified removal blocks another press on the same title."""
    return {
        row["item_id"]: row["tag"]
        for row in db.all("SELECT item_id, tag FROM pending_removals WHERE library = ?", library)
    }


def reconcile(db: DB, library: str, live: dict[str, frozenset[int]]) -> int:
    """Close every open, confirmed tap whose tag a read has just shown to be gone, so Undo can
    never remove a tag somebody adds back later. Call only under LOCK, with a read taken in it."""
    for item_id, tag in removals(db, library).items():
        if item_id not in live.get(tag, frozenset()):
            set_tags(db, library, item_id, tag, False)
            db.run(
                "DELETE FROM pending_removals WHERE library = ? AND item_id = ? AND tag = ?",
                library,
                item_id,
                tag,
            )
    closed = 0
    for tap in db.all(
        "SELECT id, item_id, tag FROM taps WHERE library = ? AND added = 1 AND confirmed = 1"
        " AND undone_at IS NULL",
        library,
    ):
        if tap["item_id"] not in live.get(tap["tag"], frozenset()):
            db.run(
                "UPDATE taps SET undone_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now'),"
                " undo_note = 'tag removed outside this app' WHERE id = ? AND undone_at IS NULL",
                tap["id"],
            )
            closed += 1
    return closed


def _refresh(db: DB, library: str, client: TagClient) -> tuple[int | None, str]:
    at = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        titles = client.library()
        # An empty answer would wipe the last copy and make every tag look gone.
        # A press on This week can come before the first full read.
        if not titles and db.one(
            "SELECT 1 FROM catalogue WHERE library = ?"
            " UNION ALL SELECT 1 FROM taps WHERE library = ? AND added = 1"
            " AND confirmed = 1 AND undone_at IS NULL"
            " UNION ALL SELECT 1 FROM pending_removals WHERE library = ? LIMIT 1",
            library,
            library,
            library,
        ):
            raise ArrError("The library returned no titles. The list and presses are unchanged.")
    except ArrError as exc:
        result = {"at": at, "ok": False, "message": str(exc)}
        db.put(f"allow_refresh:{library}", result)
        log.warning("allow list refresh for %s failed: %s", library, exc)
        return None, str(exc)
    with db.tx() as c:
        c.execute("DELETE FROM catalogue WHERE library = ?", (library,))
        c.executemany(
            "INSERT INTO catalogue (library, id, title, year, size_gb, imdb_score, imdb_votes,"
            " genres, tags, slug) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    library,
                    t["id"],
                    t["title"],
                    t["year"],
                    t["size_gb"],
                    t["imdb_score"],
                    t["imdb_votes"],
                    json.dumps(t["genres"]),
                    json.dumps(t["tags"]),
                    t["slug"],
                )
                for t in titles
            ],
        )
        c.executemany(
            "INSERT INTO links (library, id, imdb_id) VALUES (?, ?, ?)"
            " ON CONFLICT (library, id) DO UPDATE SET imdb_id = excluded.imdb_id",
            [(library, t["id"], t["imdb_id"]) for t in titles if t["imdb_id"]],
        )
    reconcile(
        db, library, {tag: frozenset(x["id"] for x in titles if tag in x["tags"]) for tag in TAGS}
    )
    message = f"{len(titles):,} titles read"
    db.put(f"allow_refresh:{library}", {"at": at, "ok": True, "message": message})
    return len(titles), message


def set_tags(db: DB, library: str, item_id: int, tag: str, present: bool) -> None:
    """Keep the cached copy in step after this app changed a tag."""
    row = db.one("SELECT tags FROM catalogue WHERE library = ? AND id = ?", library, item_id)
    if not row:
        return
    tags = set(json.loads(row["tags"]))
    if present:
        tags.add(tag)
    else:
        tags.discard(tag)
    db.run(
        "UPDATE catalogue SET tags = ? WHERE library = ? AND id = ?",
        json.dumps(sorted(tags)),
        library,
        item_id,
    )
