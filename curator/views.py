"""What the pages show, read from the database and the services; the phone's API reads the same."""

from __future__ import annotations

import datetime as dt
import json
import logging
import threading
import time
from typing import Any

from . import allow, buttons, ingest, lists, review
from .arr import TAG_DELETE, TAG_KEEP, ArrError, TagClient
from .config import Settings
from .db import DB, count_rows, latest_doc
from .document import JUDGE_FIELDS, LIBRARIES, find, moment
from .text import imdb_link, service_link

log = logging.getLogger(__name__)
SERVICE = {"film": "Radarr", "tv": "Sonarr"}
SHOWN_JUDGE = {name for names in JUDGE_FIELDS.values() for name in names}
LIVE_TTL = 10.0  # seconds a read of the live tags serves a page before it is read again


def card_state(view: dict, item: dict, section: str) -> dict:
    """What a card says about its tags, and which buttons it offers."""
    if section == "deleted":
        return {"note": "", "buttons": []}
    lv = view.get("live")
    has_keep = lv is not None and item["id"] in lv.get(TAG_KEEP, frozenset())
    has_del = lv is not None and item["id"] in lv.get(TAG_DELETE, frozenset())
    if tag := view.get("removing", {}).get(item["id"]):
        seen = (
            "still present" if lv is not None and item["id"] in lv.get(tag, ()) else "not verified"
        )
        service = SERVICE[view["library"]]
        return {
            "note": f"Removal not confirmed. {tag} is {seen}. Check the tag in {service} and reload.",
            "removing": True,
            "tone": "",
            "buttons": [],
        }
    if item["id"] in view["pending"]:
        return {
            "note": f"Sent to {SERVICE[view['library']]}; waiting for it to show. Reload in a minute.",
            "tone": "",
            "buttons": [],
        }
    mine = view["mine"].get(item["id"])
    if mine and lv is not None and item["id"] not in lv.get(mine, frozenset()):
        mine = None
    if mine == TAG_KEEP:
        return {
            "note": "Kept. It will not be deleted.",
            "tone": "kept",
            "buttons": [("undo", "Undo")],
        }
    if mine == TAG_DELETE and has_keep:
        # cleanup-keep outranks cleanup-eligible in the engines' plan
        return {
            "note": f"Kept: it carries {TAG_KEEP}, which outranks this app's Delete instead.",
            "tone": "kept",
            "buttons": [("undo", "Undo Delete instead")],
        }
    if mine == TAG_DELETE:
        return {
            "note": "Marked for deletion at the next run.",
            "tone": "gone",
            "buttons": [("undo", "Undo")],
        }
    if has_keep:
        return {
            "note": f"Kept: it carries {TAG_KEEP}, set outside this app.",
            "tone": "kept",
            "buttons": [],
        }
    out: dict[str, Any] = {"note": "", "buttons": []}
    if has_del:
        out.update(
            note=f"Marked for deletion: it carries {TAG_DELETE}, set outside this app.",
            tone="gone",
        )
    if "keep" in item["actions"]:
        # The judge already keeps these for a year; this Keep is the lasting one.
        out["buttons"].append(("keep", "Keep forever" if section == "kept" else "Keep"))
    if "delete" in item["actions"] and not has_del:
        out["buttons"].append(("delete", "Delete instead"))
    return out


def overlay(row: dict, tags: dict[str, frozenset[int]] | None) -> dict:
    """A cached title with the two decision tags as the service holds them now, so a change
    made since the last full read (here or elsewhere) shows on the next page load."""
    if tags is not None:
        held = set(row["tags"]) - {TAG_KEEP, TAG_DELETE}
        row["tags"] = sorted(held | {t for t in (TAG_KEEP, TAG_DELETE) if row["id"] in tags[t]})
    return row


def _allowed(
    r: Any, tags: dict[str, frozenset[int]] | None, ids: dict[int, str], removing: dict[int, str]
) -> dict[str, Any]:
    """A cached title as the allow list shows it."""
    row = overlay(allow.decode(r), tags)
    row["why"] = allow.reasons(row["library"], row)
    row["imdb_id"] = ids.get(row["id"], "")
    row["removing"] = removing.get(row["id"])
    row["mine"] = TAG_KEEP in row["tags"]  # added by hand, so this app can take it off
    row["removal_warning"] = ""
    if row["mine"] and TAG_DELETE in row["tags"] and not row["removing"]:
        row["removal_warning"] = (
            "Removing cleanup-keep leaves cleanup-eligible in place. The next run will delete"
            " this title unless something else protects it."
        )
    return row


class Views:
    """The reads the pages and the phone share, with the last tags read from each service."""

    def __init__(self, s: Settings, db: DB, clients: dict[str, TagClient]) -> None:
        self.s, self.db, self.clients = s, db, clients
        self.live_cache: dict[str, tuple[float, dict[str, frozenset[int]]]] = {}
        self._presses = dict.fromkeys(LIBRARIES, 0)  # how many have ended, for a read under way
        self._cache_lock = threading.Lock()

    def imdb_ids(self, library: str) -> dict[int, str]:
        """Every IMDb id on record for a library, by the service's id for the title."""
        rows = self.db.all("SELECT id, imdb_id FROM links WHERE library = ?", library)
        return {r["id"]: r["imdb_id"] for r in rows}

    def live(self, library: str, fresh: bool = False) -> dict[str, frozenset[int]]:
        cached = self.live_cache.get(library)
        if cached and not fresh and time.monotonic() - cached[0] < LIVE_TTL:
            return cached[1]
        began = self._presses[library]
        tags = self.clients[library].tagged()
        with self._cache_lock:
            # One that a press ended during may hold the tags from before it: shown once, not kept.
            if self._presses[library] == began:
                self.live_cache[library] = (time.monotonic(), tags)
        return tags

    def forget(self, library: str) -> None:
        """A press has ended, done or not: the next page reads the tags again."""
        with self._cache_lock:
            self._presses[library] += 1
            self.live_cache.pop(library, None)

    def week_view(self, library: str, links: bool = True) -> dict:
        latest = latest_doc(self.db, library)
        view: dict[str, Any] = {"library": library, "doc": None, "live": None, "error": ""}
        if latest is None:
            return view
        doc_id, doc = latest
        view.update(
            doc=doc, doc_id=doc_id, token=buttons.form_token(self.s.key(library), library, doc_id)
        )
        at = moment(doc["generated_at"])
        view["stale"] = bool(at and (dt.datetime.now(dt.UTC) - at).days >= self.s.stale_days)
        view["run_key"] = ingest.run_key(doc, doc_id)
        view["imdb"] = self.imdb_ids(library) if links else {}
        view["marks"] = review.marks(self.db, library)
        try:
            view["likely"] = lists.keep_chances(self.db, library, doc)
        except Exception:  # pylint: disable=broad-exception-caught
            # The order is a convenience: a fault in it must never take a page down.
            log.exception("could not estimate the keeps for %s", library)
            view["likely"] = {}
        ids = {i["id"] for k in ("going", "later", "kept", "needs_you") for i in doc.get(k) or []}
        # Taps are reconciled with the tags (a pending add confirmed, a removed tag's tap closed)
        # only under the lock the buttons hold and on a read taken inside it, so an older read
        # can never close a tap a press has just recorded. When a press holds the lock, the page
        # shows the taps as they stand and the next load reconciles.
        reconciled = ingest.LOCK.acquire(blocking=False)  # pylint: disable=consider-using-with
        try:
            try:
                view["live"] = self.live(library, fresh=reconciled)
            except ArrError as exc:
                view["error"] = str(exc)
            if reconciled and view["live"] is not None:
                allow.reconcile(self.db, library, view["live"])  # off-list titles' taps too
            view["removing"] = allow.removals(self.db, library)
            # One read finds the few titles with a press still open; only those are settled.
            open_taps = self.db.all(
                "SELECT DISTINCT item_id FROM taps WHERE library = ? AND page = 'week'"
                " AND added = 1 AND undone_at IS NULL",
                library,
            )
            taps = {}
            for item_id in ids.intersection(row["item_id"] for row in open_taps):
                if reconciled and view["live"] is not None:
                    taps[item_id] = buttons.settle(self.db, library, item_id, view["live"])
                else:
                    taps[item_id] = buttons.open_tap(self.db, library, item_id)
        finally:
            if reconciled:
                ingest.LOCK.release()
        mine, pending = {}, {}
        for item_id, tap in taps.items():
            if tap and not tap["confirmed"]:
                pending[item_id] = tap["tag"]
            elif tap:
                mine[item_id] = tap["tag"]
        view["mine"], view["pending"] = mine, pending
        view["going"] = review.still_going(view)
        return view

    def live_or_none(self, library: str, fresh: bool = True) -> dict[str, frozenset[int]] | None:
        """The decision tags read now, or None when the service is unset or could not be read."""
        if not self.clients[library].configured:
            return None
        # fresh: one tag read per library per page, and a reload must show a change at once.
        # Under the lock (when free) the read also closes taps whose tag it shows gone.
        held = fresh and ingest.LOCK.acquire(blocking=False)  # pylint: disable=consider-using-with
        try:
            tags = self.live(library, fresh)
            if held:
                allow.reconcile(self.db, library, tags)
            return tags
        except ArrError:
            return None
        finally:
            if held:
                ingest.LOCK.release()

    def allow_rows(
        self, library: str, q: str, why: str = "", adding: bool = False, fresh: bool = True
    ) -> dict[str, Any]:
        """The titles on the allow list, those added by hand first. `adding` searches the whole
        library, on the list or not; not `fresh` lets the last tags read do."""
        lib = library if library in LIBRARIES else ""
        why = why if why in allow.WHY else ""
        q = q.strip()[:100]
        sql = "SELECT * FROM catalogue WHERE (? = '' OR library = ?) AND found(?, title, year)"
        rows = []
        # A removal still waiting is settled only by a fresh read; the last tags would keep it waiting.
        now_tags = {
            name: self.live_or_none(name, fresh or bool(allow.removals(self.db, name)))
            for name in LIBRARIES
        }
        ids = {name: self.imdb_ids(name) for name in LIBRARIES}
        removing = {name: allow.removals(self.db, name) for name in LIBRARIES}
        # The Add view lists nothing until it is searched: the whole library is not a list to read.
        for r in (
            self.db.all(sql + " ORDER BY title COLLATE NOCASE", lib, lib, q)
            if q or not adding
            else ()
        ):
            name = r["library"]
            row = _allowed(r, now_tags[name], ids[name], removing[name])
            if (adding or row["why"]) and (not why or why in row["why"]):
                rows.append(row)
        if not adding:
            rows.sort(key=lambda row: not row["mine"])  # stable: by title within each half
        counts = {
            name: count_rows(self.db, "SELECT count(*) FROM catalogue WHERE library = ?", name)
            for name in LIBRARIES
        }
        return {
            "rows": rows,
            "by_hand": sum(row["mine"] for row in rows),
            "library": lib,
            "q": q,
            "why": why,
            "adding": adding,
            "counts": counts,
            "refreshed": {name: self.db.get(f"allow_refresh:{name}", {}) for name in LIBRARIES},
            "unread": [name for name in LIBRARIES if now_tags[name] is None and counts[name]],
        }

    def allow_row(self, library: str, item_id: int) -> dict[str, Any] | None:
        """One title as the allow list has it, just after a press on it."""
        r = self.db.one("SELECT * FROM catalogue WHERE library = ? AND id = ?", library, item_id)
        if not r:
            return None
        tags = self.live_or_none(library)
        return _allowed(r, tags, self.imdb_ids(library), allow.removals(self.db, library))

    def run_count(self, library: str) -> int:
        """How many runs the engines have published, of one library or of both."""
        sql = "SELECT count(*) FROM runs WHERE (? = '' OR library = ?)"
        return count_rows(self.db, sql, library, library)

    def runs(self, library: str, offset: int, size: int) -> list:
        """The engines' runs from `offset` on, newest first."""
        return self.db.all(
            "SELECT * FROM runs WHERE (? = '' OR library = ?)"
            " ORDER BY generated_at DESC, library LIMIT ? OFFSET ?",
            library,
            library,
            size,
            offset,
        )

    def run(self, library: str, run_key: str):
        """One run's row, or None. An address from when a run without a usable id was named
        `doc-<document>` still opens it, unless an engine's run has that name."""
        return self.db.one(
            "SELECT * FROM runs WHERE library = ? AND run_key IN (?, '_' || ?)"
            " ORDER BY run_key = ? DESC LIMIT 1",
            library,
            *(run_key[:200],) * 3,
        )

    def run_parts(self, row) -> dict[str, Any]:
        """Everything a run's page shows, from its row."""
        summary = json.loads(row["summary"])
        groups = {k: v for k, v in summary.items() if isinstance(v, dict) and k != "digest"}
        singles = {k: v for k, v in summary.items() if not isinstance(v, dict) and k != "digest"}
        return {
            "run": row,
            "blocks": json.loads(row["blocks"]),
            "funnel": groups.pop("plan", {}),
            # figures already shown under fixed names are not listed a second time
            "judge": {k: v for k, v in groups.pop("judge", {}).items() if k not in SHOWN_JUDGE},
            "executor": groups.pop("executor", {}),
            "groups": groups,
            "singles": singles,
            "deleted": self.db.all(
                "SELECT * FROM actions WHERE library = ? AND run_key = ? ORDER BY size_gb DESC",
                row["library"],
                row["run_key"],
            ),
        }

    def title(self, library: str, item_id: int) -> dict[str, Any] | None:
        """One title and all that has happened to it, or None when nothing knows it."""
        one, every = self.db.one, self.db.all
        t = one("SELECT * FROM titles WHERE library = ? AND id = ?", library, item_id)
        c = one("SELECT * FROM catalogue WHERE library = ? AND id = ?", library, item_id)
        if not t and not c:
            return None
        named = t or c
        now_tags = self.live_or_none(library) if c else None
        cat = overlay(allow.decode(c), now_tags) if c else None
        latest = latest_doc(self.db, library)
        on_list = find(latest[1], item_id) if latest else None
        known = one("SELECT imdb_id FROM links WHERE library = ? AND id = ?", library, item_id)
        mine = "WHERE library = ? AND item_id = ? ORDER BY"
        return {
            "library": library,
            "item_id": item_id,
            "heading": named["title"],
            "year": named["year"],
            "t": dict(t) if t else None,
            "cat": cat,
            "why": allow.reasons(library, cat) if cat else [],
            "on_list": on_list[0] if on_list else "",
            "verdicts": every(f"SELECT * FROM verdicts {mine} id DESC", library, item_id),
            "actions": every(f"SELECT * FROM actions {mine} at DESC", library, item_id),
            "taps": every(f"SELECT * FROM taps {mine} id DESC", library, item_id),
            "link": service_link(self.s, library, cat["slug"] if cat else ""),
            "out": imdb_link(known["imdb_id"] if known else "", named["title"], named["year"]),
            "tags_live": now_tags is not None,
        }
