"""Opening the database: the schema, then what a database from an earlier version needs.

Every step is one a later start may run again: it finds nothing left to do.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from fieldkit.db import add_column

from . import ingest
from .db import DB, SCHEMA, STALE_PASSES

# A verdict kept before its document was recorded is given the only one published at that moment.
# With two or more it is left unknown: see STALE_PASSES.
FIRST_DOCUMENTS = """
UPDATE verdicts SET first_document = d.id
FROM (
    SELECT library, generated_at, min(id) AS id FROM documents
    GROUP BY library, generated_at HAVING count(*) = 1
) d
WHERE verdicts.first_document IS NULL
AND d.library = verdicts.library AND d.generated_at = verdicts.first_seen
"""


def _own_names(c: sqlite3.Connection) -> None:
    """Move each run named by its document to `ingest.document_key`.

    It was `doc-<id>`, which an engine may also use as a run id. Where one did, the two runs share
    a row: both are written again from the documents they came from."""
    rows = c.execute(
        "SELECT d.id, d.library, d.run_id FROM documents d"
        " JOIN runs r ON r.library = d.library AND r.run_key = 'doc-' || d.id"
        " WHERE NOT EXISTS (SELECT 1 FROM runs n WHERE n.library = d.library"
        " AND n.run_key = ? || d.id)",
        (ingest.DOCUMENT_KEY,),
    ).fetchall()
    for row in rows:
        if ingest.RUN_ID.match(row["run_id"]):
            continue  # this document has its engine's name, so the row is another's
        old, library = f"doc-{row['id']}", row["library"]
        shared = c.execute(
            "SELECT 1 FROM documents WHERE library = ? AND run_id = ?", (library, old)
        ).fetchone()
        if not shared:
            new = ingest.document_key(row["id"])
            for table in ("runs", "actions"):
                c.execute(
                    f"UPDATE {table} SET run_key = ? WHERE library = ? AND run_key = ?",  # nosec B608
                    (new, library, old),
                )
            for column in ("first_run", "last_run"):
                c.execute(
                    f"UPDATE verdicts SET {column} = ? WHERE library = ? AND {column} = ?",  # nosec B608
                    (new, library, old),
                )
            continue
        for table in ("runs", "actions"):
            c.execute(
                f"DELETE FROM {table} WHERE library = ? AND run_key = ?",  # nosec B608
                (library, old),
            )
        for d in c.execute(
            "SELECT id, doc FROM documents WHERE library = ? AND (id = ? OR run_id = ?)"
            " ORDER BY id",
            (library, row["id"], old),
        ).fetchall():
            ingest.record_run(c, library, d["id"], json.loads(d["doc"]))


def migrate(c: sqlite3.Connection) -> None:
    c.execute("BEGIN IMMEDIATE")
    add_column(c, "verdicts", "first_document", "INTEGER")
    c.execute(FIRST_DOCUMENTS)
    _own_names(c)
    c.execute(STALE_PASSES)


def open_db(path: Path | str) -> DB:
    return DB(path, SCHEMA, migrate)
