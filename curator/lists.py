"""What a page and the JSON API both show, read once here so the two never disagree."""

from __future__ import annotations

import datetime as dt
import json
from typing import Any, Callable
from urllib.parse import parse_qs, urlencode, urlsplit

from fieldkit import pages as fk_pages

from . import doubt
from .db import DB, count_rows
from .document import moment


def searched(referer: str) -> str:
    """The search a page had on when a button was pressed, as "?q=…": only its address holds it."""
    try:
        q = parse_qs(urlsplit(referer).query).get("q", [""])[0][:100]
    except ValueError:
        return ""
    return f"?{urlencode({'q': q})}" if q else ""


def notices(view: dict, when: Callable[[Any], str]) -> list[dict[str, Any]]:
    """The warnings above a library's list on This week, in the order they are shown. Each is
    `tone` ("bad" for a fault, else empty), a `lead`, the `text` after it and any `points`."""
    doc = view.get("doc")
    if not doc:
        return []
    out: list[dict[str, Any]] = []

    def add(tone: str, lead: str, text: str = "", points: list[str] | None = None) -> None:
        out.append({"tone": tone, "lead": lead, "text": text, "points": points or []})

    if doc["mode"] != "act":
        add("", "Dry run.", "Nothing is deleted yet; the buttons still set real tags.")
    if view.get("stale"):
        add(
            "bad",
            "This list is old.",
            f"No document has arrived since {when(doc['generated_at'])}. Check the run on Ops.",
        )
    if doc.get("blocks"):
        add("", "The last run was blocked, so it deleted nothing.", points=list(doc["blocks"]))
    if view.get("live") is None:
        add(
            "bad",
            "The live tags could not be read.",
            f"{view.get('error', '')}. The buttons may not show a tag set elsewhere.",
        )
    return out


def deleted(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    db: DB, library: str, page_no: int, per_page: int, recycle_days: int, q: str = ""
) -> dict[str, Any]:
    """One page of what the runs took, largest first, with the totals over every page. `library`
    is a known library or empty for both. A search `q` narrows the rows, not the totals."""
    now = dt.datetime.now(dt.timezone.utc)
    q = q.strip()[:100]
    where = "WHERE (? = '' OR a.library = ?)"
    match = f"{where} AND found(?, a.title, a.year, a.reason)"
    count = count_rows(
        db, f"SELECT count(*) FROM actions a {match}", library, library, q  # nosec B608
    )
    pg = fk_pages.pager(page_no, per_page, total=count)
    rows = []
    for r in db.all(
        "SELECT a.*, c.slug FROM actions a LEFT JOIN catalogue c"  # nosec B608
        f" ON c.library = a.library AND c.id = a.item_id {match}"
        " ORDER BY a.size_gb DESC, a.at DESC, a.id DESC LIMIT ? OFFSET ?",
        library,
        library,
        q,
        per_page,
        pg.offset,
    ):
        row = dict(r)
        at = moment(row["at"])
        until = at + dt.timedelta(days=recycle_days) if at else None
        row["bin_until"] = until.isoformat() if until else ""
        row["in_bin"] = bool(until and until > now and row["kind"] == "deleted")
        row["badge"] = deleted_badge(row)
        rows.append(row)
    sums = db.one(
        "SELECT coalesce(sum(size_gb), 0) AS gb, count(*) AS n FROM actions a"  # nosec B608
        f" {where} AND a.kind = 'deleted'",
        library,
        library,
    )
    return {
        "rows": rows,
        "library": library,
        "q": q,
        "total": sums["gb"] if sums else 0,
        "deleted_n": sums["n"] if sums else 0,
        "count": count,
        "page_no": pg.page,
        "pages": pg.pages,
        "recycle_days": recycle_days,
    }


def deleted_badge(row: dict) -> dict[str, str]:
    """A deleted title's badge, on the page and on the phone."""
    if row["kind"] != "deleted":
        return {"text": "Dry run", "tone": "warn"}
    if row["in_bin"]:
        return {"text": "In the recycle bin", "tone": "ok"}
    return {"text": "Past the recycle bin", "tone": "plain"}


def deleted_status(row: dict, until_day: str) -> dict[str, str]:
    """The line that says whether a deleted title can still be had back, in its badge's tone.
    `until_day` is the day its recycle bin ends, as shown. The page says how to restore it."""
    if row["kind"] != "deleted":
        text = "Dry run: nothing was deleted."
    elif row["in_bin"]:
        text = f"In the recycle bin until {until_day}. The website says how to restore it."
    else:
        text = f"Past the recycle bin since {until_day}."
    return {"text": text, "tone": row["badge"]["tone"]}


# The most answers given, a list each: the judge is shown fewer, and the reply stays small.
ANSWERS_MOST = 500


def answers(db: DB, library: str) -> dict[str, list[dict[str, Any]]]:
    """What a person has answered about a library's deletion proposals, newest first: `kept` is
    every title kept by a press that still stands, made while the list meant to delete it;
    `let_go` is every title seen and left to go that the list still means to delete (or has).
    The judge is shown these at its next run."""
    facts = "ti.title, ti.year, ti.imdb_score, ti.imdb_votes"
    # The verdict a title had at a moment: its newest row first seen by then.
    verdict = (
        "(SELECT v.verdict FROM verdicts v WHERE v.library = {0}.library"
        " AND v.item_id = {0}.item_id{1} ORDER BY v.id DESC LIMIT 1)"
    )
    kept = db.all(
        f"SELECT t.item_id AS id, max(t.at) AS at, {facts} FROM taps t"  # nosec B608
        " JOIN titles ti ON ti.library = t.library AND ti.id = t.item_id"
        " WHERE t.library = ? AND t.action = 'keep' AND t.added = 1 AND t.confirmed = 1"
        f" AND t.undone_at IS NULL AND {verdict.format('t', ' AND v.first_seen <= t.at')} = 'delete'"
        " GROUP BY t.item_id ORDER BY at DESC, t.item_id LIMIT ?",
        library,
        ANSWERS_MOST,
    )
    held = {row["id"] for row in kept}
    let_go = db.all(
        f"SELECT r.item_id AS id, r.at, {facts} FROM reviews r"  # nosec B608
        " JOIN titles ti ON ti.library = r.library AND ti.id = r.item_id"
        " WHERE r.library = ? AND r.mark = 'pass' AND r.section IN ('going', 'later')"
        f" AND {verdict.format('r', '')} = 'delete'"
        " ORDER BY r.at DESC, r.item_id LIMIT ?",
        library,
        ANSWERS_MOST,
    )
    return {
        "kept": [dict(row) for row in kept],
        "let_go": [dict(row) for row in let_go if row["id"] not in held],
    }


def keep_chances(db: DB, library: str, doc: dict) -> dict[int, dict[str, Any]]:
    """For each title the latest list means to delete: `chance`, the estimate a review list is
    ordered by, and `alike`, how many of the answered titles most like it were kept (`doubt`).
    Empty while there are too few answers to go on."""
    found = answers(db, library)
    waiting = [item for section in ("going", "later") for item in doc.get(section) or []]
    if not waiting or not found["kept"]:
        return {}
    wanted = {row["id"] for rows in found.values() for row in rows} | {i["id"] for i in waiting}
    genres = {
        row["id"]: json.loads(row["genres"])
        for row in db.all("SELECT id, genres FROM catalogue WHERE library = ?", library)
        if row["id"] in wanted
    }

    def facts(row: dict) -> dict:
        return {**row, "genres": genres.get(row["id"])}

    model = doubt.learn(map(facts, found["kept"]), map(facts, found["let_go"]))
    if model is None:
        return {}
    return {
        item["id"]: {
            "chance": doubt.chance(model, facts(item)),
            "alike": doubt.alike(model, facts(item)),
        }
        for item in waiting
    }
