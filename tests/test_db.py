"""A database written by the old in-app DB class opens unchanged through fieldkit's."""

import sqlite3

from curator.db import DB, SCHEMA, count_rows, latest_doc


def _old_code_database(path):
    # The old class: its connection settings, then SCHEMA, then data.
    c = sqlite3.connect(path, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.executescript(SCHEMA)
    c.execute("INSERT INTO kv (key, value) VALUES ('allow_refresh:film', '{\"ok\": true}')")
    c.execute(
        "INSERT INTO documents (library, version, run_id, generated_at, size, body, doc, sha256)"
        " VALUES ('film', 1, 'r1', '2026-11-01T00:00:00Z', 1, 'b', '{\"n\": 1}', 'abc')"
    )
    c.commit()
    c.close()


def _sql(path):
    c = sqlite3.connect(path)
    try:
        return dict(c.execute("SELECT name, sql FROM sqlite_master").fetchall())
    finally:
        c.close()


def test_old_database_opens_reads_and_writes(tmp_path):
    path = tmp_path / "curator.db"
    _old_code_database(path)
    before = _sql(path)
    db = DB(path, SCHEMA)
    assert _sql(path) == before  # no table or index was changed, added or dropped
    assert db.get("allow_refresh:film", None) == {"ok": True}
    assert latest_doc(db, "film") == (1, {"n": 1})
    assert count_rows(db, "SELECT count(*) FROM documents WHERE library = ?", "film") == 1
    db.put("allow_refresh:tv", {"ok": False})
    assert DB(path, SCHEMA).get("allow_refresh:tv", None) == {"ok": False}
    assert db.one("PRAGMA journal_mode")[0] == "wal"


def test_latest_and_count_when_empty(tmp_path):
    db = DB(tmp_path / "x.db", SCHEMA)
    assert latest_doc(db, "film") is None
    assert count_rows(db, "SELECT max(id) FROM documents") == 0
