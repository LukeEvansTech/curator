"""The phone's JSON. ``tests/fixtures/phone/*.json`` are the exact answers to the invented
documents in ``tests/data``; the phone app decodes copies of the same files.

``CURATOR_WRITE_FIXTURES=1 python -m pytest tests/test_phone.py`` writes them again; run
``prettier --write tests/fixtures/phone`` after it, as the lint step checks their layout.
"""

# pylint: disable=missing-function-docstring  # one-line tests

import json
import os
from pathlib import Path

from conftest import publish, read_now, sample

FIXTURES = Path(__file__).parent / "fixtures" / "phone"
ANSWERED = "2026-11-16T09:00:00Z"  # stands in for when a press was made, which is now


def plain(answer):
    """``answer`` with each form token as its stand-in: a real one is drawn from a signing key."""
    if isinstance(answer, list):
        return [plain(v) for v in answer]
    if not isinstance(answer, dict):
        return answer
    out = {k: plain(v) for k, v in answer.items()}
    if "token" in out:
        out["token"] = "form-token"
    if "tokens" in out:
        out["tokens"] = dict.fromkeys(out["tokens"], "form-token")
    return out


# Stand-ins for when the allow-list read ran, which is now, and for the next one.
READ = {
    "started_at": "2026-11-16T06:23:00Z",
    "finished_at": "2026-11-16T06:23:02Z",
    "last_success_at": "2026-11-16T06:23:02Z",
    "next_run_at": "2026-11-16T12:23:00Z",
}
LINES = {
    "Last read": "finished_at",
    "Last delivered": "last_success_at",
    "Next read": "next_run_at",
}


def timeless(answer):
    """``answer`` with the read's times and durations as their stand-ins."""
    if isinstance(answer, list):
        return [timeless(v) for v in answer]
    if not isinstance(answer, dict):
        return answer
    out = {k: READ[k] if k in READ and v else timeless(v) for k, v in answer.items()}
    if "seconds" in out:
        out["seconds"] = 0.5
    if out.get("at") and out.get("label") in LINES:
        out["at"] = READ[LINES[out["label"]]]
    return out


def same(name, answer):
    """``answer`` is the fixture ``name``; with CURATOR_WRITE_FIXTURES set, it becomes it."""
    answer = plain(answer)
    path = FIXTURES / f"{name}.json"
    if os.environ.get("CURATOR_WRITE_FIXTURES"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(answer, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    assert answer == json.loads(path.read_text(encoding="utf-8")), name


def test_every_answer_the_phone_reads_is_its_fixture(env, monkeypatch):
    _, _, client, *_ = env
    monkeypatch.setattr(
        "curator.text.IMDB", "https://www.imdb.example"
    )  # no real host in a fixture
    assert publish(client, "film", sample("film-v1")).status_code == 200
    assert publish(client, "tv", sample("tv-v2")).status_code == 200
    assert read_now(client).status_code == 200  # reads the IMDb ids
    week = client.get("/api/v1/week").json()
    same("week", week)
    same("review", client.get("/api/v1/review").json())
    same("deleted", client.get("/api/v1/deleted").json())
    # the two every app's phone reads, over the allow-list read made above
    same("status", timeless(client.get("/api/v1/status").json()))
    same("runs", timeless(client.get("/api/v1/runs").json()))
    token = next(lib for lib in week["libraries"] if lib["library"] == "film")["token"]
    press = {"library": "film", "id": 101, "action": "keep", "token": token}
    same("refused", client.post("/api/v1/act", json=press | {"token": "stale"}).json())
    same("pressed", client.post("/api/v1/act", json=press).json())
    answers = client.get("/api/v1/answers/film").json()  # read by the judge, not the phone
    for row in answers["kept"]:
        row["at"] = ANSWERED
    same("answers", answers)
