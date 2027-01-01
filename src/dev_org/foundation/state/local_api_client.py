"""The client's side of the hub's local socket: one request, one answer (issue #294).

A session outside the hub asks the hub's socket instead of opening the store
(CLI-R40). This side needs only the socket path and the token, and imports
nothing of dev-org, so a command that asks the hub does not reach the
service that answers. The server's side is :mod:`dev_org.entries.api.rest.socket_server`.
"""

from __future__ import annotations

import json
import socket
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pathlib import Path

#: The largest line either side reads, so one peer cannot exhaust the other's memory.
MAX_LINE = 1 << 20


def request(path: str | Path, route: str, token: str | None, **params: object) -> dict[str, Any]:
    """Send one request over the socket at ``path`` and return the parsed answer."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.connect(str(path))
        payload = {"route": route, "token": token, "params": params}
        client.sendall((json.dumps(payload) + "\n").encode())
        with client.makefile("rb") as reader:
            line = reader.readline(MAX_LINE)
    reply = json.loads(line) if line else {"ok": False, "error": "no answer from the local API"}
    return reply if isinstance(reply, dict) else {"ok": False, "error": "malformed answer"}


__all__ = ["MAX_LINE", "request"]
