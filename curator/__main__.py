"""curator command line.

python -m curator serve                     # pages and /publish on :8080, allow list read on schedule
python -m curator import film document.json # keep a review document without a signed publish
python -m curator refresh                   # read the allow list from Radarr and Sonarr now
python -m curator push-phones               # list registered phones
python -m curator push-forget DEVICE        # remove one phone by the prefix in push-phones
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

from fieldkit import logs, push

from . import allow, config, ingest
from .db import DB
from .document import LIBRARIES, Invalid, normalise
from .migrate import open_db


def _phones(db: DB, tz: str) -> str:
    """One line per phone, newest first, each named by the start of its token, never all of it."""
    lines = []
    for p in push.phones(db):
        seen = dt.datetime.fromtimestamp(p["last_seen"], ZoneInfo(tz))
        lines.append(f"{p['device']}  {p['environment']}  last seen {seen:%Y-%m-%d %H:%M %Z}")
    return "\n".join(lines) or "No phone is registered."


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="curator")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve")
    im = sub.add_parser("import", help="keep a review document from a file (local use)")
    im.add_argument("library", choices=LIBRARIES)
    im.add_argument("path")
    sub.add_parser("refresh")
    sub.add_parser("push-phones", help="list the phones registered for alerts")
    pf = sub.add_parser("push-forget", help="remove one phone from the alerts")
    pf.add_argument("device", help="the prefix shown by push-phones")
    a = ap.parse_args(argv)
    logs.setup()
    s = config.load()
    db = open_db(s.db_path)

    if a.cmd == "serve":
        import uvicorn

        from .web import create_app

        app = create_app(s, db, start_scheduler=True)
        port = int(os.environ.get("PORT", "8080"))
        uvicorn.run(app, host="0.0.0.0", port=port, log_config=None)  # nosec B104
        return 0
    if a.cmd == "import":
        raw = Path(a.path).read_bytes()
        try:
            doc = normalise(a.library, json.loads(raw))
            doc_id, new = ingest.accept(db, a.library, raw, doc)
        except (Invalid, ingest.Stale, json.JSONDecodeError) as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 1
        print(f"document {doc_id} {'kept' if new else 'already held'}")
        return 0
    if a.cmd == "refresh":
        from .web import default_clients

        clients = default_clients(s)
        done = allow.refresh_all(db, {lib: clients[lib] for lib in LIBRARIES}, "cli", s.common)
        if not done:
            print("another read is already running")
            return 1
        for lib, line in done.items():
            print(lib, line)
        return 0
    if a.cmd == "push-phones":
        print(_phones(db, s.timezone))
        return 0
    if a.cmd == "push-forget":
        said = push.forget_device(db, a.device)
        print(said)
        return 0 if said == "removed" else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
