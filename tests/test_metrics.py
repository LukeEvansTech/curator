"""/metrics: the exact text the cluster's alert rules and dashboards read."""

import re

from conftest import KEYS, publish, read_now, sample, signed

OLD_TEXT = (
    "# HELP curator_last_document_timestamp_seconds When the newest accepted review document for a library arrived.\n"
    "# TYPE curator_last_document_timestamp_seconds gauge\n"
    'curator_last_document_timestamp_seconds{library="film"} 1794729600\n'
    'curator_last_document_timestamp_seconds{library="tv"} 1794819600\n'
    "# TYPE curator_documents_total counter\n"
    'curator_documents_total{library="film"} 1\n'
    'curator_documents_total{library="tv"} 1\n'
    "# TYPE curator_going_titles gauge\n"
    'curator_going_titles{library="film"} 3\n'
    'curator_going_titles{library="tv"} 1\n'
    "# TYPE curator_going_gigabytes gauge\n"
    'curator_going_gigabytes{library="film"} 74.6\n'
    'curator_going_gigabytes{library="tv"} 12.0\n'
    "# TYPE curator_allow_refresh_ok gauge\n"
    'curator_allow_refresh_ok{library="film"} 0\n'
    'curator_allow_refresh_ok{library="tv"} 1\n'
    "# TYPE curator_catalogue_titles gauge\n"
    'curator_catalogue_titles{library="film"} 6\n'
    'curator_catalogue_titles{library="tv"} 2\n'
    "# TYPE curator_publish_rejected gauge\n"
    "curator_publish_rejected 1\n"
)


def samples(text: str) -> list[tuple[str, tuple[tuple[str, str], ...], float]]:
    """Each sample line as (name, labels, float value)."""
    out = []
    for line in text.splitlines():
        if line.startswith("#"):
            continue
        m = re.fullmatch(r"(\w+)(?:\{([^}]*)\})? (\S+)", line)
        assert m, line
        labels = tuple(tuple(p.split("=", 1)) for p in (m[2] or "").split(",") if p)
        out.append((m[1], labels, float(m[3])))
    return out


def test_metrics_text_is_exactly_what_the_alert_rules_were_written_against(env):
    _, db, client, film, _ = env
    assert publish(client, "film", sample("film-v1")).status_code == 200
    assert publish(client, "tv", sample("tv-v2")).status_code == 200
    # a rejected publish, and the read that failed after a good one (film), against one never made (tv)
    body, headers = signed("film", sample("film-v1"), KEYS["tv"])
    assert client.post("/publish/film", content=body, headers=headers).status_code == 401
    read_now(client)
    film.fail = OSError("down")
    read_now(client)
    # fixed times, and a going size that is a whole number of gigabytes
    db.run("UPDATE documents SET received_at = '2026-11-15 08:00:00' WHERE library = 'film'")
    db.run("UPDATE documents SET received_at = '2026-11-16 09:00:00' WHERE library = 'tv'")
    db.run("UPDATE runs SET going_gb = 12 WHERE library = 'tv'")
    # The app's own lines come first; the ones every app shares follow and change with the library.
    text, _, shared = client.get("/metrics").text.partition("# HELP fieldkit_")
    assert 'fieldkit_build_info{app="curator",' in shared
    assert 'fieldkit_last_success_timestamp_seconds{library="tv"} 1794819600\n' in shared
    # the two reads made above, and no interval: the late rule would set the reads' six hours
    # against a document that comes weekly
    assert "fieldkit_run_" in shared
    assert "fieldkit_schedule_interval_seconds" not in shared
    # The one accepted difference: the shared library prints a whole-number float as "12", where
    # the old code printed "12.0". Prometheus reads both as the same value.
    assert text == re.sub(
        r"^(curator_going_gigabytes\{[^}]*\} \d+)\.0$", r"\1", OLD_TEXT, flags=re.MULTILINE
    )
    assert text != OLD_TEXT
    assert samples(text) == samples(OLD_TEXT)
