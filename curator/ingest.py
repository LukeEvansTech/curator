"""Keeping an accepted document: the document itself, then the tables the pages read."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
from typing import Any

from . import document as d
from .db import DB, STALE_PASSES

# The engines' own run id rule (acting.py RUN_ID); anything else is named by the document instead.
RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
# It starts with a character no run id may start with, so the two never name the same run.
DOCUMENT_KEY = "_doc-"
# One publish or button press at a time: a publish's stale check reads before it writes, and a
# press must act on the document that is latest when its tag changes, not when it was checked.
LOCK = threading.Lock()


class Stale(ValueError):
    """Older than the document already held; a replayed old one must not replace a newer one."""


def document_key(document_id: int) -> str:
    return f"{DOCUMENT_KEY}{document_id}"


def run_key(doc: dict, document_id: int) -> str:
    """How a run is named in URLs: the engine's run id, or the document's id when it has no usable one."""
    return doc["run_id"] if RUN_ID.match(doc["run_id"]) else document_key(document_id)


def _digest_text(digest: dict) -> str:
    """The digest as one block: the push title and message, then the full report."""
    head = "\n".join(digest[k] for k in ("title", "message") if digest.get(k))
    body = digest.get("text", "")
    return f"{head}\n\n{body}".strip() if head and body else (head or body)


def _gb(items: list[dict]) -> float:
    return round(sum(float(i.get("size_gb") or 0) for i in items), 2)


def accept(db: DB, library: str, body: bytes, doc: dict) -> tuple[int, bool]:
    """Store a validated document. Returns (document id, whether it was new)."""
    sha = hashlib.sha256(body).hexdigest()
    with LOCK, db.tx() as c:
        same = c.execute(
            "SELECT id FROM documents WHERE library = ? AND sha256 = ?", (library, sha)
        ).fetchone()
        if same:
            return int(same["id"]), False  # an engine retrying a publish that already landed
        held = c.execute(
            "SELECT generated_at FROM documents WHERE library = ? "
            "ORDER BY generated_at DESC LIMIT 1",
            (library,),
        ).fetchone()
        if held and d.moment(doc["generated_at"]) < d.moment(held["generated_at"]):  # type: ignore[operator]
            raise Stale("an older document than the one already held")
        cur = c.execute(
            "INSERT INTO documents (library, version, run_id, generated_at, sha256, size, body, doc)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                library,
                doc["version"],
                doc["run_id"],
                doc["generated_at"],
                sha,
                len(body),
                body.decode("utf-8"),
                json.dumps(doc, separators=(",", ":")),
            ),
        )
        doc_id = int(cur.lastrowid or 0)
        _record(c, library, doc_id, doc)
        return doc_id, True


def record_run(c: sqlite3.Connection, library: str, doc_id: int, doc: dict) -> None:
    """The run's own row, and what it deleted."""
    key = run_key(doc, doc_id)
    at = doc["generated_at"]
    received = c.execute("SELECT received_at FROM documents WHERE id = ?", (doc_id,)).fetchone()[0]
    summary = doc.get("summary") or {}
    j = d.judge(summary)
    row: dict[str, Any] = {
        "library": library,
        "run_key": key,
        "run_id": doc["run_id"],
        "document_id": doc_id,
        "version": doc["version"],
        "mode": doc["mode"],
        "generated_at": at,
        "received_at": received,
        "next_run_at": doc["next_run_at"],
        "cap": doc["cap"],
        "blocks": json.dumps(doc["blocks"]),
        "going_n": len(doc["going"]),
        "going_gb": _gb(doc["going"]),
        "later_n": len(doc["later"]),
        "kept_n": len(doc["kept"]),
        "needs_n": len(doc["needs_you"]),
        "deleted_n": len(doc["deleted"]),
        "deleted_gb": _gb(doc["deleted"]),
        "summary": json.dumps(summary),
        "digest": _digest_text(summary.get("digest") or {}),
        "judge_status": j["status"],
        "judge_batches": j["batches"],
        "judge_failed": j["failed"],
        "tokens_in": j["tokens_in"],
        "tokens_out": j["tokens_out"],
        "model": j["model"],
    }
    cols = ", ".join(row)
    marks = ", ".join("?" for _ in row)
    updates = ", ".join(f"{k} = excluded.{k}" for k in row if k not in ("library", "run_key"))
    c.execute(
        f"INSERT INTO runs ({cols}) VALUES ({marks}) ON CONFLICT(library, run_key) DO UPDATE SET "  # nosec B608
        f"{updates}, documents = runs.documents + 1",
        tuple(row.values()),
    )
    for item in doc["deleted"]:
        c.execute(
            "INSERT OR IGNORE INTO actions (library, item_id, kind, title, year, size_gb,"
            " reason, at, run_key) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                library,
                item["id"],
                "would-delete" if item["simulated"] or doc["mode"] != "act" else "deleted",
                item["title"],
                item["year"],
                item["size_gb"],
                item["reason"],
                at,
                key,
            ),
        )


def _record(c: sqlite3.Connection, library: str, doc_id: int, doc: dict) -> None:
    record_run(c, library, doc_id, doc)
    at = doc["generated_at"]
    for section in d.SECTIONS:
        for item in doc[section]:
            _title(c, library, doc_id, at, item, partial=section == "deleted")
            if section != "deleted":
                _verdict(c, library, doc_id, doc, section, item)
    c.execute(STALE_PASSES)


TITLE_FACTS = (
    "title",
    "year",
    "size_gb",
    "imdb_score",
    "imdb_votes",
    "plays",
    "finished_by",
    "origin",
    "requested_by",
    "overview",
)


def _fact(name: str, partial: bool) -> str:
    """How an upsert sets one stored fact. A deletion entry is partial: it carries identity, title,
    year and size, so a fact it leaves blank keeps what an earlier entry stored."""
    if not partial:
        return f"{name} = excluded.{name}"
    if name == "title":  # a missing title is filled in as "#<id>" by validation
        return (
            "title = CASE WHEN excluded.title = '#' || excluded.id"
            " THEN titles.title ELSE excluded.title END"
        )
    return f"{name} = COALESCE(NULLIF(excluded.{name}, ''), titles.{name})"


def _title(
    c: sqlite3.Connection, library: str, doc_id: int, at: str, item: dict, partial: bool = False
) -> None:
    cols = ", ".join(TITLE_FACTS)
    marks = ", ".join("?" for _ in TITLE_FACTS)
    updates = ", ".join(_fact(name, partial) for name in TITLE_FACTS)
    c.execute(
        f"INSERT INTO titles (library, id, {cols}, first_seen, last_seen, document_id)"  # nosec B608
        f" VALUES (?, ?, {marks}, ?, ?, ?)"
        f" ON CONFLICT(library, id) DO UPDATE SET {updates},"
        " last_seen = excluded.last_seen, document_id = excluded.document_id",
        (library, item["id"], *(item[name] for name in TITLE_FACTS), at, at, doc_id),
    )


VERDICT_FIELDS = ("section", "verdict", "by", "reason", "proposed_at", "due_at", "simulated")


def _verdict(
    c: sqlite3.Connection, library: str, doc_id: int, doc: dict, section: str, item: dict
) -> None:
    """A new row when the verdict differs from the title's last one; otherwise extend that row."""
    key, at = run_key(doc, doc_id), doc["generated_at"]
    now = {**{k: item[k] for k in VERDICT_FIELDS if k != "section"}, "section": section}
    now["simulated"] = int(now["simulated"])
    last = c.execute(
        "SELECT * FROM verdicts WHERE library = ? AND item_id = ? ORDER BY id DESC LIMIT 1",
        (library, item["id"]),
    ).fetchone()
    if last and all(last[k] == now[k] for k in VERDICT_FIELDS):
        c.execute(
            "UPDATE verdicts SET last_run = ?, last_seen = ? WHERE id = ?", (key, at, last["id"])
        )
        return
    c.execute(
        "INSERT INTO verdicts (library, item_id, section, verdict, by, reason, proposed_at, due_at,"
        " simulated, first_run, last_run, first_seen, last_seen, first_document)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (library, item["id"], *(now[k] for k in VERDICT_FIELDS), key, key, at, at, doc_id),
    )
