"""The buttons: the only writes this app makes outside its own database.

This week (/): Keep (labelled Keep forever on a title the judge keeps for a year) adds cleanup-keep,
Delete instead adds cleanup-eligible, Undo removes the tag that button added. Only for ids in the
latest document, only the actions it offers for that id, and undo only for a tag the taps table says
this app added. Allow list (/allow): add or remove cleanup-keep on a title the services listed.
Nothing else, and never the `keep` tag.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import time
from contextlib import contextmanager
from dataclasses import dataclass

from . import allow
from .arr import TAG_DELETE, TAG_KEEP, TagClient, Unconfirmed
from .db import DB, latest_doc
from .document import find, moment
from .ingest import LOCK

TAG_FOR = {"keep": TAG_KEEP, "delete": TAG_DELETE}
# An add the service took but had not shown is this app's only if the tag appears within this
# long of the press; after that the tag could as well be somebody else's, so it is never undone.
PENDING_GRACE = dt.timedelta(minutes=2)
# The phone gives up on a press after 20 seconds and says it failed, so none may land later:
# seconds a press waits for its turn, and then until its tag change must have been sent.
PRESS_WAIT = 5
PRESS_LIMIT = 15


class Refused(Exception):
    """A press this app will not carry out, with the status to answer it with."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


@contextmanager
def turn():
    """LOCK for one press, or a refusal when a library read or a publish keeps it. Gives the
    time by which the press must have sent its tag change."""
    by = time.monotonic() + PRESS_LIMIT
    if not LOCK.acquire(timeout=PRESS_WAIT):  # pylint: disable=consider-using-with
        raise Refused(503, "Not done: the library is being read. Try again in a minute.")
    try:
        yield by
    finally:
        LOCK.release()


@dataclass(frozen=True)
class Done:
    message: str
    changed: bool


def form_token(key: str, library: str, document_id: int) -> str:
    """What a This week button must send back: proof it was drawn from the current document."""
    if not key:
        return ""
    msg = f"form\n{library}\n{document_id}".encode()
    return hmac.new(key.encode(), msg, hashlib.sha256).hexdigest()


def open_tap(db: DB, library: str, item_id: int, page: str = "week"):
    """The latest press on a page that added a tag and has not been undone."""
    return db.one(
        "SELECT * FROM taps WHERE library = ? AND item_id = ? AND page = ? AND added = 1"
        " AND undone_at IS NULL ORDER BY id DESC LIMIT 1",
        library,
        item_id,
        page,
    )


def settle(db: DB, library: str, item_id: int, live: dict[str, frozenset[int]], page: str = "week"):
    """The open tap on a title, with a pending add confirmed or given up as the tags now show.

    Returns None when there is none; a tap whose `confirmed` is still 0 is waiting.
    """
    tap = open_tap(db, library, item_id, page)
    if tap is None:
        return None
    if tap["confirmed"]:
        if item_id not in live.get(tap["tag"], frozenset()):
            # Seen gone: whatever tag appears later is not this app's to undo.
            close_tap(db, tap["id"], "tag removed outside this app")
            allow.set_tags(db, library, item_id, tap["tag"], False)
            return None
        return tap
    at = moment(tap["at"])
    fresh = at is not None and dt.datetime.now(dt.timezone.utc) - at <= PENDING_GRACE
    if fresh and item_id in live.get(tap["tag"], frozenset()):
        db.run("UPDATE taps SET confirmed = 1 WHERE id = ?", tap["id"])
        allow.set_tags(db, library, item_id, tap["tag"], True)  # as an immediate success does
        return open_tap(db, library, item_id, page)
    if not fresh:
        close_tap(db, tap["id"], "never confirmed by the service")
        return None
    return tap


def close_tap(db: DB, tap_id: int, note: str) -> None:
    db.run(
        "UPDATE taps SET undone_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now'), undo_note = ?"
        " WHERE id = ? AND undone_at IS NULL",
        note,
        tap_id,
    )


def clear_mark(db: DB, library: str, item_id: int) -> None:
    """Drop a title's pass or put-off from the one-at-a-time review: a tag from any page has
    answered it, or the mark was taken back. Undoing that tag then leaves the title to be asked."""
    db.run("DELETE FROM reviews WHERE library = ? AND item_id = ?", library, item_id)


def _record(
    db: DB,
    library: str,
    item_id: int,
    page: str,
    action: str,
    tag: str,
    added: bool,
    doc_id,
    confirmed: bool = True,
):
    db.run(
        "INSERT INTO taps (library, item_id, page, action, tag, added, confirmed, document_id)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        library,
        item_id,
        page,
        action,
        tag,
        int(added),
        int(confirmed),
        doc_id,
    )


def listed(db: DB, key: str, library: str, item_id: int, token: str) -> tuple[int, str, dict]:
    """The latest document's id, with the section and entry it gives a title, for a press drawn
    from that document and no other. Call under LOCK."""
    latest = latest_doc(db, library)
    if latest is None:
        raise Refused(404, "No list has been published for that library yet.")
    doc_id, doc = latest
    expected = form_token(key, library, doc_id)
    if not expected or not hmac.compare_digest(expected.encode(), token.encode()):
        raise Refused(409, "The list has changed since this page was loaded. Reload it.")
    found = find(doc, item_id)
    if found is None:
        raise Refused(404, "That title is not on the current list.")
    return doc_id, found[0], found[1]


def _unconfirmed(
    db: DB,
    library: str,
    item_id: int,
    tag: str,
    note: str = "undo sent, not confirmed by the service",
) -> None:
    # Relinquish ownership and retain the removal request together. Never replay it
    # automatically, even if an external edit leaves the same tag on the title.
    with db.tx() as c:
        c.execute(
            "UPDATE taps SET undone_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now'),"
            " undo_note = ?"
            " WHERE library = ? AND item_id = ? AND tag = ? AND added = 1 AND undone_at IS NULL",
            (note, library, item_id, tag),
        )
        c.execute(
            "INSERT OR IGNORE INTO pending_removals (library, item_id, tag) VALUES (?, ?, ?)",
            (library, item_id, tag),
        )


def _check_removal(db: DB, library: str, item_id: int) -> None:
    if item_id in allow.removals(db, library):
        raise Refused(409, "Removal not confirmed. Check the tag in the service and reload.")


def week(
    db: DB, client: TagClient, key: str, library: str, item_id: int, action: str, token: str
) -> Done:
    """One This week button."""
    if action not in ("keep", "delete", "undo"):
        raise Refused(400, "That button does not exist.")
    if not client.configured:
        raise Refused(503, "The service for this library is not configured.")
    with turn() as by:  # from the document check to the tag change: a publish cannot slip between
        doc_id, _, item = listed(db, key, library, item_id, token)
        live = client.tagged()
        allow.reconcile(db, library, live)  # every tap this read shows gone, not only this title's
        _check_removal(db, library, item_id)
        mine = settle(db, library, item_id, live)
        if mine and not mine["confirmed"]:
            raise Refused(
                409, "Still waiting for the service to show the last change. Try again in a minute."
            )
        if mine and item_id not in live.get(mine["tag"], frozenset()):
            # The tag this app added has been taken off elsewhere: nothing is left to undo.
            close_tap(db, mine["id"], "tag removed outside this app")
            mine = None

        if action == "undo":
            if not mine:
                raise Refused(409, "There is nothing of this app's to undo on that title.")
            try:
                client.remove(item_id, mine["tag"], by)
            except Unconfirmed:
                # Sent but not seen to go: give up ownership, so a tag somebody adds back later
                # can never be taken for this app's and removed by another Undo.
                _unconfirmed(db, library, item_id, mine["tag"])
                raise
            close_tap(db, mine["id"], "undone")
            allow.set_tags(db, library, item_id, mine["tag"], False)
            return Done("Undone.", True)

        tag = TAG_FOR[action]
        if action not in item["actions"]:
            raise Refused(403, "That is not something this list offers for that title.")
        if mine:
            raise Refused(409, "Undo what this app already did to that title first.")
        if item_id in live.get(tag, frozenset()):
            # Already tagged elsewhere: nothing to add, and nothing this app may later undo.
            return Done(f"It already carries {tag}.", False)
        try:
            client.add(item_id, tag, by)
        except Unconfirmed:
            # Taken but not shown yet: pending, and this app's only if it lands soon (settle).
            _record(db, library, item_id, "week", action, tag, True, doc_id, confirmed=False)
            clear_mark(db, library, item_id)
            raise
        # Recorded once the tag is confirmed, so undo never removes a tag this app did not add.
        _record(db, library, item_id, "week", action, tag, True, doc_id)
        # The tag is the answer from here on. A write the service refused leaves the mark alone.
        clear_mark(db, library, item_id)
        allow.set_tags(db, library, item_id, tag, True)
        return Done("Kept." if action == "keep" else "Marked for deletion.", True)


def allow_list(db: DB, client: TagClient, library: str, item_id: int, action: str) -> Done:
    """Add or remove cleanup-keep from the allow list page."""
    if action not in ("add", "remove"):
        raise Refused(400, "That button does not exist.")
    if not db.one("SELECT 1 FROM catalogue WHERE library = ? AND id = ?", library, item_id):
        raise Refused(404, "That title is not in the library as last read. Refresh the list.")
    if not client.configured:
        raise Refused(503, "The service for this library is not configured.")
    with turn() as by:
        live = client.tagged()
        allow.reconcile(db, library, live)
        _check_removal(db, library, item_id)
        has = item_id in live.get(TAG_KEEP, frozenset())
        if action == "add":
            if has:
                allow.set_tags(db, library, item_id, TAG_KEEP, True)
                return Done(f"It already carries {TAG_KEEP}.", False)
            try:
                client.add(item_id, TAG_KEEP, by)
            except Unconfirmed:
                clear_mark(db, library, item_id)  # possibly on: the tag, not the mark, answers
                raise
            clear_mark(db, library, item_id)
            _record(db, library, item_id, "allow", "allow-add", TAG_KEEP, True, None)
            allow.set_tags(db, library, item_id, TAG_KEEP, True)
            return Done(f"Added {TAG_KEEP}.", True)
        if not has:
            _release_keep(db, library, item_id, "tag removed outside this app")
            allow.set_tags(db, library, item_id, TAG_KEEP, False)
            return Done(f"It does not carry {TAG_KEEP}.", False)
        try:
            client.remove(item_id, TAG_KEEP, by)
        except Unconfirmed:
            # Possibly gone: no tag that appears later may be taken for a This week Keep.
            _unconfirmed(db, library, item_id, TAG_KEEP, "removal on the allow list not confirmed")
            raise
        _record(db, library, item_id, "allow", "allow-remove", TAG_KEEP, False, None)
        _release_keep(db, library, item_id, "removed on the allow list")
        allow.set_tags(db, library, item_id, TAG_KEEP, False)
        return Done(f"Removed {TAG_KEEP}.", True)


def _release_keep(db: DB, library: str, item_id: int, note: str) -> None:
    """Close any open tap that owns cleanup-keep on a title: its undo has nothing left to remove."""
    for page in ("week", "allow"):
        tap = open_tap(db, library, item_id, page)
        if tap and tap["tag"] == TAG_KEEP:
            close_tap(db, tap["id"], note)
