"""How a title's facts read, on the pages and on the phone."""

from __future__ import annotations

import math
import urllib.parse
from typing import Any

from .config import Settings

ORIGINS = {"feed": "added by a list", "requested": "requested", "unknown": "origin unknown"}
IMDB = "https://www.imdb.com"
NAMES = {"film": "Films", "tv": "TV"}
BYLINE = {"judge": "Judge", "engine": "Could not be assessed", "person": "You"}


def gb(v: Any) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(f):
        return ""
    return f"{f / 1000:,.2f} TB" if f >= 1000 else f"{f:,.1f} GB"


def cap_text(cap: Any) -> str:
    """The run's deletion cap as This week words it, on the page and on the phone."""
    return f"at most {cap} {'title' if cap == 1 else 'titles'} a run"


def imdb_fact(item: dict) -> str:
    """The rating as the IMDb link says it; plain "IMDb" when the record has no score."""
    if item.get("imdb_score") is None:
        return "IMDb"
    votes = f" on {int(item['imdb_votes']):,} votes" if item.get("imdb_votes") is not None else ""
    return f"IMDb {float(item['imdb_score']):.1f}{votes}"


def fact_list(item: dict) -> list[tuple[str, str]]:
    """Size, plays and origin, each with its kind; a fact the record lacks is left out."""
    parts = []
    if item.get("size_gb") is not None:
        parts.append(("size", gb(item["size_gb"])))
    if item.get("plays") is not None:
        n = int(item["plays"])
        parts.append(("plays", f"{n} play{'' if n == 1 else 's'}"))
    if item.get("finished_by"):
        parts.append(("plays", f"finished by {int(item['finished_by'])}"))
    origin = ORIGINS.get(item.get("origin") or "", "")
    if item.get("origin") == "requested" and item.get("requested_by"):
        origin = f"requested by {item['requested_by']}"
    if origin:
        parts.append(("origin", origin))
    return parts


def imdb_link(imdb_id: str, title: Any, year: Any) -> str:
    """The title's IMDb page when its id is known, else IMDb's own title search for it."""
    if imdb_id:
        return f"{IMDB}/title/{imdb_id}/"
    query = f"{title} {year}" if year else str(title)
    return f"{IMDB}/find/?" + urllib.parse.urlencode({"q": query, "s": "tt"})


def service_link(s: Settings, library: str, slug: str) -> str:
    """The title's page in Radarr or Sonarr, when a browser-facing base URL is set."""
    base = s.link_base(library)
    if not base or not slug:
        return ""
    kind = "movie" if library == "film" else "series"
    return f"{base}/{kind}/{urllib.parse.quote(slug, safe='')}"
