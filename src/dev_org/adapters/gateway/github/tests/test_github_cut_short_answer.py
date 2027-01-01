"""An answer GitHub cuts short is read again for a read, never for a write (issue #4935).

On 27 December the merge pass failed on ``IncompleteRead``: GitHub dropped the
connection in the middle of a long answer, and the raw ``http.client`` error got
past every caller's guard, which catch ``RuntimeError`` and ``OSError``.
"""

from __future__ import annotations

import http.client
import io
import json
import urllib.request
from typing import Any

import pytest

from dev_org.adapters.gateway.github.client import GitHubClient
from dev_org.adapters.gateway.github.cut_short import READ_TRIES


class _Answer(io.BytesIO):
    """A urlopen answer usable as a context manager."""


class _FlakyGitHub:
    """Stands in for ``urlopen``: cuts the first ``short`` answers short."""

    def __init__(self, short: int) -> None:
        self.short = short
        self.sent: list[urllib.request.Request] = []

    def __call__(self, req: urllib.request.Request, **_options: object) -> Any:
        self.sent.append(req)
        if len(self.sent) <= self.short:
            raise http.client.IncompleteRead(b"x" * 10, 5)
        return _Answer(json.dumps({"ok": True}).encode())


class _Probe(GitHubClient):
    """The client, with one way to send a bare call without a token."""

    def send(self, method: str, path: str, body: Any = None) -> Any:
        return self._call_raw(self._request(method, path, headers={}, body=body))


def _send(method: str, path: str, body: Any = None) -> Any:
    client = _Probe(app_id=1, private_key_path="/nonexistent/key.pem", repo="o/r")
    return client.send(method, path, body)


@pytest.fixture
def flaky(monkeypatch: pytest.MonkeyPatch) -> Any:
    def install(short: int) -> _FlakyGitHub:
        github = _FlakyGitHub(short)
        monkeypatch.setattr(urllib.request, "urlopen", github)
        return github

    return install


def test_a_get_cut_short_is_read_again(flaky: Any) -> None:
    github = flaky(READ_TRIES - 1)
    assert _send("GET", "/repos/o/r/pulls") == {"ok": True}
    assert len(github.sent) == READ_TRIES


def test_a_graphql_query_cut_short_is_read_again(flaky: Any) -> None:
    github = flaky(1)
    body = {"query": "query($n: Int!) { viewer { login } }", "variables": {}}
    assert _send("POST", "/graphql", body) == {"ok": True}
    assert len(github.sent) == 2


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/repos/o/r/issues", {"title": "t"}),
        ("PATCH", "/repos/o/r/issues/1", {"state": "closed"}),
        ("DELETE", "/repos/o/r/git/refs/heads/b", None),
        ("POST", "/graphql", {"query": "mutation($id: ID!) { x(id: $id) { id } }"}),
    ],
)
def test_a_write_cut_short_is_never_sent_again(flaky: Any, method: str, path: str, body: Any) -> None:
    github = flaky(1)
    with pytest.raises(RuntimeError, match="cut short"):
        _send(method, path, body)
    assert len(github.sent) == 1


def test_a_read_that_stays_short_is_a_runtime_error_naming_the_call(flaky: Any) -> None:
    github = flaky(READ_TRIES + 5)
    with pytest.raises(RuntimeError, match=r"GET https://api\.github\.com/repos/o/r/pulls"):
        _send("GET", "/repos/o/r/pulls")
    assert len(github.sent) == READ_TRIES
