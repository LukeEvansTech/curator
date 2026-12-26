"""The JSON API under `/api/v1`, for the phone app.

Each endpoint is drawn from the view its page is drawn from (`week_view`, `review.queue`,
`lists.deleted`) and worded by the pages' own formatters, handed in as `shown`, so the two cannot
disagree. A press goes through `review.press`, the same call the one-at-a-time page makes. No
script runs on the pages, so nothing on the site reads this API.
"""

from __future__ import annotations

import json
from typing import Any, Callable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fieldkit import api as fk
from starlette.concurrency import run_in_threadpool

from . import buttons, doubt, lists, review
from .arr import ArrError, TagClient
from .config import Settings
from .db import DB
from .document import LIBRARIES

DELETED_PAGE = 100  # rows a page of the deleted list holds
ACTIONS = ("keep", "delete", "undo", "unmark", *review.MARKS)
MAX_PRESS_BYTES = 4096  # a press is four short fields
TOO_LARGE = "That request is too large to be a press."
SECTIONS = ("going", "needs_you", "later")  # the lists This week shows on a phone


async def small_body(request: Request) -> bytes | None:
    """A press's body, or None as soon as it is more than any press could be."""
    raw = b""
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > MAX_PRESS_BYTES:
            return None
    return raw


def attach(  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals,too-many-statements
    app: FastAPI,
    s: Settings,
    db: DB,
    clients: dict[str, TagClient],
    week_view: Callable[..., dict],
    shown: dict[str, Any],
    live_cache: dict,
) -> None:
    """Add the API's routes to the app that serves the pages."""
    gb, when, day = shown["gb"], shown["when"], shown["day"]
    names, service, card_state = shown["names"], shown["service"], shown["card_state"]

    def offers(view: dict, entry: dict, section: str, stand: str) -> list[dict[str, str]]:
        """The buttons for one title: This week's own, with the two marks while it waits."""
        base = card_state(view, entry, section)["buttons"]
        note = review.later_note(view, entry, section, stand)
        if any(action == "undo" for action, _ in base):
            out = [(action, label, "quiet") for action, label in base]
        elif stand in ("wait", *review.MARKS):
            main, second = review.choices(section, base, note)
            out = [b for b in main + second if b[0] != stand]
            if stand in review.MARKS:
                out.append(("unmark", "Undo", "quiet"))
        else:
            out = [(action, label, action) for action, label in base]
        goes = review.goes_now(view, entry, section, stand)
        return [
            {"action": a, "label": label, "look": look, **review.said(a, section, goes, note)}
            for a, label, look in out
        ]

    def item(view: dict, entry: dict, section: str) -> dict[str, Any]:
        library, item_id = view["library"], entry["id"]
        stand = review.standing(view, entry, section)
        state = card_state(view, entry, section)
        due = entry.get("due_at") or ""
        doc = view["doc"]
        # Only a Keep holds a title back: a pass or a put-off leaves it to the run.
        goes = review.goes_now(view, entry, section, stand)
        deletes = review.VERDICT[section] == "delete"
        alike = (view.get("likely") or {}).get(item_id, {}).get("alike") if deletes else None
        return {
            "library": library,
            "id": item_id,
            "section": section,
            "title": entry["title"],
            "year": int(entry["year"]) if entry.get("year") else None,
            "size_gb": entry.get("size_gb"),
            "size": gb(entry.get("size_gb")),
            "facts": [text for _, text in shown["fact_list"](entry)]
            + ([doubt.said(alike)] if alike else []),
            # Of the answered titles most like this one: how many were kept, of how many.
            "kept_alike": list(alike) if alike else None,
            "imdb": shown["imdb_fact"](entry),
            "imdb_url": shown["imdb_link"](
                view["imdb"].get(item_id, ""), entry["title"], entry.get("year")
            ),
            "by": shown["byline"].get(entry.get("by") or "", ""),
            "reason": entry.get("reason") or "",
            "overview": entry.get("overview") or "",
            "due_at": due,
            "due_day": day(due) if due else "",
            "stand": stand,
            "answered": stand in review.ANSWERED,
            "badge": review.badge(stand, section, goes),
            "standing": review.outlook(
                stand,
                section,
                goes,
                doc["mode"] != "act",
                day(doc.get("next_run_at")),
                state,
                tags_known=view.get("live") is not None,
            ),
            "note": state.get("note", ""),
            "tone": state.get("tone", ""),
            "goes": goes,
            "buttons": offers(view, entry, section, stand),
            "poster": f"/poster/{library}/{item_id}",
            "page": f"/title/{library}/{item_id}",
        }

    def library_of(view: dict) -> dict[str, Any]:
        library, doc = view["library"], view["doc"]
        out: dict[str, Any] = {
            "library": library,
            "name": names[library],
            "service": service[library],
            "published": bool(doc),
            "generated_at": "",
            "generated": "",
            "rehearsal": False,
            "next_run_at": "",
            "next_run_day": "",
            "cap": 0,
            "cap_text": "",
            # The words This week shows: the heading over what goes, the day under its count,
            # when the list was published, and the line under each list's heading.
            "going_name": "Going",
            "run_note": "",
            "published_note": "",
            "notes": {},
            "empty": {
                "title": "No list yet",
                "text": f"The next weekly run publishes one for {names[library]}.",
            },
            "going_count": 0,
            "going_size": gb(0),
            "kept_by_you": 0,
            "counts": {"later": 0, "kept": 0, "needs_you": 0, "deleted": 0},
            "notices": lists.notices(view, when),
            "token": view.get("token", ""),
            **{section: [] for section in SECTIONS},
        }
        if not doc:
            return out
        out.update(
            generated_at=doc["generated_at"],
            generated=when(doc["generated_at"]),
            rehearsal=doc["mode"] != "act",
            next_run_at=doc.get("next_run_at") or "",
            next_run_day=day(doc.get("next_run_at")),
            cap=doc.get("cap") or 0,
            cap_text=shown["cap_text"](doc.get("cap") or 0),
            going_name="Going" if doc["mode"] == "act" else "Would go",
            run_note=f"on {day(doc.get('next_run_at'))}" if doc.get("next_run_at") else "",
            published_note=f"Published {when(doc['generated_at'])}.",
            notes={
                "going": review.NOTES["going" if view["going"] else "going_empty"],
                "needs_you": review.NOTES["needs_you"],
                "later": review.NOTES["later"],
            },
            going_count=len(view["going"]),
            going_size=shown["total_gb"](view["going"]),
            kept_by_you=len(doc["going"]) - len(view["going"]),
            counts={k: len(doc[k]) for k in ("later", "kept", "needs_you", "deleted")},
        )
        for section in SECTIONS:
            out[section] = [item(view, entry, section) for entry in doc[section]]
        return out

    def views() -> dict[str, dict]:
        return {library: week_view(library) for library in LIBRARIES}

    def refused(status: int, message: str) -> JSONResponse:
        return fk.problem(status, message)

    @app.get("/api/v1/week")
    def api_week() -> dict:
        """This week, per library: the headline, the notices and the lists."""
        seen = views()
        return {
            "version": s.version,
            "review_left": review.left(seen, "due"),
            "libraries": [library_of(view) for view in seen.values()],
        }

    @app.get("/api/v1/review")
    def api_review(scope: str = "") -> dict:
        """One list to go through a title at a time, in the order the page asks."""
        scope = scope if scope in review.SCOPES else "due"
        seen = views()
        entries = review.queue(seen, scope)
        counts = review.tally(entries)
        listed = {e["library"] for e in entries}
        scopes = []
        for name in review.SCOPES:
            said, left = review.SCOPE_NAMES[name], review.left(seen, name)
            label = f"{said}, {left} left" if left else said
            scopes.append({"scope": name, "name": said, "left": left, "label": label})
        return {
            "scope": scope,
            "name": review.SCOPE_NAMES[scope],
            "scopes": scopes,
            **counts,
            "tally_text": review.tally_text(counts),
            # Said in place of the titles still to answer, once there are none.
            "done": (
                "Every title on this list has an answer."
                if entries and counts["answered"] == counts["total"]
                else ""
            ),
            "empty": {
                "title": "Nothing on this list",
                "text": f"{review.SCOPE_NAMES[scope]} holds no titles this week.",
            },
            # The notices of each library the list holds titles of, in one list, naming it.
            "list_notices": [
                {**notice, "lead": f"{names[lib]}: {notice['lead']}"}
                for lib, view in seen.items()
                if lib in listed
                for notice in lists.notices(view, when)
            ],
            "tokens": {library: view.get("token", "") for library, view in seen.items()},
            "unread": [lib for lib, view in seen.items() if view["doc"] and view["live"] is None],
            # A dry run deletes nothing, and a list may be old or unread: said here as on the page.
            "rehearsal": [lib for lib, v in seen.items() if v["doc"] and v["doc"]["mode"] != "act"],
            "notices": {lib: lists.notices(view, when) for lib, view in seen.items()},
            "entries": [item(seen[e["library"]], e["item"], e["section"]) for e in entries],
        }

    @app.post("/api/v1/act")
    async def api_act(request: Request) -> Any:
        """One press on a title of the latest list. Answers with its library as it now stands."""
        # Read by hand: a body that is too large or is not a press is refused in the API's own
        # words, and nothing is parsed before its size is known.
        raw = await small_body(request)
        if raw is None:
            return refused(413, TOO_LARGE)
        try:
            press = json.loads(raw)
        except ValueError:
            press = None
        if not isinstance(press, dict):
            return refused(400, "That request is not a press.")
        return await run_in_threadpool(act, press)

    def act(press: dict) -> Any:
        library, item_id = press.get("library"), press.get("id")
        action, token = press.get("action"), press.get("token")
        if library not in LIBRARIES:
            return refused(400, "That request names a library this app does not have.")
        if isinstance(item_id, bool) or not isinstance(item_id, int) or not 0 < item_id < 10**15:
            return refused(400, "That request names no title.")
        if action not in ACTIONS or not isinstance(token, str) or not token.isascii():
            return refused(400, "That button does not exist.")
        try:
            review.press(
                db, clients[library], s.key(library), library, item_id, action, token[:200]
            )
        except buttons.Refused as exc:
            return refused(exc.status, exc.message)
        except ArrError as exc:
            return refused(502, f"Not done: {exc}")
        finally:
            live_cache.pop(library, None)
        seen = views()
        return {
            "ok": True,
            "review_left": review.left(seen, "due"),
            "library": library_of(seen[library]),
        }

    @app.get("/api/v1/answers/{library}")
    def api_answers(library: str) -> Any:
        """A library's answered deletion proposals, for the judge to learn from at its next run."""
        if library not in LIBRARIES:
            return refused(400, "That request names a library this app does not have.")
        return {"library": library, **lists.answers(db, library)}

    @app.get("/api/v1/deleted")
    def api_deleted(request: Request, library: str = "", q: str = "") -> dict:
        """What the runs took, largest first, a page at a time."""
        lib = library if library in LIBRARIES else ""
        found = lists.deleted(db, lib, fk.page_number(request), DELETED_PAGE, s.recycle_days, q)
        q = found["q"]
        links = {name: shown["imdb_ids"](name) for name in LIBRARIES}
        rows = []
        for row in found["rows"]:
            name, item_id = row["library"], row["item_id"]
            until = day(row["bin_until"]) if row["bin_until"] else ""
            rows.append(
                {
                    "library": name,
                    "library_name": names[name],
                    "badge": row["badge"],
                    "status": lists.deleted_status(row, until),
                    "id": item_id,
                    "title": row["title"],
                    "year": row["year"],
                    "size_gb": row["size_gb"],
                    "size": gb(row["size_gb"]),
                    "at": row["at"],
                    "when": when(row["at"]),
                    "reason": row["reason"],
                    "dry_run": row["kind"] != "deleted",
                    "in_bin": row["in_bin"],
                    "bin_until_day": until,
                    "imdb_url": shown["imdb_link"](
                        links[name].get(item_id, ""), row["title"], row["year"]
                    ),
                    "poster": f"/poster/{name}/{item_id}",
                    "page": f"/title/{name}/{item_id}",
                }
            )
        return {
            # The shape every list has: items, page, pages, per_page, total.
            **fk.paged(rows, found["page_no"], found["count"], DELETED_PAGE),
            "library": lib,
            "deleted_count": found["deleted_n"],
            "total_size": gb(found["total"]),
            "recycle_days": found["recycle_days"],
            "summary": (
                f"{found['count']} matching “{q}”"
                if q
                else f"{found['deleted_n']} deleted in all, {gb(found['total'])}. A deleted file"
                f" stays in the recycle bin for {found['recycle_days']} days."
            ),
            "empty": {
                "title": f"Nothing deleted matches “{q}”" if q else "Nothing deleted",
                "text": (
                    (f"This searches {names[lib]} only." if lib else "Try less of the title.")
                    if q
                    else (
                        f"No run has reported a deletion for {names[lib]} yet."
                        if lib
                        else "No run has reported a deletion yet."
                    )
                ),
            },
            # The same list under the names the first phone app reads. Remove them once no
            # installed app decodes them.
            "pages": found["pages"],
            "count": found["count"],
            "truncated": found["page_no"] < found["pages"],
            "rows": rows,
        }
