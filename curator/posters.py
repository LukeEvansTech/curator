"""Every title's poster, from this app's own address."""

from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse
from fieldkit import images

from .arr import POSTER_WIDTHS, ArrError, TagClient, image_type
from .config import Settings
from .document import LIBRARIES

log = logging.getLogger(__name__)
POSTER_SECONDS = 7 * 86400  # how long a browser keeps a poster this app holds
NO_POSTER_SECONDS = 3600  # and how long it takes the placeholder for an answer
NO_POSTER = "/static/poster.svg"


def keep_file(path: Path, data: bytes) -> None:
    """Write beside the target, then rename, so a reader never meets half a poster. A volume
    that cannot be written costs only the next fetch."""
    name = ""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            name = tmp.name
            tmp.write(data)
        os.replace(name, path)
    except OSError as exc:
        log.warning("poster %s could not be kept: %s", path.name, exc)
        if name:
            Path(name).unlink(missing_ok=True)


def attach(app: FastAPI, s: Settings, clients: dict[str, TagClient]) -> None:
    """Add the poster route."""

    @app.get("/poster/{library}/{item_id}")
    def poster(request: Request, library: str, item_id: int, w: int = POSTER_WIDTHS[0]):
        """One title's poster, from this app's own address so the page loads nothing from
        elsewhere. Fetched from the service once and then kept, so a title that has left the
        library still shows the poster it had. No poster: the placeholder."""
        if library not in LIBRARIES or not 0 < item_id < 10**15:
            raise HTTPException(404, "poster not found")
        width = w if w in POSTER_WIDTHS else POSTER_WIDTHS[0]
        folder = s.data_dir / "posters" / library

        def kept(size: int) -> tuple[bytes, str]:
            try:
                data = (folder / f"{item_id}-{size}").read_bytes()
            except OSError:
                data = b""
            return data, image_type(data[:16])

        data, kind = kept(width)
        wait = POSTER_SECONDS
        if not kind:
            wait = NO_POSTER_SECONDS
            try:
                found = clients[library].poster(item_id, width)
            except ArrError:
                found, wait = None, 0  # no answer is not "no poster": ask again on the next view
            if found:
                data, kind = found
                wait = POSTER_SECONDS
                keep_file(folder / f"{item_id}-{width}", data)
            else:
                # Gone from the service, or no answer: the other width, kept earlier, still shows it.
                data, kind = next((p for p in map(kept, POSTER_WIDTHS) if p[1]), (b"", ""))
        if not kind:
            cache = f"private, max-age={wait}" if wait else "no-store"
            # the version in the address is what lets a browser keep the file
            where = f"{NO_POSTER}?v={s.version}"
            return RedirectResponse(where, status_code=302, headers={"Cache-Control": cache})
        # checked again after `wait`, at once when the service gave no answer; unchanged is a 304
        return images.response(request, data, max_age=wait, media_type=kind)
