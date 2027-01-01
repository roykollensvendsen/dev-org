"""A local door to the REST service: a Unix socket only the operator can open.

A session outside the hub (a window the operator opened by hand) reads events
and its inbox, and sends a message, through this socket instead of holding the
hub's database password (issue #294). The hub serves :class:`RestService` on
a Unix socket created with mode 0600, so only the operator's own user can
connect. Every request carries an issued session token (issue #271); the
service refuses a missing or wrong one.

The wire form is one JSON object per line each way. A request is
``{"route": "events" | "inbox" | "send" | "say", "token": "...", "params": {...}}``;
``events`` with ``"log": true`` pages through the records ``dev-org log``
prints, from ``start``, so a client prints the same page (CLI-R40);
``say`` takes ``issue`` and ``text`` and runs the hub's own ``dev-org say``;
an answer is ``{"ok": true, "result": ...}`` or ``{"ok": false, "error": "..."}``.
The client side, :func:`dev_org.foundation.state.local_api_client.request`, needs only
the socket path and the token, so a session-profile process never opens the database.
"""

from __future__ import annotations

import contextlib
import json
import os
import socketserver
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.foundation.state.local_api_client import MAX_LINE

if TYPE_CHECKING:
    from dev_org.entries.api.rest.service import RestService

#: The routes a local client may call, each a RestService method.
ROUTES = ("events", "inbox", "send", "say")


def _dispatch(service: RestService, request: dict[str, Any]) -> object:
    """Run one request against the service; raise on an unknown route."""
    route = request.get("route")
    token = request.get("token")
    params = request.get("params") or {}
    if not isinstance(params, dict):
        msg = "params must be an object"
        raise TypeError(msg)
    if route == "events" and params.get("log"):
        # The log page's records, the lines `dev-org log` prints (CLI-R40).
        return service.log_page(token, int(params.get("start", 0)), int(params.get("limit", 500)))
    if route == "events":
        return service.events(token, int(params.get("after_seq", 0)), int(params.get("limit", 100)))
    if route == "inbox":
        return service.inbox(token, str(params.get("session_id") or ""))
    if route == "send":
        return service.send(token, params)
    if route == "say":
        return _say(service, token, params)
    msg = f"unknown route {route!r}; known routes: {', '.join(ROUTES)}"
    raise ValueError(msg)


def _say(service: RestService, token: str | None, params: dict[str, Any]) -> object:
    """Run the hub's own ``dev-org say`` for the issue and words in ``params``."""
    issue, text = str(params.get("issue") or ""), str(params.get("text") or "")
    return service.say(token, issue, text, dry_run=bool(params.get("dry_run")))


def answer(service: RestService, line: bytes) -> dict[str, Any]:
    """The answer to one request line: the result, or the reason it was refused."""
    try:
        request = json.loads(line)
    except ValueError as error:
        return {"ok": False, "error": f"not JSON: {error}"}
    if not isinstance(request, dict):
        return {"ok": False, "error": "a request is one JSON object"}
    try:
        return {"ok": True, "result": _dispatch(service, request)}
    except PermissionError as error:
        return {"ok": False, "error": str(error), "refused": True}
    except (ValueError, LookupError, TypeError) as error:
        return {"ok": False, "error": str(error)}


class _Handler(socketserver.StreamRequestHandler):
    """Answer each request line on one connection."""

    server: LocalApiServer

    def handle(self) -> None:
        for line in iter(lambda: self.rfile.readline(MAX_LINE), b""):
            if not line.strip():
                continue
            reply = answer(self.server.service, line)
            self.wfile.write((json.dumps(reply) + "\n").encode())


class LocalApiServer(socketserver.ThreadingUnixStreamServer):
    """The Unix-socket server; the socket file is mode 0600 from the start."""

    daemon_threads = True

    def __init__(self, path: str | Path, service: RestService) -> None:
        """Bind ``path`` (replacing a stale socket) so only the owner can open it."""
        self.service = service
        self.socket_path = Path(path)
        self.socket_path.parent.mkdir(parents=True, exist_ok=True)
        if self.socket_path.is_socket():
            self.socket_path.unlink()
        old = os.umask(0o177)
        try:
            super().__init__(str(self.socket_path), _Handler)
        finally:
            os.umask(old)
        self.socket_path.chmod(0o600)

    def server_close(self) -> None:
        """Close the listener and remove its socket file."""
        super().server_close()
        with contextlib.suppress(FileNotFoundError):
            self.socket_path.unlink()


__all__ = ["ROUTES", "LocalApiServer", "answer"]
