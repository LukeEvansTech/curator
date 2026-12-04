"""The client over the shared request code and a real socket: what the stand-in cannot show."""

# pylint: disable=protected-access

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from curator.arr import ArrError, Refusal, TagClient, radarr

KEY = "wire-key"
PNG = "\x89PNG\r\n\x1a\n"  # an image by its first bytes, so only its weight can refuse it


class Service(BaseHTTPRequestHandler):
    seen: list[tuple[str, str, str, bytes]] = []

    def _answer(self) -> None:
        size = int(self.headers.get("Content-Length") or 0)
        sent = self.rfile.read(size) if size else b""
        Service.seen.append((self.command, self.path, self.headers.get("X-Api-Key", ""), sent))
        if self.path == "/api/v3/tag/detail":
            body, status = json.dumps([{"id": 1, "label": "cleanup-keep", "movieIds": [7]}]), 200
        elif self.path == "/api/v3/tag" and self.command == "POST":
            body, status = json.dumps({"id": 2, "label": json.loads(sent)["label"]}), 201
        elif self.path.startswith("/api/v3/mediacover/7/"):
            body, status = PNG + "x" * (3 * 1024 * 1024), 200  # heavier than a poster may be
        elif self.path.startswith("/api/v3/mediacover/8/"):
            body, status = "", 404
        else:
            body, status = "no", 500
        raw = body.encode("latin-1")
        self.send_response(status)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    do_GET = do_POST = do_PUT = _answer  # noqa: N815

    def log_message(self, *args) -> None:  # pylint: disable=arguments-differ
        return


@pytest.fixture(name="client")
def _client():
    Service.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Service)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield TagClient(radarr(f"http://127.0.0.1:{server.server_address[1]}", KEY))
    server.shutdown()
    server.server_close()


def test_a_read_carries_the_key_and_is_decoded(client):
    assert client.tagged()["cleanup-keep"] == frozenset({7})
    method, path, key, sent = Service.seen[0]
    assert (method, path, key, sent) == ("GET", "/api/v3/tag/detail", KEY, b"")


def test_a_write_sends_its_body_as_json(client):
    client._send("POST", "/api/v3/tag", {"label": "cleanup-keep"})
    assert json.loads(Service.seen[-1][3]) == {"label": "cleanup-keep"}


def test_an_error_status_is_a_refusal_with_its_number_and_no_key_in_its_text(client):
    with pytest.raises(Refusal) as refused:
        client._send("GET", "/api/v3/anything")
    assert refused.value.status == 500 and KEY not in str(refused.value)
    assert len(Service.seen) == 1  # asked once: no retry


def test_a_poster_too_heavy_is_refused_and_a_missing_one_is_none(client):
    with pytest.raises(ArrError, match="more than this app will read"):
        client.poster(7, 250)
    assert client.poster(8, 250) is None


def test_a_service_that_is_not_there_is_an_arr_error():
    gone = TagClient(radarr("http://127.0.0.1:9", KEY), timeout=2)
    with pytest.raises(ArrError) as failed:
        gone.tagged()
    assert not isinstance(failed.value, Refusal) and KEY not in str(failed.value)
