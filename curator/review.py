"""Going through a list one title at a time.

The page shows the first title still waiting for an answer; a press answers it and the next is
drawn. Keep and Delete instead are This week's own buttons (`buttons.week`), so the tag is the
answer here as it is there. The two answers that change no tag are kept in `reviews`: `pass` (seen,
and left as the list has it) and `later` (put off to the end). Neither reaches the engines: a
title left to go goes at the run whether or not anybody looked at it.
"""

from __future__ import annotations

from typing import Any, Callable

from . import allow, buttons
from .arr import TAG_DELETE, TAG_KEEP, TagClient
from .db import DB

# The lists a person can go through, and the sections of a document each one holds.
SCOPES = {"due": ("going", "needs_you"), "later": ("later",), "kept": ("kept",)}
SCOPE_NAMES = {"due": "Due at the next run", "later": "Later", "kept": "Being kept for a year"}
# What the list means to do with a title in each section. A pass agrees with that, so it stands
# while the list means the same: a kept title the judge turns on is asked again, and so is one
# the judge kept in between (`ingest` drops the pass then). The same thing proposed again with a
# new date is not a new question.
VERDICT = {"going": "delete", "later": "delete", "kept": "keep", "needs_you": "none"}
MARKS = ("pass", "later")
PASS_LABEL = {
    "going": "Let it go",
    "later": "Let it go",
    "kept": "Fine for a year",
    "needs_you": "Leave it",
}
PASS_DONE = {
    "going": "Left to go",
    "later": "Left to go",
    "kept": "Left for the year",
    "needs_you": "Left alone",
}
LATER = ("later", "Decide later")
# What an answer is called once given, on the page and on the phone; a pass is PASS_DONE.
DONE = {"keep": "Kept", "delete": "Marked for deletion", "later": "Put off"}
ANSWERED = ("keep", "delete", "pass")  # the stands that are answers; the rest still wait
# The line under each list's heading on This week, on the page and on the phone.
NOTES = {
    "going": "Leave a title alone and the next run deletes it. Keep protects it for good.",
    "going_empty": "Nothing is due at the next run.",
    "needs_you": "Nothing happens to these until somebody decides.",
    "later": "Not yet due, or held back by the cap. A later run takes them, largest first.",
}
ANSWER = {TAG_KEEP: "keep", TAG_DELETE: "delete"}  # a decision tag, as an answer here


def later_note(view: dict, item: dict, section: str, stand: str) -> str:
    """Putting off a decision changes its place in the queue, not the scheduled run."""
    if goes_now(view, item, section, stand):
        acting = view["doc"]["mode"] == "act"
        if view.get("live") is None:
            # A Keep added in the service may already protect this title.
            return " · could still go next run" if acting else " · could still go in a live run"
        return " · still goes next run" if acting else " · would still go in a live run"
    if section == "needs_you":
        return " · waits for you"
    return ""


def choices(section: str, offered: list[tuple[str, str]], note: str) -> tuple[list, list]:
    """The buttons for one title as (main row, second row), each (action, label, look).

    Keep sits on the left and whatever ends in deletion on the right, title after title, so a
    thumb never has to look for them. The pass joins the main row when the list offers only one
    of Keep and Delete instead.
    """
    by_action = dict(offered)
    keep = ("keep", by_action["keep"], "keep") if "keep" in by_action else None
    delete = ("delete", by_action["delete"], "delete") if "delete" in by_action else None
    # Letting a title go ends in its deletion, so it wears that colour; other passes are plain.
    leave = ("pass", PASS_LABEL[section], "delete" if VERDICT[section] == "delete" else "plain")
    later = (LATER[0], LATER[1] + note, "quiet")
    if keep and delete:
        return [keep, delete], [leave, later]
    if keep:
        return [keep, leave], [later]
    return [leave, delete] if delete else [leave], [later]


def marks(db: DB, library: str) -> dict[int, dict]:
    """Every pass and put-off on record for a library, by title."""
    rows = db.all("SELECT * FROM reviews WHERE library = ?", library)
    return {row["item_id"]: dict(row) for row in rows}


def stands(mark: dict | None, section: str, document_id: int) -> str:
    """The mark that still counts for a title now listed under `section`: "pass", "later" or "".

    A put-off lasts for the list it was made on; the next list asks again. A pass lasts while
    the list means the same thing for the title, however often the engines propose it afresh:
    a person who let a title go is not asked again because its proposal lapsed and came back.
    """
    if not mark:
        return ""
    if mark["mark"] == "later":
        return "later" if mark["document_id"] == document_id else ""
    return "pass" if VERDICT.get(mark["section"]) == VERDICT[section] else ""


def standing(view: dict, item: dict, section: str) -> str:
    """Where a title stands: "keep" or "delete" when that decision tag is on it, "sent" when
    the service took a tag from this app and has not shown it, "pass" or "later" when it was
    answered without a tag, "wait" when it still needs an answer, "" when the list offers nothing
    to press for it. `view` is This week's view of its library."""
    item_id = item["id"]
    if item_id in view.get("removing", {}) or item_id in view["pending"]:
        # Not an answer yet: a tag that never lands leaves the title as it was, to be asked again.
        return "sent"
    live = view.get("live")
    if live is None and item_id in view["mine"]:
        return ANSWER[view["mine"][item_id]]
    # cleanup-keep outranks cleanup-eligible in the engines' plan
    for tag in (TAG_KEEP, TAG_DELETE):
        if item_id in (live or {}).get(tag, frozenset()):
            return ANSWER[tag]
    if not item["actions"]:
        return ""
    return stands(view["marks"].get(item_id), section, view["doc_id"]) or "wait"


def goes_now(view: dict, item: dict, section: str, stand: str) -> bool:
    """A pending removal is unanswered, but a live keep still holds the title back."""
    kept = item["id"] in (view.get("live") or {}).get(TAG_KEEP, ())
    return section == "going" and stand != "keep" and not kept


def still_going(view: dict) -> list[dict]:
    """The going list less what a person has kept since the document was published.

    The document is a week's snapshot; a title kept from it is not deleted, so the
    headline count and size leave it out.
    """
    return [
        i
        for i in view["doc"].get("going") or []
        if goes_now(view, i, "going", standing(view, i, "going"))
    ]


def in_order(view: dict, section: str) -> list[dict]:
    """A section's titles as they are asked: This week's order, or, once there are answers enough
    to estimate from (`view["likely"]`), the deletions a person most likely keeps first."""
    items = view["doc"][section]
    likely = view.get("likely") or {}
    if not likely or VERDICT[section] != "delete":
        return items
    # (stable, so ties stay in the list's own order)
    return sorted(items, key=lambda item: -likely.get(item["id"], {}).get("chance", 0.0))


def queue(views: dict[str, dict], scope: str) -> list[dict]:
    """Every title a list holds, films first, each section in the order it is asked."""
    out = []
    for library, view in views.items():
        for section in SCOPES[scope] if view["doc"] else ():
            for item in in_order(view, section):
                stand = standing(view, item, section)
                if stand:
                    out.append(
                        {"library": library, "section": section, "item": item, "stand": stand}
                    )
    return out


def left(views: dict[str, dict], scope: str) -> int:
    """How many titles in a list are not yet answered: waiting, put off, or sent and not shown."""
    return sum(entry["stand"] in ("wait", "later", "sent") for entry in queue(views, scope))


def last_answer(
    views: dict[str, dict], entries: list[dict], last: str, undoable: Callable[[dict], bool]
) -> dict | None:
    """The answer just given, said back with the button that takes it away again. `last` is
    `library-id` from the address, so nothing in it is trusted; `undoable` says whether the tag
    on an entry is this app's to take off."""
    library, _, raw = last.partition("-")
    if library not in views or not (raw.isascii() and raw.isdigit() and len(raw) <= 15):
        return None
    entry = next(
        (e for e in entries if e["library"] == library and e["item"]["id"] == int(raw)), None
    )
    if entry is None or entry["stand"] in ("", "wait"):
        return None
    out = {**entry, "token": views[library]["token"], "undo": "unmark", "tone": ""}
    if entry["stand"] == "pass":
        out.update(text=PASS_DONE[entry["section"]])
    elif entry["stand"] == "later":
        note = later_note(views[library], entry["item"], entry["section"], entry["stand"])
        out.update(text=DONE["later"] + note)
    elif entry["stand"] == "sent":
        out.update(text="Sent, not shown yet", undo="")
    else:
        kept = entry["stand"] == "keep"
        out.update(
            text=DONE[entry["stand"]],
            tone="kept" if kept else "gone",
            undo="undo" if undoable(entry) else "",
        )
    return out


def mark(db: DB, key: str, library: str, item_id: int, kind: str, token: str) -> None:
    """Record a pass or a put-off for a title on the latest list."""
    if kind not in MARKS:
        raise buttons.Refused(400, "That button does not exist.")
    with buttons.turn():  # the document pressed from is still the latest when the mark lands
        doc_id, section, item = buttons.listed(db, key, library, item_id, token)
        db.run(
            "INSERT INTO reviews (library, item_id, mark, section, proposed_at, document_id)"
            " VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (library, item_id) DO UPDATE SET"
            " mark = excluded.mark, section = excluded.section,"
            " proposed_at = excluded.proposed_at, document_id = excluded.document_id,"
            " at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')",
            library,
            item_id,
            kind,
            section,
            item["proposed_at"],
            doc_id,
        )


def press(
    db: DB, client: TagClient, key: str, library: str, item_id: int, action: str, token: str
) -> None:
    """One answer for a title on the latest list: a mark, its undoing, or one of This week's own
    presses. A second press of the same button finds the first already done and passes."""
    try:
        if action in MARKS:
            mark(db, key, library, item_id, action, token)
        elif action == "unmark":
            unmark(db, key, library, item_id, token)
        else:
            buttons.week(db, client, key, library, item_id, action, token)
    except buttons.Refused as exc:
        tap = buttons.open_tap(db, library, item_id)
        wanted = buttons.TAG_FOR.get(action)
        # (a press still waiting on the service is not done, and says so)
        landed = bool(tap and tap["confirmed"] and tap["tag"] == wanted)
        repeat = (
            (tap is None and item_id not in allow.removals(db, library))
            if action == "undo"
            else landed
        )
        if exc.status != 409 or not repeat:
            raise


def pass_tone(section: str, goes: bool) -> str:
    """How a pass reads: bad news while the title still goes, good on the kept list."""
    return "bad" if goes else "ok" if section == "kept" else "plain"


def badge(stand: str, section: str, goes: bool) -> dict[str, str] | None:
    """The word a poster carries once a title has an answer, with its tone; None while it
    waits. Kept is good news, whatever still goes is bad, put off is still undecided."""
    found = {
        "keep": ("Kept", "ok"),
        "delete": ("Delete", "bad"),
        "pass": (PASS_DONE.get(section, ""), pass_tone(section, goes)),
        "later": ("Later", "warn"),
        "sent": ("Sent", "plain"),
    }.get(stand)
    return {"text": found[0], "tone": found[1]} if found else None


def said(action: str, section: str, goes: bool, note: str = "") -> dict[str, Any]:
    """What pressing a button is called once done, for the line that offers to undo it.
    `answers` is true for a press that answers the title, so a list being worked through moves
    on."""
    text = PASS_DONE.get(section, "") if action == "pass" else DONE.get(action, "")
    if action == "later":
        text += note
    tone = {"keep": "ok", "delete": "bad", "later": "warn", "pass": pass_tone(section, goes)}
    return {"answers": bool(text), "said": text, "said_tone": tone.get(action, "plain")}


def outlook(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    stand: str,
    section: str,
    goes: bool,
    rehearsal: bool,
    run_day: str,
    state: dict,
    *,
    tags_known: bool = True,
) -> dict[str, str] | None:
    """What happens to a title as things stand: the one line most likely to catch a person
    out. `state` is its card's note and tone."""
    if state.get("removing"):
        return {"text": state["note"], "tone": "warn"}
    if goes:
        if tags_known:
            verb = "would go" if rehearsal else "goes"
            delayed = f"still {verb}"
        else:
            scope = " in a live run" if rehearsal else ""
            verb, delayed = f"could go{scope}", f"could still go{scope}"
        lead = {
            "pass": f"{PASS_DONE.get(section, '')}: {verb}",
            "later": f"Put off: {delayed}",
            "sent": f"Sent, not shown yet: {delayed}",
        }.get(stand, verb.capitalize())
        return {"text": f"{lead} on {run_day}." if run_day else f"{lead}.", "tone": "bad"}
    if state.get("note"):
        tone = {"kept": "ok", "gone": "bad"}.get(state.get("tone", ""), "plain")
        return {"text": state["note"], "tone": tone}
    if section == "needs_you":
        return {"text": "Nothing happens to this until somebody decides.", "tone": "warn"}
    return None


def tally_text(counts: dict[str, int]) -> str:
    """A list's standing in one line, worded as the page's own tally is."""
    parts = [f"{counts['total'] - counts['answered']} of {counts['total']} to answer"]
    if counts["keep"]:
        parts.append(f"{counts['keep']} kept")
    if counts["pass"]:
        parts.append(f"{counts['pass']} left as listed")
    if counts["put_off"]:
        parts.append(f"{counts['put_off']} put off")
    if counts["delete"]:
        parts.append(f"{counts['delete']} marked for deletion")
    return " · ".join(parts)


def tally(entries: list[dict]) -> dict[str, int]:
    """How a list stands: its size, the answers by kind, and what is put off or sent."""
    out = {k: sum(e["stand"] == k for e in entries) for k in ("keep", "delete", "pass")}
    out.update(
        total=len(entries),
        put_off=sum(e["stand"] == "later" for e in entries),
        sent=sum(e["stand"] == "sent" for e in entries),
    )
    out["answered"] = out["keep"] + out["delete"] + out["pass"]
    return out


def unmark(db: DB, key: str, library: str, item_id: int, token: str) -> None:
    """Take a pass or a put-off back, so the title waits for an answer again."""
    with buttons.turn():
        buttons.listed(db, key, library, item_id, token)
        buttons.clear_mark(db, library, item_id)


def again(db: DB, scope: str) -> None:
    """Bring back every title put off in a list, to be asked once more."""
    for section in SCOPES[scope]:
        db.run("DELETE FROM reviews WHERE mark = 'later' AND section = ?", section)
