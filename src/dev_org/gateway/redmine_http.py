"""A Redmine client that speaks to a real Redmine server over its REST API.

The Redmine board (``redmine.py``, issue #59) talks to Redmine through the
small ``RedmineClient`` protocol. Until issue #4329 its only client was held
in memory; this one sends the same three calls to a server: it lists, reads
and updates issues as JSON, with the API key in the ``X-Redmine-API-Key``
header.

The caller hands in the server's address and key (the operator's settings
hold them; the gateway never reads settings itself). Every request has a
time bound, and a server that is silent or answers with an error raises
:class:`RedmineError` with the status. The key is never part of a message.
"""

from __future__ import annotations

import http.client
import json
import socket
import threading
import urllib.parse
from contextlib import contextmanager, suppress
from http import HTTPStatus
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterator

#: Seconds a request may wait for the server before it is given up.
DEFAULT_TIMEOUT = 10.0
#: Issues asked for per page; Redmine caps a page at 100.
PAGE_SIZE = 100
#: The board fields that map onto a Redmine issue's own fields.
_FIELD_NAMES = {"title": "subject", "body": "description"}


class RedmineError(RuntimeError):
    """A Redmine request that failed; ``status`` is the HTTP status, or None when nothing answered."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        """Keep the message and the status the server gave."""
        super().__init__(message)
        self.status = status


class RedmineHttpClient:
    """The ``RedmineClient`` protocol over Redmine's REST API."""

    def __init__(self, *, url: str, key: str, timeout: float = DEFAULT_TIMEOUT) -> None:
        """Bind the client to one server address and API key."""
        self._url = url.rstrip("/")
        parts = urllib.parse.urlsplit(self._url)
        if parts.scheme not in {"http", "https"} or not parts.netloc or not _has_a_usable_port(parts):
            msg = f"the Redmine address {self._url!r} is not an http or https address"
            raise RedmineError(msg)
        # Python's own error for a bad header quotes the header's value, so the key is checked here.
        if not (key.isascii() and key.isprintable()):
            msg = "the Redmine API key holds a character that a request header cannot carry"
            raise RedmineError(msg)
        self._scheme, self._host, self._base_path = parts.scheme, parts.netloc, parts.path
        self._key = key
        self._timeout = timeout

    def __repr__(self) -> str:
        """Name the server, never the key."""
        return f"RedmineHttpClient(url={self._url!r})"

    def list_issues(self) -> list[dict[str, object]]:
        """Every issue the server holds, open and closed, in the common work model."""
        issues: list[dict[str, object]] = []
        offset = 0
        while True:
            page = self._request("GET", f"/issues.json?status_id=*&limit={PAGE_SIZE}&offset={offset}")
            batch = page.get("issues")
            if not isinstance(batch, list):
                msg = f"Redmine at {self._url} answered without a list of issues"
                raise RedmineError(msg, status=HTTPStatus.OK)
            issues.extend(_work_model(issue) for issue in batch)
            offset += len(batch)
            if not batch or offset >= int(page.get("total_count", 0)):
                return issues

    def get_issue(self, external_id: str) -> dict[str, object]:
        """One issue in the common work model."""
        return _work_model(self._request("GET", f"/issues/{external_id}.json").get("issue"))

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Write the title, body and state; Redmine has no labels, so they are left out."""
        issue: dict[str, object] = {
            _FIELD_NAMES[name]: value for name, value in fields.items() if name in _FIELD_NAMES
        }
        if "state" in fields:
            issue["status_id"] = self._status_id(str(fields["state"]))
        if issue:
            self._request("PUT", f"/issues/{external_id}.json", {"issue": issue})

    def _status_id(self, name: str) -> int:
        """The id of the Redmine status called ``name``."""
        for status in self._request("GET", "/issue_statuses.json").get("issue_statuses", []):
            if status.get("name") == name:
                return int(status["id"])
        msg = f"Redmine at {self._url} has no status called {name!r}"
        raise RedmineError(msg)

    def _request(self, method: str, path: str, payload: dict[str, object] | None = None) -> dict[str, Any]:
        """Send one request and return its JSON answer, or raise :class:`RedmineError`."""
        data = json.dumps(payload).encode() if payload is not None else None
        headers = {"X-Redmine-API-Key": self._key, "Content-Type": "application/json"}
        where = f"{method} {self._url}{path.split('?', maxsplit=1)[0]}"
        connection = self._connection()
        try:
            connection.connect()
            with _time_bound(connection.sock, self._timeout):
                connection.request(method, self._base_path + path, body=data, headers=headers)
                response = connection.getresponse()
                status, body = response.status, response.read()
        except (OSError, http.client.HTTPException) as error:
            msg = f"Redmine did not answer {where} within {self._timeout}s: {type(error).__name__}"
            raise RedmineError(msg) from None
        finally:
            connection.close()
        # A redirect is an error too: an update sent to the old address was never carried out.
        if status >= HTTPStatus.MULTIPLE_CHOICES:
            msg = f"Redmine answered {status} to {where}"
            raise RedmineError(msg, status=status)
        if payload is not None and not body.strip():
            return {}  # Redmine confirms an update with an empty answer.
        return _json_answer(body, where, status)

    def _connection(self) -> http.client.HTTPConnection:
        """A connection to the server, over TLS when the address says ``https``."""
        if self._scheme == "https":
            return http.client.HTTPSConnection(self._host, timeout=self._timeout)
        return http.client.HTTPConnection(self._host, timeout=self._timeout)


@contextmanager
def _time_bound(sock: socket.socket, seconds: float) -> Iterator[None]:
    """Give the whole exchange ``seconds``, and raise ``TimeoutError`` when it takes longer.

    A socket's own timeout starts again with every byte, so a server that
    sends one byte at a time would hold the caller for ever.
    """
    expired = threading.Event()

    def give_up() -> None:
        expired.set()
        with suppress(OSError):
            # The plain socket's shutdown wakes the reader and leaves its TLS state alone.
            socket.socket.shutdown(sock, socket.SHUT_RDWR)

    timer = threading.Timer(seconds, give_up)
    timer.daemon = True
    timer.start()
    try:
        yield
    finally:
        timer.cancel()
        if expired.is_set():
            raise TimeoutError


def _has_a_usable_port(parts: urllib.parse.SplitResult) -> bool:
    """Whether the address names no port, or one that is a number in range."""
    try:
        _ = parts.port
    except ValueError:
        return False
    return True


def _json_answer(body: bytes, where: str, status: int) -> dict[str, Any]:
    """The JSON object a server answered, or :class:`RedmineError` when it is not one."""
    try:
        answer = json.loads(body)
    except ValueError:
        answer = None
    if not isinstance(answer, dict):
        msg = f"Redmine answered {status} to {where} with something that is not a JSON object"
        raise RedmineError(msg, status=status)
    return answer


def _work_model(issue: object) -> dict[str, object]:
    """One Redmine issue as the board's common work model, or :class:`RedmineError` when it is not one."""
    if not isinstance(issue, dict) or "id" not in issue:
        msg = "Redmine answered with an issue that has no id"
        raise RedmineError(msg, status=HTTPStatus.OK)
    return {
        "external_id": str(issue["id"]),
        "revision": str(issue.get("updated_on", "")),
        "title": issue.get("subject", ""),
        "state": (issue.get("status") or {}).get("name", ""),
        "body": issue.get("description") or "",
        "priority": (issue.get("priority") or {}).get("name", ""),
    }


__all__ = ["DEFAULT_TIMEOUT", "RedmineError", "RedmineHttpClient"]
