"""Pages and the publish endpoint. The engines' push notification opens `/`."""

from __future__ import annotations

import hmac
import json
import logging
import threading
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, Form, Query, Request
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
)
from fastapi.templating import Jinja2Templates
from fieldkit import api as fk_api
from fieldkit import design, guard, metrics, net, pages
from fieldkit import runs as fk_runs
from fieldkit import scheduler
from fieldkit.metrics import Family
from starlette.concurrency import run_in_threadpool

from . import allow, api, buttons, doubt, ingest, lists, posters, records, reports, review
from .arr import (
    TAG_DELETE,
    TAG_KEEP,
    ArrError,
    TagClient,
    radarr,
    sonarr,
)
from .config import Settings
from .db import DB, count_rows, ledger
from .document import LIBRARIES, Invalid, moment, normalise, sign
from .migrate import open_db
from .text import BYLINE, NAMES, cap_text, fact_list, gb, imdb_fact, imdb_link
from .views import SERVICE, Views, card_state

log = logging.getLogger(__name__)
HERE = Path(__file__).resolve().parent
SIGNATURE_HEADER = "x-curator-signature"
ALLOW_PAGE = 300  # rows the allow list shows at once
DELETED_PAGE = 100  # rows a page of /deleted shows
RUNS_PAGE = 50  # runs a page of /runs shows
TABS = [
    ("week", "This week", "/"),
    ("allow", "Allow list", "/allow"),
    ("deleted", "Deleted", "/deleted"),
    ("ops", "Ops", "/ops"),
    ("reports", "Reports", "/reports"),
    ("runs", "Runs", "/runs"),  # last, as in every app
]
POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; "
    "img-src 'self'; manifest-src 'self'; form-action 'self'; base-uri 'none'; "
    "connect-src 'self'; frame-ancestors 'none'"
)
# The shared Reports page sets a bar's length and a chart's marks in style attributes. Only that
# page may, and only attributes: a style sheet still has to be this site's own.
REPORTS_POLICY = POLICY + "; style-src-attr 'unsafe-inline'"


def default_clients(s: Settings) -> dict[str, TagClient]:
    return {
        "film": TagClient(radarr(s.radarr_url, s.radarr_key)),
        "tv": TagClient(sonarr(s.sonarr_url, s.sonarr_key)),
    }


def create_app(
    s: Settings,
    db: DB | None = None,
    clients: dict[str, TagClient] | None = None,
    start_scheduler: bool = False,
) -> FastAPI:
    db = db or open_db(s.db_path)
    clients = clients or default_clients(s)
    net.set_agent(f"curator/{s.version} (+https://github.com/LukeEvansTech/curator)")
    app = FastAPI(
        title="curator",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        # No login here, so no CSRF cookie: a write another site made the browser send is refused.
        dependencies=[Depends(guard.same_origin)],
    )
    hosts = guard.allowed_hosts(s.allowed_hosts, s.public_url)
    if hosts is None:
        log.warning(
            "Neither CURATOR_PUBLIC_URL nor CURATOR_ALLOWED_HOSTS is set: "
            "only localhost names are answered"
        )
    # An empty set, not None: the guard adds the localhost names itself.
    app.add_middleware(guard.HostGuard, hosts=hosts or frozenset())
    design.static(app, HERE / "static")
    design.mount(app)
    tz = ZoneInfo(s.timezone)
    reads = Views(s, db, clients)

    @app.middleware("http")
    async def headers(request: Request, call_next):
        """Send a policy that loads nothing from elsewhere and runs only this site's own scripts."""
        response = await call_next(request)
        reports_page = request.url.path == "/reports"
        response.headers["Content-Security-Policy"] = REPORTS_POLICY if reports_page else POLICY
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        # This site's own address goes to this site and to nobody else. `no-referrer` would
        # also blank the Origin of this site's own presses, which the cross-site check reads.
        response.headers["Referrer-Policy"] = "same-origin"
        if response.headers.get("content-type", "").startswith("text/html"):
            response.headers["Cache-Control"] = "no-store"
        return response

    tpl = Jinja2Templates(directory=HERE / "templates")  # autoescape on for .html
    assert tpl.env.autoescape  # nosec B101: every page relies on it

    def day(stamp: Any) -> str:
        """The run's day for the phone, worded as the pages' shared `day` macro words it."""
        at = moment(stamp)
        return pages.day(at, tz) if at else "the next run"

    def cost(tokens_in: Any, tokens_out: Any) -> str:
        if tokens_in is None and tokens_out is None:
            return ""
        usd = (tokens_in or 0) / 1e6 * s.price_in + (tokens_out or 0) / 1e6 * s.price_out
        return f"${usd:,.2f}"

    def total_gb(items: list[dict]) -> str:
        return gb(sum(float(i.get("size_gb") or 0) for i in items))

    tpl.env.filters.update(
        gb=gb,
        cap_text=cap_text,
        fact_list=fact_list,
        imdb_fact=imdb_fact,
        total_gb=total_gb,
    )
    pages.register(tpl.env, "curator", TABS, tz=s.timezone)
    when = tpl.env.filters["local"]
    tpl.env.globals.update(
        version=s.version,
        names=NAMES,
        service=SERVICE,
        byline=BYLINE,
        list_notes=review.NOTES,
        cost=cost,
        imdb_link=imdb_link,
        library_notices=lambda view: lists.notices(view, when),
    )

    def page(request: Request, name: str, status: int = 200, **ctx) -> HTMLResponse:
        return tpl.TemplateResponse(request, name, ctx, status_code=status)

    def problem(request: Request, status: int, message: str, back: str = "") -> HTMLResponse:
        return page(
            request, "problem.html", status=status, status_code=status, message=message, back=back
        )

    def refresh_all(trigger: str = "schedule") -> dict[str, str] | Literal[False]:
        return allow.refresh_all(db, {lib: clients[lib] for lib in LIBRARIES}, trigger, s.common)

    def read_libraries(trigger: str) -> bool:
        return refresh_all(trigger) is not False

    if start_scheduler:
        # Waits for a read someone started by hand, instead of losing the scheduled one.
        scheduler.start(
            s.allow_schedule,
            s.timezone,
            lambda: fk_runs.scheduled(db, s.common, s.allow_schedule, read_libraries, "read"),
            name="allow list refresh",
        )
        # A restart that cost a scheduled read does it now; no history reads once, as before.
        if scheduler.missed(s.allow_schedule, s.timezone, ledger.last_started(db)):
            threading.Thread(target=refresh_all, name="allow-first-read", daemon=True).start()

    def reject(library: str, status: int, reason: str, size: int) -> JSONResponse:
        name = library if library in LIBRARIES else "unknown"
        db.run(
            "INSERT INTO rejects (library, status, reason, size) VALUES (?, ?, ?, ?)",
            name,
            status,
            reason[:300],
            size,
        )
        db.run("DELETE FROM rejects WHERE id <= (SELECT max(id) - 1000 FROM rejects)")
        log.warning("publish for %s refused (%s): %s", name, status, reason)
        return JSONResponse({"ok": False, "error": reason}, status_code=status)

    # --- the engines' side ---
    @app.post("/publish/{library}")
    async def publish(library: str, request: Request):
        """Accept one library's review document, if that library's engine signed it."""
        if library not in LIBRARIES:
            return reject(library, 404, "unknown library", 0)
        key = s.key(library)
        if not key:
            # With no key every signature would be computable by anyone; refuse rather than accept.
            return reject(library, 503, "this library has no key configured", 0)
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > s.max_publish_bytes:
            return reject(library, 413, "document too large", int(declared))
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > s.max_publish_bytes:
                return reject(library, 413, "document too large", len(body))
        raw = bytes(body)
        given = request.headers.get(SIGNATURE_HEADER, "")
        # Checked before the body is parsed, and in constant time.
        if not hmac.compare_digest(sign(key, library, raw).encode(), given.encode()):
            return reject(library, 401, "signature missing or wrong", len(raw))
        try:
            doc = normalise(library, json.loads(raw))
            # in a worker thread: the shared lock can be held across a service call by a press
            doc_id, new = await run_in_threadpool(ingest.accept, db, library, raw, doc)
        except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
            return reject(library, 400, "the document is not JSON", len(raw))
        except Invalid as exc:
            return reject(library, 400, str(exc), len(raw))
        except ingest.Stale as exc:
            return reject(library, 409, str(exc), len(raw))
        listed = sum(len(doc[k]) for k in ("going", "later", "kept", "needs_you"))
        return {"ok": True, "library": library, "document": doc_id, "new": new, "titles": listed}

    # --- health and metrics ---
    def last_document() -> Family:
        """When each library's newest document arrived, as an integer second."""
        rows = [
            db.one(
                "SELECT CAST(strftime('%s', received_at) AS INTEGER) AS t FROM documents "
                "WHERE library = ? ORDER BY id DESC LIMIT 1",
                lib,
            )
            for lib in LIBRARIES
        ]
        return Family(
            [({"library": lib}, r["t"] if r else 0) for lib, r in zip(LIBRARIES, rows)],
            help="When the newest accepted review document for a library arrived.",
        )

    def gauges() -> dict[str, float | Family]:
        per: dict[str, list[tuple[dict[str, str], float]]] = {
            k: [] for k in ("documents", "titles", "gb", "ok", "catalogue")
        }
        for lib in LIBRARIES:
            n = db.one("SELECT count(*) AS n FROM documents WHERE library = ?", lib)
            run = db.one(
                "SELECT going_n, going_gb FROM runs WHERE library = ? "
                "ORDER BY generated_at DESC LIMIT 1",
                lib,
            )
            cat = db.one("SELECT count(*) AS n FROM catalogue WHERE library = ?", lib)
            ok = db.get(f"allow_refresh:{lib}", {}).get("ok")
            label = {"library": lib}
            per["documents"].append((label, n["n"] if n else 0))
            per["titles"].append((label, run["going_n"] if run else 0))
            per["gb"].append((label, run["going_gb"] if run else 0))
            per["ok"].append((label, int(bool(ok))))
            per["catalogue"].append((label, cat["n"] if cat else 0))
        rejected = db.one("SELECT count(*) AS n FROM rejects")
        return {
            "documents_total": Family(per["documents"], kind="counter"),
            "going_titles": Family(per["titles"]),
            "going_gigabytes": Family(per["gb"]),
            "allow_refresh_ok": Family(per["ok"]),
            "catalogue_titles": Family(per["catalogue"]),
            "publish_rejected": rejected["n"] if rejected else 0,
        }

    metrics.mount(
        app,
        "curator",
        s.version,
        last_document,
        gauges,
        last_success_name="last_document_timestamp_seconds",
        # No schedule: the last success here is a weekly document, not the read this app schedules.
        db=db,
        ledger=ledger,
    )

    # --- This week ---
    tpl.env.globals["card_state"] = card_state
    shown = {
        **tpl.env.filters,
        **tpl.env.globals,
        "imdb_ids": reads.imdb_ids,
        "when": when,
        "day": day,
    }
    api.attach(app, s, db, clients, reads.week_view, shown, reads.forget)
    records.attach(app, reads, when, cost)
    posters.attach(app, s, clients)
    # The two routes every app's phone screen reads, over the allow-list refresh ledger.
    fk_api.mount(
        app,
        name="curator",
        version=s.version,
        db=db,
        ledger=ledger,
        next_run=lambda: scheduler.next_time(s.allow_schedule, s.timezone),
        items=("title", "titles"),  # as the Runs page words them
        noun="read",
        doing="Reading",
        common=s.common,
    )
    # A browser asking for a missing page gets the shared not-found page, still a 404.
    pages.errors(app, tpl, version=s.version)

    # --- one at a time ---
    @app.get("/review", response_class=HTMLResponse)
    def review_page(request: Request, scope: str = "", last: str = ""):
        scope = scope if scope in review.SCOPES else "due"
        views = {lib: reads.week_view(lib, links=False) for lib in LIBRARIES}
        entries = review.queue(views, scope)
        waiting = [e for e in entries if e["stand"] == "wait"]
        tally = review.tally(entries)
        now = waiting[0] if waiting else None
        if now:
            view = views[now["library"]]
            known = db.one(
                "SELECT imdb_id FROM links WHERE library = ? AND id = ?",
                now["library"],
                now["item"]["id"],
            )
            main, second = review.choices(
                now["section"],
                card_state(view, now["item"], now["section"])["buttons"],
                review.later_note(view, now["item"], now["section"], now["stand"]),
            )
            deletes = review.VERDICT[now["section"]] == "delete"
            guess = (view.get("likely") or {}).get(now["item"]["id"], {}) if deletes else {}
            now = {
                **now,
                "view": view,
                "guess": doubt.said(guess.get("alike")),
                "main": main,
                "second": second,
                "out": imdb_link(
                    known["imdb_id"] if known else "", now["item"]["title"], now["item"]["year"]
                ),
            }
        return page(
            request,
            "review.html",
            nav="week",
            scope=scope,
            scope_name=review.SCOPE_NAMES[scope],
            any_doc=any(v["doc"] for v in views.values()),
            total=tally["total"],
            answered=tally["answered"],
            put_off=tally["put_off"],
            sent=tally["sent"],
            tally=tally,
            now=now,
            ahead=waiting[1] if len(waiting) > 1 else None,
            last=review.last_answer(
                views,
                entries,
                last[:40],
                # Only a tag this app added can be taken off again; one set elsewhere stays.
                lambda e: ("undo", "Undo")
                in card_state(views[e["library"]], e["item"], e["section"])["buttons"],
            ),
            others=[
                (name, review.SCOPE_NAMES[name], review.left(views, name))
                for name in review.SCOPES
                if name != scope
            ],
            unread=[lib for lib, v in views.items() if v["doc"] and v["live"] is None],
        )

    @app.post("/review/act")
    def review_act(
        request: Request,
        library: str = Form(""),
        id: str = Form(""),
        action: str = Form(""),
        token: str = Form(""),
        scope: str = Form(""),
    ):
        scope = scope if scope in review.SCOPES else "due"
        back = "/review" if scope == "due" else f"/review?scope={scope}"
        if library not in LIBRARIES:
            return problem(request, 400, "That request names a library this app does not have.")
        if not (id.isascii() and id.isdigit() and len(id) <= 15):
            return problem(request, 400, "That request names no title.")
        item_id, key = int(id), s.key(library)
        try:
            review.press(db, clients[library], key, library, item_id, action, token[:200])
        except buttons.Refused as exc:
            return problem(request, exc.status, exc.message, back=back)
        except ArrError as exc:
            return problem(request, 502, f"Not done: {exc}", back=back)
        finally:
            reads.forget(library)
        if action not in ("undo", "unmark"):
            back += f"{'&' if '?' in back else '?'}last={library}-{item_id}"
        return RedirectResponse(back, status_code=303)

    @app.post("/review/again")
    def review_again(scope: str = Form("")):
        scope = scope if scope in review.SCOPES else "due"
        review.again(db, scope)
        return RedirectResponse(
            "/review" if scope == "due" else f"/review?scope={scope}", status_code=303
        )

    @app.get("/", response_class=HTMLResponse)
    def week(request: Request):
        views = {lib: reads.week_view(lib) for lib in LIBRARIES}
        return page(
            request,
            "week.html",
            nav="week",
            views=list(views.values()),
            left=review.left(views, "due"),
        )

    @app.post("/act")
    def act(
        request: Request,
        library: str = Form(""),
        id: str = Form(""),
        action: str = Form(""),
        token: str = Form(""),
    ):
        if library not in LIBRARIES:
            return problem(request, 400, "That request names a library this app does not have.")
        if not (id.isascii() and id.isdigit() and len(id) <= 15):
            return problem(request, 400, "That request names no title.")
        try:
            buttons.week(
                db, clients[library], s.key(library), library, int(id), action, token[:200]
            )
        except buttons.Refused as exc:
            return problem(request, exc.status, exc.message)
        except ArrError as exc:
            return problem(request, 502, f"Not done: {exc}")
        finally:
            reads.forget(library)
        q = lists.searched(request.headers.get("referer", ""))
        return RedirectResponse(f"/{q}#{library}-{int(id)}", status_code=303)

    # --- runs ---
    # The shared page reads the allow-list refresh ledger; the engines' runs keep their own page.
    pages.runs_page(
        app,
        tpl,
        db=db,
        ledger=ledger,
        items=("title", "titles"),
        schedule=s.allow_schedule,
        tz=s.timezone,
        template="runs.html",
        noun="read",
        doing="Reading",
        note="Each read takes the allow list from Radarr and Sonarr.",
        context=lambda _request: {"nav": "runs"},
    )

    reports.mount(app, tpl, db, s.timezone, context=lambda _request: {"nav": "reports"})

    def start(trigger: str) -> bool | str:
        return fk_runs.begin(db, read_libraries, trigger)

    pages.run_now(app, start=start)

    @app.get("/runs/engines", response_class=HTMLResponse)
    def engine_runs(request: Request, library: str = "", page_no: int = Query(1, alias="page")):
        lib = library if library in LIBRARIES else ""
        pg = pages.pager(page_no, RUNS_PAGE, total=reads.run_count(lib))
        return page(
            request,
            "engines.html",
            nav="runs",
            runs=reads.runs(lib, pg.offset, RUNS_PAGE),
            library=lib,
            pg=pg,
        )

    def run_row(library: str, run_key: str):
        if library not in LIBRARIES:
            raise pages.not_found("Run not found", "Open Engine runs", "/runs/engines")
        row = reads.run(library, run_key)
        if not row:
            raise pages.not_found("Run not found", "Open Engine runs", "/runs/engines")
        return row

    @app.get("/run/{library}/{run_key}", response_class=HTMLResponse)
    def run_page(request: Request, library: str, run_key: str):
        row = run_row(library, run_key)
        return page(request, "run.html", nav="runs", **reads.run_parts(row))

    @app.get("/run/{library}/{run_key}/document")
    def run_document(library: str, run_key: str):
        """The document exactly as the engine sent it."""
        row = run_row(library, run_key)
        doc = db.one("SELECT body FROM documents WHERE id = ?", row["document_id"])
        return Response(
            doc["body"] if doc else "{}",
            media_type="application/json",
            headers={"Content-Disposition": "inline"},
        )

    # --- one title ---
    @app.get("/title/{library}/{item_id}", response_class=HTMLResponse)
    def title_page(request: Request, library: str, item_id: int):
        if library not in LIBRARIES:
            raise pages.not_found("Title not found", "Open This week", "/")
        found = reads.title(library, item_id)
        if not found:
            raise pages.not_found("Title not found", "Open This week", "/")
        return page(request, "title.html", nav="", **found)

    # --- allow list ---
    @app.get("/allow", response_class=HTMLResponse)
    def allow_page(request: Request, library: str = "", q: str = "", why: str = "", show: str = ""):
        typed = request.headers.get("sec-fetch-dest") == "empty"  # so the last tags will do
        found = reads.allow_rows(library, q, why, show == "all", fresh=not typed)
        rows = found["rows"]
        return page(
            request,
            "allow.html",
            nav="allow",
            total=len(rows),
            cap=ALLOW_PAGE,
            whys=allow.WHY,
            **{**found, "rows": rows[:ALLOW_PAGE]},
        )

    @app.post("/allow/act")
    def allow_act(
        request: Request,
        library: str = Form(""),
        id: str = Form(""),
        action: str = Form(""),
        back: str = Form("/allow"),
    ):
        if library not in LIBRARIES:
            return problem(request, 400, "That request names a library this app does not have.")
        if not (id.isascii() and id.isdigit() and len(id) <= 15):
            return problem(request, 400, "That request names no title.")
        try:
            buttons.allow_list(db, clients[library], library, int(id), action)
        except buttons.Refused as exc:
            return problem(request, exc.status, exc.message)
        except ArrError as exc:
            return problem(request, 502, f"Not done: {exc}")
        finally:
            reads.forget(library)
        # Back to the same filtered view; only a path on this site, never another host.
        target = (
            back
            if back.startswith("/allow") and "//" not in back and "\\" not in back
            else "/allow"
        )
        return RedirectResponse(target, status_code=303)

    # --- deleted ---
    @app.get("/deleted", response_class=HTMLResponse)
    def deleted(
        request: Request, library: str = "", q: str = "", page_no: int = Query(1, alias="page")
    ):
        lib = library if library in LIBRARIES else ""
        found = lists.deleted(db, lib, page_no, DELETED_PAGE, s.recycle_days, q)
        return page(
            request,
            "deleted.html",
            nav="deleted",
            **found,
            pg=pages.pager(found["page_no"], DELETED_PAGE, total=found["count"]),
            links={lib_: reads.imdb_ids(lib_) for lib_ in LIBRARIES},
        )

    # --- ops ---
    @app.get("/ops", response_class=HTMLResponse)
    def ops(request: Request):
        libs = []
        for lib in LIBRARIES:
            last = db.one(
                "SELECT d.id, d.version, d.received_at, d.generated_at, d.size, r.run_key"
                " FROM documents d LEFT JOIN runs r ON r.document_id = d.id"
                " WHERE d.library = ? ORDER BY d.id DESC LIMIT 1",
                lib,
            )
            count = count_rows(db, "SELECT count(*) FROM documents WHERE library = ?", lib)
            held: dict[str, int] = {}
            for r in db.all("SELECT tags FROM catalogue WHERE library = ?", lib):
                for t in json.loads(r["tags"]):
                    if t in ("keep", "keep-review", TAG_KEEP, TAG_DELETE):
                        held[t] = held.get(t, 0) + 1
            now_tags = reads.live_or_none(lib)  # fresh, and reconciles taps under the lock
            tags_live = {k: len(v) for k, v in now_tags.items()} if now_tags is not None else None
            if not clients[lib].configured:
                error = f"{SERVICE[lib]} is not configured"
            else:
                error = "" if now_tags is not None else f"{SERVICE[lib]} could not be read"
            libs.append(
                {
                    "library": lib,
                    "last": last,
                    "count": count,
                    "held": held,
                    "live": tags_live,
                    "error": error,
                    "key": bool(s.key(lib)),
                    "refresh": db.get(f"allow_refresh:{lib}", {}),
                }
            )
        rejects = db.all("SELECT * FROM rejects ORDER BY id DESC LIMIT 30")
        return page(
            request,
            "ops.html",
            nav="ops",
            libs=libs,
            rejects=rejects,
            public_url=s.public_url,
            running=fk_runs.busy(db),
        )

    return app
