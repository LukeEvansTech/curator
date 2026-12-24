"""How likely a person is to keep a title the list means to delete, read from their own answers.

Used only to order a review list, most likely keeps first, so the titles worth a look come
before the ones that are nearly always let go. It decides nothing: every title is still asked.

The estimate is a small naive Bayes over what the app already holds for a title: its vote count,
its score and its genres. Each is counted over the answered titles that have it, so a title with
no rating, or one whose genres left with it when it was deleted, still counts for the rest.

Its number is good for ordering and poor as a probability, so a card never shows it. A card says
how many of the answered titles the estimate places nearest this one were kept (`alike`).
"""

from __future__ import annotations

import math
from typing import Any, Iterable

# Below this many answers, or keeps among them, the order is left as the list has it.
MIN_ANSWERS = 40
MIN_KEPT = 5
# How many answered titles a card's "most like this" is counted over.
ALIKE = 30

VOTE_EDGES = (5_000, 15_000, 45_000, 100_000)
SCORE_EDGES = (5.5, 6.0, 6.5, 7.0)


def _band(value: Any, edges: tuple[float, ...]) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return sum(value >= edge for edge in edges)


def features(row: dict) -> list[str]:
    """What is known about a title, as the names the counts are kept under."""
    out = []
    votes = _band(row.get("imdb_votes"), VOTE_EDGES)
    score = _band(row.get("imdb_score"), SCORE_EDGES)
    if votes is not None and row.get("imdb_votes"):
        out.append(f"votes:{votes}")
    if score is not None:
        out.append(f"score:{score}")
    out += [
        f"genre:{g}" for g in sorted({g for g in row.get("genres") or [] if isinstance(g, str)})
    ]
    return out


def learn(kept: Iterable[dict], let_go: Iterable[dict]) -> dict[str, Any] | None:
    """The counts an estimate is drawn from, or None when there are too few answers to go on."""
    sides = {True: list(kept), False: list(let_go)}
    if len(sides[True]) < MIN_KEPT or len(sides[True]) + len(sides[False]) < MIN_ANSWERS:
        return None
    # For each kind of fact, how many answered titles on each side have it at all.
    known = {side: {"votes": 0, "score": 0, "genre": 0} for side in sides}
    seen: dict[bool, dict[str, int]] = {True: {}, False: {}}
    for side, rows in sides.items():
        for row in rows:
            names = features(row)
            for kind in {name.split(":")[0] for name in names}:
                known[side][kind] += 1
            for name in names:
                seen[side][name] = seen[side].get(name, 0) + 1
    model: dict[str, Any] = {
        "n": {side: len(rows) for side, rows in sides.items()},
        "known": known,
        "seen": seen,
    }
    # Every answered title with its own estimate, for `alike`.
    model["answered"] = sorted(
        (_logit(model, row), side) for side, rows in sides.items() for row in rows
    )
    return model


def _logit(model: dict[str, Any], row: dict) -> float:
    logit = math.log((model["n"][True] + 1) / (model["n"][False] + 1))
    for name in features(row):
        kind = name.split(":")[0]
        if not model["seen"][True].get(name) and not model["seen"][False].get(name):
            continue  # a fact no answered title has says nothing either way
        # Laplace smoothing: one imagined title on each side, with and without the fact.
        rate = {
            side: (model["seen"][side].get(name, 0) + 1) / (model["known"][side][kind] + 2)
            for side in (True, False)
        }
        logit += math.log(rate[True] / rate[False])
    return logit


def chance(model: dict[str, Any] | None, row: dict) -> float | None:
    """The estimate for a title, 0 to 1 and higher for a likelier keep, or None without a model."""
    if model is None:
        return None
    return 1 / (1 + math.exp(-_logit(model, row)))


def alike(model: dict[str, Any] | None, row: dict) -> tuple[int, int] | None:
    """Of the answered titles the estimate places nearest this one, (how many were kept, how many
    were counted), or None without a model."""
    if model is None:
        return None
    here = _logit(model, row)
    nearest = sorted(model["answered"], key=lambda pair: abs(pair[0] - here))[:ALIKE]
    return sum(side for _, side in nearest), len(nearest)


def said(found: tuple[int, int] | None) -> str:
    """What a card says of a title, or "" when there is nothing to go on."""
    if not found:
        return ""
    kept, counted = found
    return f"You kept {kept} of the {counted} answered titles most like this"
