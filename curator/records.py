"""The phone's records: the allow list, the engines' runs and what has happened to one title.

Each answer is drawn from the view its page is drawn from (`views.py`). `tests/test_records.py`
holds every label here to one its page shows, so change the two together.
"""

from __future__ import annotations

from typing import Any, Callable
from urllib.parse import quote

from fastapi import FastAPI, Request
from fieldkit import api as fk
from pydantic import BaseModel, ConfigDict, ValidationError
from starlette.concurrency import run_in_threadpool

from . import allow, buttons
from .api import TOO_LARGE, small_body
from .arr import ArrError
from .document import LIBRARIES
from .text import BYLINE, NAMES, fact_list, gb, imdb_fact, imdb_link
from .views import SERVICE, Views

VERDICT_TONES = {"delete": "bad", "keep": "ok"}
PER_PAGE = 50
MAX_ID = 10**15


class Press(BaseModel):
    """One press on the allow list."""

    model_config = ConfigDict(extra="forbid", strict=True)
    library: str
    id: int
    action: str


def _said(text: str, tone: str = "plain") -> dict[str, str]:
    return {"text": text, "tone": tone}


def _fact(label: str, value: Any) -> dict[str, str]:
    return {"label": label, "value": str(value)}


def _section(title: str, facts: list, empty: str) -> dict[str, Any]:
    return {"title": title, "facts": facts, "empty": "" if facts else empty}


def _named(row: Any) -> str:
    return f"{row['title']} ({row['year']})" if row["year"] else row["title"]


def _known(library: str) -> str:
    if library not in LIBRARIES:
        raise fk.Problem(404, "This app has no such library.")
    return library


def _press_for(row: dict, adding: bool) -> dict[str, str] | None:
    """The one button a title has: remove wherever cleanup-keep is on it, add only in a search of
    the library and only where it would change something."""
    if row["removing"]:
        return None
    if row["mine"]:
        others = [w for w in row["why"] if w != "cleanup-keep"]
        return {
            "action": "remove",
            "label": "Remove cleanup-keep" if others else "Remove from allow list",
        }
    if adding and "keep" not in row["tags"]:
        return {"action": "add", "label": "Keep forever" if row["why"] else "Add to allow list"}
    return None


def _allowed(row: dict, adding: bool) -> dict[str, Any]:
    note = row["removal_warning"]
    if row["removing"]:
        note = f"Removal not confirmed. Check {row['removing']} in the service and reload."
    elif not row["why"] and adding:
        note = "Not on the allow list"
    return {
        "library": row["library"],
        "library_name": NAMES[row["library"]],
        "id": row["id"],
        "title": row["title"],
        "year": row["year"],
        "facts": [text for _, text in fact_list(row)],
        "imdb": imdb_fact(row),
        "imdb_url": imdb_link(row["imdb_id"], row["title"], row["year"]),
        "why": [allow.WHY[w] for w in row["why"]],
        "note": note,
        "by_hand": row["mine"],
        "button": _press_for(row, adding),
        "poster": f"/poster/{row['library']}/{row['id']}",
        "page": f"/title/{row['library']}/{row['id']}",
    }


def _nothing(found: dict) -> dict[str, str]:
    """What the list says when it holds no title."""
    q, lib = found["q"], found["library"]
    if not any(found["counts"].values()):
        return {
            "title": "The libraries have not been read yet.",
            "text": "Read them now from Status.",
        }
    if not found["adding"]:
        return {
            "title": "Nothing on the allow list matches" + (f" “{q}”" if q else ""),
            "text": "Clear the search and the filters, or look in Add a title.",
        }
    if not q:
        return {
            "title": "Search for a title, then add it.",
            "text": "An added title carries cleanup-keep, and no run deletes it.",
        }
    return {
        "title": f"Nothing in the library matches “{q}”",
        "text": f"This searches {NAMES[lib]} only." if lib else "Try less of the title.",
    }


def attach(  # pylint: disable=too-many-locals
    app: FastAPI, reads: Views, when: Callable[[Any], str], cost: Callable[[Any, Any], str]
) -> None:
    """Add the routes to the app that serves the pages."""
    db = reads.db

    def run_facts(row: Any) -> list[dict[str, str]]:
        gone = "Deleted" if row["mode"] == "act" else "Would have gone"
        return [
            _fact("Mode", "Act" if row["mode"] == "act" else "Dry run"),
            _fact("Received", when(row["received_at"])),
            *([_fact("Next run", when(row["next_run_at"]))] if row["next_run_at"] else []),
            _fact("Cap", f"{row['cap']} a run"),
            _fact("Going", f"{row['going_n']} · {gb(row['going_gb'])}"),
            _fact("Later", row["later_n"]),
            _fact("Kept for a year", row["kept_n"]),
            _fact("Needs you", row["needs_n"]),
            _fact(gone, f"{row['deleted_n']} · {gb(row['deleted_gb'])}"),
        ]

    def judge_facts(row: Any, extra: dict) -> list[dict[str, str]]:
        spent = cost(row["tokens_in"], row["tokens_out"])
        found = [
            ("Status", row["judge_status"] or None),
            ("Model", row["model"] or None),
            ("Batches", row["judge_batches"]),
            ("Failed batches", row["judge_failed"]),
            ("Tokens in", None if row["tokens_in"] is None else f"{row['tokens_in']:,}"),
            ("Tokens out", None if row["tokens_out"] is None else f"{row['tokens_out']:,}"),
            ("Estimated cost", spent or None),
        ]
        return [_fact(k, v) for k, v in found if v is not None] + plain(extra)

    def plain(group: dict) -> list[dict[str, str]]:
        return [_fact(k.replace("counts.", "").replace("_", " "), v) for k, v in group.items()]

    def run_name(row: Any) -> str:
        return f"{NAMES[row['library']]} · {when(row['generated_at'])}"

    @app.get("/api/v1/allow")
    def api_allow(request: Request, library: str = "", q: str = "", show: str = "") -> dict:
        """The allow list a page at a time; `show=all` searches the library for a title to add."""
        number = fk.page_number(request)
        # The tags are read from the services once per list, not again for each page or letter.
        found = reads.allow_rows(library, q, adding=show == "all", fresh=number == 1 and not q)
        rows, adding = found["rows"], found["adding"]
        shown = rows[(number - 1) * PER_PAGE : number * PER_PAGE]
        said = f"{len(rows):,} title{'' if len(rows) == 1 else 's'}"
        return {
            **fk.paged([_allowed(r, adding) for r in shown], number, len(rows), PER_PAGE),
            "title": "Allow list",
            "add_title": "Add a title",
            "lead": f"Every title the cleanup will not touch, as {SERVICE['film']} and"
            f" {SERVICE['tv']} hold it.",
            "summary": said if rows else "",
            "search_prompt": "Title or year",
            "groups": {
                "by_hand": {
                    "title": "Added by hand",
                    "text": "These carry cleanup-keep, set here, on This week, or in"
                    f" {SERVICE['film']} and {SERVICE['tv']}. Removing it hands the title back to"
                    " the cleanup, unless something else below still protects it.",
                },
                "rest": {
                    "title": "Kept by the keep tag or the rating bar",
                    "text": "Nothing to press here: the cleanup already leaves these alone.",
                },
            },
            "notices": [
                _said(
                    f"{SERVICE[lib]} could not be read just now. {NAMES[lib]} show their tags as of"
                    " the last full read, which may be out of date.",
                    "bad",
                )
                for lib in found["unread"]
            ],
            "empty": _nothing(found),
        }

    @app.post("/api/v1/allow")
    async def api_allow_act(request: Request) -> dict:
        """Add or remove cleanup-keep on one title. Answers with the title as it now stands."""
        raw = await small_body(request)
        if raw is None:
            raise fk.Problem(413, TOO_LARGE)
        try:
            press = Press.model_validate_json(raw)
        except ValidationError as exc:
            raise fk.Problem(400, "That request is not a press.") from exc
        return await run_in_threadpool(allow_act, press)

    def allow_act(press: Press) -> dict:
        if press.library not in LIBRARIES:
            raise fk.Problem(400, "That request names a library this app does not have.")
        if not 0 < press.id < MAX_ID:
            raise fk.Problem(400, "That request names no title.")
        try:
            done = buttons.allow_list(
                db, reads.clients[press.library], press.library, press.id, press.action
            )
        except buttons.Refused as exc:
            raise fk.Problem(exc.status, exc.message) from exc
        except ArrError as exc:
            raise fk.Problem(502, f"Not done: {exc}") from exc
        finally:
            reads.live_cache.pop(press.library, None)
        row = reads.allow_row(press.library, press.id)
        return {"ok": True, "said": done.message, "item": _allowed(row, True) if row else None}

    @app.get("/api/v1/engine-runs")
    def api_runs(request: Request, library: str = "") -> dict:
        """The engines' weekly runs, newest first."""
        number = fk.page_number(request)
        lib = library if library in LIBRARIES else ""
        count = reads.run_count(lib)
        rows = reads.runs(lib, (number - 1) * PER_PAGE, PER_PAGE)
        items = []
        for row in rows:
            badges = [_said("Act" if row["mode"] == "act" else "Dry run")]
            if row["blocks"] != "[]":
                badges.append(_said("Blocked", "bad"))
            gone = "deleted" if row["mode"] == "act" else "would have gone"
            items.append(
                {
                    "library": row["library"],
                    "key": row["run_key"],
                    "title": run_name(row),
                    "text": f"{row['going_n']} going · {row['later_n']} later ·"
                    f" {row['deleted_n']} {gone}",
                    "badges": badges,
                }
            )
        return {
            **fk.paged(items, number, count, PER_PAGE),
            "title": "Engine runs",
            "empty": {"title": "No run has published a document yet.", "text": ""},
        }

    @app.get("/api/v1/engine-runs/{library}/{run_key}")
    def api_run(library: str, run_key: str) -> dict:
        """One run: its counts, what planned and judged it, and what it took."""
        row = reads.run(_known(library), run_key)
        if not row:
            raise fk.Problem(404, "Run not found")
        parts = reads.run_parts(row)
        sections = [
            _section("Run", run_facts(row), ""),
            _section("Plan", plain(parts["funnel"]), "This document carries no plan counts."),
            _section(
                "Judge",
                judge_facts(row, parts["judge"]),
                "This document carries no judge figures.",
            ),
            _section(
                "Executor", plain(parts["executor"]), "This document carries no executor totals."
            ),
            *(
                _section(name.replace("_", " ").capitalize(), plain(group), "")
                for name, group in parts["groups"].items()
            ),
        ]
        if parts["singles"]:
            sections.append(_section("Other", plain(parts["singles"]), ""))
        return {
            "library": library,
            "key": row["run_key"],
            "title": f"{NAMES[library]} run, {when(row['generated_at'])}",
            "notices": (
                [_said("Blocked, so nothing was deleted.", "bad")] if parts["blocks"] else []
            )
            + [_said(block, "warn") for block in parts["blocks"]],
            "sections": sections,
            "deleted_title": "Deleted" if row["mode"] == "act" else "Would have gone",
            "deleted": [
                {
                    "library": library,
                    "id": a["item_id"],
                    "title": _named(a),
                    "size": gb(a["size_gb"]),
                    "poster": f"/poster/{library}/{a['item_id']}",
                }
                for a in parts["deleted"]
            ],
            "digest_title": "Digest",
            "digest": row["digest"] or "",
            "page": f"/run/{library}/{quote(row['run_key'], safe='')}",
        }

    def history(found: dict) -> list[dict[str, Any]]:
        """What was said of a title, done to it and pressed for it, each newest first."""
        verdicts = []
        for x in found["verdicts"]:
            said = f"Listed under {x['section'].replace('_', ' ')} from {when(x['first_seen'])}"
            if x["last_seen"] != x["first_seen"]:
                said += f" to {when(x['last_seen'])}"
            if x["proposed_at"]:
                said += f" · proposed {when(x['proposed_at'])}"
            if x["due_at"]:
                said += f" · due {when(x['due_at'])}"
            if x["simulated"]:
                said += " · dry run"
            verdicts.append(
                {
                    "title": x["verdict"].capitalize(),
                    "tone": VERDICT_TONES.get(x["verdict"], "plain"),
                    "by": BYLINE.get(x["by"], x["by"]),
                    "text": x["reason"] or "",
                    "note": said,
                }
            )
        actions = []
        for a in found["actions"]:
            done = "Deleted" if a["kind"] == "deleted" else "Would have been deleted"
            actions.append(_event(f"{done} {gb(a['size_gb'])}".strip(), when(a["at"])))
        taps = []
        for p in found["taps"]:
            place = "This week" if p["page"] == "week" else "Allow list"
            note = f"{place} · {when(p['at'])}"
            if p["undone_at"]:
                note += f" · {p['undo_note'] or 'undone'} {when(p['undone_at'])}"
            taps.append(_event(f"{'Added' if p['added'] else 'Removed'} {p['tag']}", note))
        return [
            {"title": name, "items": items, "empty": "" if items else empty}
            for name, items, empty in (
                ("Verdicts", verdicts, "No verdict on record for this title."),
                ("Done to it", actions, "Nothing has been done to it."),
                ("Taps", taps, "No button has been pressed for this title."),
            )
        ]

    @app.get("/api/v1/titles/{library}/{item_id}")
    def api_title(library: str, item_id: int) -> dict:
        """One title: how it stands, and all that was said of it, done to it and pressed."""
        found = reads.title(_known(library), item_id) if 0 < item_id < MAX_ID else None
        if not found:
            raise fk.Problem(404, "Title not found")
        t, cat = found["t"], found["cat"]
        facts = []
        if t:
            facts += [
                _fact("First listed", when(t["first_seen"])),
                _fact("Last listed", when(t["last_seen"])),
            ]
        if cat:
            why = ["rating bar" if w == "bar" else w for w in found["why"]]
            facts += [
                _fact(
                    "Tags now" if found["tags_live"] else "Tags as last read",
                    ", ".join(cat["tags"]) or "none",
                ),
                _fact("Allow list", ", ".join(why) or "not on it"),
            ]
            if cat["genres"]:
                facts.append(_fact("Genres", ", ".join(cat["genres"])))
        else:
            facts.append(_fact("Library", f"Not in {SERVICE[library]} as last read"))
        row = reads.allow_row(library, item_id)
        return {
            "library": library,
            "library_name": NAMES[library],
            "id": item_id,
            "title": found["heading"],
            "year": found["year"],
            "facts": [text for _, text in fact_list(t or cat)],
            "imdb": imdb_fact(t or cat),
            "imdb_url": found["out"],
            "overview": (t or {}).get("overview") or "",
            "standing": facts,
            "sections": history(found),
            "allow": _allowed(row, True) if row else None,
            "poster": f"/poster/{library}/{item_id}",
            "page": f"/title/{library}/{item_id}",
        }


def _event(title: str, note: str) -> dict[str, str]:
    return {"title": title, "tone": "plain", "by": "", "text": "", "note": note}
