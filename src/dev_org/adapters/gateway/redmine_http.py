"""A Redmine client that speaks to a real server over its REST interface.

It fulfils the ``RedmineClient`` protocol of ``redmine.py`` with JSON over
HTTP (issue #5249). The caller hands in the server's address, the project
and the access key; this module reads no settings itself. Every request has
a time limit, and every failure raises ``RedmineError`` naming the server,
never the key, so a server that is down never looks like an empty project
(BOX-R6).
"""

from __future__ import annotations

import http.client
import json
import urllib.parse
from dataclasses import dataclass

PAGE_SIZE = 100
TIMEOUT_SECONDS = 10.0
_OK = range(200, 300)

# The owned fields Redmine can hold, and the Redmine field each becomes.
_SENDABLE = {"title": "subject", "body": "description", "state": "status_id"}


class RedmineError(RuntimeError):
    """A Redmine server could not be read or written; never holds the key."""

    def __init__(self, url: str, problem: str) -> None:
        """Name the server and what went wrong with it."""
        super().__init__(f"Redmine at {url}: {problem}")


@dataclass(frozen=True)
class RedmineServer:
    """Where a Redmine project lives and the key that opens it."""

    url: str
    project: str
    api_key: str
    timeout: float = TIMEOUT_SECONDS

    def __repr__(self) -> str:
        """Show the server and project, never the key."""
        return f"RedmineServer(url={self.url!r}, project={self.project!r})"


class RedmineHttp:
    """Read and update one Redmine project's issues over HTTP."""

    def __init__(self, server: RedmineServer) -> None:
        """Bind the client to one server and project."""
        self.server = server

    # -- RedmineClient protocol --------------------------------------------

    def list_issues(self) -> list[dict[str, object]]:
        """Return every open issue of the project, reading every page."""
        issues: list[dict[str, object]] = []
        while True:
            page = self._page(len(issues))
            found = self._list_of(page, "issues")
            issues.extend(_work_model(issue) for issue in found)
            if not found or len(issues) >= _count(page):
                return issues

    def get_issue(self, external_id: str) -> dict[str, object]:
        """Return one issue by its number, in the common work model."""
        issue = self._request("GET", f"/issues/{_number(external_id)}.json").get("issue")
        if not isinstance(issue, dict):
            raise RedmineError(self.server.url, f"sent no issue for #{external_id}")
        return _work_model(issue)

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Send the owned fields Redmine can hold; refuse any it cannot."""
        unsendable = sorted(set(fields) - set(_SENDABLE))
        if unsendable:
            raise RedmineError(self.server.url, f"cannot hold the owned fields {', '.join(unsendable)}")
        change = {_SENDABLE[key]: value for key, value in fields.items()}
        if "status_id" in change:
            change["status_id"] = self._status_id(str(change["status_id"]))
        self._request("PUT", f"/issues/{_number(external_id)}.json", {"issue": change})

    # -- reads and the one request -----------------------------------------

    def _page(self, offset: int) -> dict[str, object]:
        query = {"project_id": self.server.project, "status_id": "open", "offset": offset, "limit": PAGE_SIZE}
        return self._request("GET", f"/issues.json?{urllib.parse.urlencode(query)}")

    def _status_id(self, name: str) -> int:
        for status in self._list_of(self._request("GET", "/issue_statuses.json"), "issue_statuses"):
            if status.get("name") == name:
                return int(str(status["id"]))
        raise RedmineError(self.server.url, f"has no issue status named {name!r}")

    def _list_of(self, answer: dict[str, object], key: str) -> list[dict[str, object]]:
        found = answer.get(key)
        if not isinstance(found, list):
            raise RedmineError(self.server.url, f"sent no {key} list")
        return [item for item in found if isinstance(item, dict)]

    def _request(self, method: str, path: str, payload: dict[str, object] | None = None) -> dict[str, object]:
        where = f"{method} {path.split('?', maxsplit=1)[0]}"
        try:
            status, text = self._send(method, path, payload)
        except (TimeoutError, OSError, http.client.HTTPException) as exc:
            raise RedmineError(self.server.url, f"did not answer {where}: {type(exc).__name__}") from None
        if status not in _OK:
            raise RedmineError(self.server.url, f"refused {where}: HTTP {status}")
        return self._json_object(text, where)

    def _send(self, method: str, path: str, payload: dict[str, object] | None) -> tuple[int, bytes]:
        address = urllib.parse.urlsplit(self.server.url)
        connection = _connection(address, self.server.timeout)
        headers = {"X-Redmine-API-Key": self.server.api_key, "Content-Type": "application/json"}
        body = None if payload is None else json.dumps(payload).encode()
        try:
            connection.request(method, address.path.rstrip("/") + path, body=body, headers=headers)
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def _json_object(self, text: bytes, where: str) -> dict[str, object]:
        if not text.strip():
            return {}
        try:
            answer = json.loads(text)
        except ValueError:
            raise RedmineError(self.server.url, f"answered {where} with something that is not JSON") from None
        if not isinstance(answer, dict):
            raise RedmineError(self.server.url, f"answered {where} with JSON that is not an object")
        return answer


def _connection(address: urllib.parse.SplitResult, timeout: float) -> http.client.HTTPConnection:
    if address.scheme == "https":
        return http.client.HTTPSConnection(address.netloc, timeout=timeout)
    if address.scheme == "http":
        return http.client.HTTPConnection(address.netloc, timeout=timeout)
    raise RedmineError(address.geturl(), "is not an http or https address")


def _count(page: dict[str, object]) -> int:
    total = page.get("total_count", 0)
    return total if isinstance(total, int) else 0


def _number(external_id: str) -> str:
    return urllib.parse.quote(external_id.removeprefix("#"), safe="")


def _name_of(value: object) -> str:
    return str(value.get("name", "")) if isinstance(value, dict) else ""


def _work_model(issue: dict[str, object]) -> dict[str, object]:
    return {
        "external_id": str(issue.get("id", "")),
        "revision": str(issue.get("updated_on", "")),
        "title": issue.get("subject", ""),
        "state": _name_of(issue.get("status")),
        "body": issue.get("description") or "",
        "priority": _name_of(issue.get("priority")),
    }


__all__ = ["RedmineError", "RedmineHttp", "RedmineServer"]
