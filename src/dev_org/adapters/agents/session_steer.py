"""Operator steer: send input into a running delivery session (issue #156).

Layer 3 of the operator-insight vision: an operator wants to talk directly
to a running session to debug, fix, and steer it. The engine (opencode) owns
its session's stdio through ACP, and refuses a second ACP prompt while one is
active, so the operator channel must be opencode's *own* supported HTTP API:
``POST /api/session/:id/synthetic`` with delivery ``steer``. This is the same
mechanism opencode itself uses to deliver in-band input (for example shell
job output) to a session, and it is exposed by the background service that
shares the engine's session store — so a steer reaches the running session
without touching the engine's ACP channel.

Design:

- The service reads the local service registration (``service.json``) for
  the server URL and password, then calls the synthetic-input endpoint with
  HTTP Basic auth (``opencode:<password>``). Nothing here opens a second
  ACP connection, so the engine's stdio is never disturbed.
- The caller supplies the session id (the durable log's task -> session
  mapping) and the steer text; the service returns the admitted message id
  or raises a concrete error, never guessing.
- A missing or unreadable service registration, an unreachable server, or a
  refused steer is reported honestly; the service never fabricates a
  delivery it did not make.
"""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
from pathlib import Path

#: The username opencode's own CLI uses for local server auth.
_SERVER_USER = "opencode"


class SteerError(RuntimeError):
    """A steer could not be delivered; the message names the concrete cause."""


class SessionSteer:
    """Send a steer into a running engine session via opencode's HTTP API.

    ``service_file`` is opencode's local service registration
    (``~/.local/state/opencode/service.json``), which holds the server URL
    and password. The URL and password are read on each call, so an
    upgraded or restarted server is picked up without a restart here.
    """

    def __init__(self, *, service_file: Path | None = None, timeout: float = 15.0) -> None:
        """Bind the service to the registration file and HTTP timeout."""
        self.service_file = service_file or (Path.home() / ".local" / "state" / "opencode" / "service.json")
        self.timeout = timeout

    def steer(self, *, session_id: str, text: str) -> str:
        """Deliver one steer to the session; return the admitted message id.

        The steer is sent as synthetic input with ``delivery: "steer"`` —
        the same in-band delivery the engine itself uses for shell output,
        so the running session receives it as an instruction. Raises
        ``SteerError`` when the registration, the server, or the session is
        not reachable; it never reports success it did not observe.
        """
        if not text.strip():
            msg = "a steer needs non-empty text"
            raise SteerError(msg)
        url, password = self._registration()
        token = base64.b64encode(f"{_SERVER_USER}:{password}".encode()).decode()
        payload = json.dumps({"text": text.strip(), "delivery": "steer"}).encode()
        # The url is the engine's own local registration (never user input);
        # a session id is a safe, alphanumeric path segment.
        request = urllib.request.Request(  # noqa: S310 - registration-owned local server url
            f"{url}/api/session/{session_id}/synthetic",
            data=payload,
            method="POST",
            headers={
                "Authorization": f"Basic {token}",
                "Content-Type": "application/json",
            },
        )
        try:
            # The URL comes from opencode's own service registration, never
            # from user input; only the registration's http(s) url is used.
            with urllib.request.urlopen(  # noqa: S310 - registration-owned url
                request, timeout=self.timeout
            ) as response:
                body = json.loads(response.read().decode())
        except urllib.error.HTTPError as error:
            detail = self._error_detail(error)
            msg = f"steer refused by the server ({error.code}): {detail}"
            raise SteerError(msg) from None
        except urllib.error.URLError as error:
            raise SteerError(self._unreached(error.reason)) from None
        except TimeoutError as error:
            # A server that took the connection but never answered is no receipt (DEL-R44).
            raise SteerError(self._unreached(error)) from None
        data = body.get("data") if isinstance(body, dict) else None
        message_id = data.get("id") if isinstance(data, dict) else None
        if not isinstance(message_id, str) or not message_id:
            msg = "steer was sent but the server did not return a message id"
            raise SteerError(msg)
        return message_id

    def _registration(self) -> tuple[str, str]:
        """The server URL and password from the local registration file."""
        try:
            raw = self.service_file.read_text(encoding="utf-8")
            info = json.loads(raw)
        except (OSError, ValueError) as error:
            msg = f"cannot read the engine service registration: {error}"
            raise SteerError(msg) from None
        url = info.get("url")
        password = info.get("password")
        if not isinstance(url, str) or not url:
            msg = "the engine service registration has no server url"
            raise SteerError(msg)
        if not isinstance(password, str) or not password:
            msg = "the engine service registration has no password"
            raise SteerError(msg)
        return url.rstrip("/"), password

    def _unreached(self, reason: object) -> str:
        """Why no receipt came back: no answer within the time limit, or no server at all."""
        if isinstance(reason, TimeoutError):
            return f"the engine did not answer within {self.timeout:g}s"
        return f"steer could not reach the engine server: {reason}"

    @staticmethod
    def _error_detail(error: urllib.error.HTTPError) -> str:
        """A short, readable reason from an HTTP error body."""
        try:
            body = json.loads(error.read().decode())
        except ValueError, OSError:
            return str(error)
        message = body.get("message") if isinstance(body, dict) else None
        return str(message) if message else str(error)


__all__ = ["SessionSteer", "SteerError"]
