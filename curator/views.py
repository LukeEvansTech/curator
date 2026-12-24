"""What the pages show, read from the database and the services; the phone's API reads the same."""

from __future__ import annotations

import datetime as dt
import logging
import time
from typing import Any

from . import allow, buttons, ingest, lists, review
from .arr import TAG_DELETE, TAG_KEEP, ArrError, TagClient
from .config import Settings
from .db import DB, latest_doc
from .document import moment

log = logging.getLogger(__name__)
SERVICE = {"film": "Radarr", "tv": "Sonarr"}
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


class Views:
    """The reads the pages and the phone share, with the last tags read from each service."""

    def __init__(self, s: Settings, db: DB, clients: dict[str, TagClient]) -> None:
        self.s, self.db, self.clients = s, db, clients
        self.live_cache: dict[str, tuple[float, dict[str, frozenset[int]]]] = {}

    def imdb_ids(self, library: str) -> dict[int, str]:
        """Every IMDb id on record for a library, by the service's id for the title."""
        rows = self.db.all("SELECT id, imdb_id FROM links WHERE library = ?", library)
        return {r["id"]: r["imdb_id"] for r in rows}

    def live(self, library: str, fresh: bool = False) -> dict[str, frozenset[int]]:
        cached = self.live_cache.get(library)
        if cached and not fresh and time.monotonic() - cached[0] < LIVE_TTL:
            return cached[1]
        tags = self.clients[library].tagged()
        self.live_cache[library] = (time.monotonic(), tags)
        return tags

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
