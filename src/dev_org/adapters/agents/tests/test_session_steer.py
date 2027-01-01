"""SessionSteer: operator relay into a running session (issue #156).

The service sends a steer through opencode's own HTTP synthetic-input API
(delivery ``steer``) using the local service registration's url and
password. These tests run a real local HTTP server (``http.server``), so
the request shape — path, method, auth header, payload — is observed as it
actually leaves the service, and the error paths (missing registration,
refused steer, unreachable server) are each exercised.
"""

from __future__ import annotations

import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from dev_org.adapters.agents.session_steer import SessionSteer, SteerError

PASSWORD = "test-password-123"  # noqa: S105 - a test fixture password, not a credential
AUTH = "Basic " + base64.b64encode(f"opencode:{PASSWORD}".encode()).decode()


class RecordingServer:
    """A local HTTP server that records the steer request and answers."""

    def __init__(self, *, reply: dict[str, object] | None = None, status: int = 200) -> None:
        """Start a server answering with ``reply`` at ``status``."""
        self.captured: list[dict[str, object]] = []
        self._reply = reply
        self._status = status

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length).decode()
                record = {
                    "path": self.path,
                    "method": self.command,
                    "auth": self.headers.get("Authorization"),
                    "payload": json.loads(body) if body else None,
                }
                server.captured.append(record)
                if server._reply is not None:
                    payload = json.dumps(server._reply).encode()
                    self.send_response(server._status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                else:
                    self.send_response(200)
                    self.end_headers()

            def log_message(self, fmt: str, *args: object) -> None:
                del fmt, args  # keep the test output clean

        server = self
        self._httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        """Stop the server thread."""
        self._httpd.shutdown()
        self._thread.join(timeout=5)


@pytest.fixture
def server():
    """A recording steer server for one test; always torn down."""
    srv = RecordingServer(reply={"data": {"id": "msg_abc123"}})
    yield srv
    srv.close()


def _service_file(tmp_path, *, url: str | None = None, password: str = PASSWORD) -> str:
    """Write a service registration file; return its path."""
    info = {"url": url or "http://127.0.0.1:1", "password": password}
    path = tmp_path / "service.json"
    path.write_text(json.dumps(info))
    return str(path)


def test_a_steer_posts_to_the_synthetic_endpoint_with_basic_auth(server, tmp_path) -> None:
    """The steer reaches POST /api/session/:id/synthetic with auth + steer payload."""
    service_file = _service_file(tmp_path, url=f"http://127.0.0.1:{server.port}")
    steer = SessionSteer(service_file=Path(service_file))

    message_id = steer.steer(session_id="ses_abc", text="Please check the failing test.")

    assert message_id == "msg_abc123"
    assert len(server.captured) == 1
    record = server.captured[0]
    assert record["method"] == "POST"
    assert record["path"] == "/api/session/ses_abc/synthetic"
    assert record["auth"] == AUTH
    payload = record["payload"]
    assert payload["text"] == "Please check the failing test."
    assert payload["delivery"] == "steer"


def test_a_missing_registration_is_a_concrete_error(tmp_path) -> None:
    """No service.json means a named SteerError, never a guess."""
    steer = SessionSteer(service_file=tmp_path / "missing.json")

    with pytest.raises(SteerError, match="cannot read the engine service registration"):
        steer.steer(session_id="ses_abc", text="hello")


def test_a_registration_without_a_password_is_refused(tmp_path) -> None:
    """A registration missing the password cannot authenticate; named error."""
    service_file = _service_file(tmp_path, password="")
    steer = SessionSteer(service_file=Path(service_file))

    with pytest.raises(SteerError, match="no password"):
        steer.steer(session_id="ses_abc", text="hello")


def test_a_refused_steer_names_the_http_status(tmp_path) -> None:
    """A 404/401 from the server is reported with its status."""
    srv = RecordingServer(reply={"message": "session not found"}, status=404)
    try:
        service_file = _service_file(tmp_path, url=f"http://127.0.0.1:{srv.port}")
        steer = SessionSteer(service_file=Path(service_file))

        with pytest.raises(SteerError, match="404"):
            steer.steer(session_id="ses_abc", text="hello")
    finally:
        srv.close()


def test_an_unreachable_server_names_the_reason(tmp_path) -> None:
    """A connection failure is reported, never swallowed."""
    service_file = _service_file(tmp_path, url="http://127.0.0.1:1")  # nothing listens here
    steer = SessionSteer(service_file=Path(service_file), timeout=2.0)

    with pytest.raises(SteerError, match="could not reach"):
        steer.steer(session_id="ses_abc", text="hello")


def test_an_empty_steer_is_refused_before_any_request(tmp_path) -> None:
    """Whitespace-only text is refused without touching the server."""
    srv = RecordingServer()
    try:
        service_file = _service_file(tmp_path, url=f"http://127.0.0.1:{srv.port}")
        steer = SessionSteer(service_file=Path(service_file))

        with pytest.raises(SteerError, match="non-empty"):
            steer.steer(session_id="ses_abc", text="   ")
        assert srv.captured == []
    finally:
        srv.close()


def test_a_success_without_a_message_id_is_not_claimed(tmp_path) -> None:
    """A 200 without an id in the body is reported, not silently accepted."""
    srv = RecordingServer(reply={"data": {}})
    try:
        service_file = _service_file(tmp_path, url=f"http://127.0.0.1:{srv.port}")
        steer = SessionSteer(service_file=Path(service_file))

        with pytest.raises(SteerError, match="did not return a message id"):
            steer.steer(session_id="ses_abc", text="hello")
    finally:
        srv.close()
