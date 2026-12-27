"""A GitHub answer cut short is read again, and never escapes as a raw error.

On 27 December the loop's merge pass failed on
``IncompleteRead(575116 bytes read, 61479 more expected)``: GitHub dropped the
connection before a long answer was whole, the client let the raw
``http.client`` error out, and the guards of the callers (which catch
``RuntimeError`` and ``OSError``) did not know it.
"""

from __future__ import annotations

import http.client
import io
import json
from typing import TYPE_CHECKING, Any, Self

import pytest

from dev_org.gateway.github import client as client_module
from dev_org.gateway.github.client import GitHubClient

if TYPE_CHECKING:
    import urllib.request


class _Answer(io.BytesIO):
    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


class _Cut:
    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def read(self) -> bytes:
        raise http.client.IncompleteRead(b"x" * 575116, 61479)


def _github(monkeypatch: pytest.MonkeyPatch, cuts: int) -> list[str]:
    """Answer the first ``cuts`` calls cut short, then whole; return each call's method."""
    calls: list[str] = []

    def urlopen(req: urllib.request.Request, **_options: object) -> Any:
        calls.append(req.get_method())
        if len(calls) <= cuts:
            return _Cut()
        return _Answer(json.dumps([{"number": 1}]).encode())

    monkeypatch.setattr(client_module.urllib.request, "urlopen", urlopen)
    return calls


def _client() -> GitHubClient:
    return GitHubClient(app_id=1, private_key_path="/nonexistent", repo="o/r")


def _req(method: str, path: str, body: object = None) -> urllib.request.Request:
    return _client()._request(method, path, headers={}, body=body)  # noqa: SLF001 - the request the client sends


def _send(req: urllib.request.Request) -> Any:
    return _client()._call_raw(req)  # noqa: SLF001 - the one call under test


def test_a_read_cut_short_once_is_read_again(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _github(monkeypatch, cuts=1)
    assert _send(_req("GET", "/repos/o/r/issues")) == [{"number": 1}]
    assert calls == ["GET", "GET"]


def test_a_graphql_query_cut_short_is_read_again(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _github(monkeypatch, cuts=1)
    req = _req("POST", "/graphql", {"query": "query { viewer { login } }"})
    assert _send(req) == [{"number": 1}]
    assert len(calls) == 2


def test_a_write_cut_short_is_not_sent_again(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _github(monkeypatch, cuts=1)
    with pytest.raises(RuntimeError, match="cut short"):
        _send(_req("POST", "/repos/o/r/issues/1/labels", {"labels": ["x"]}))
    assert calls == ["POST"]


def test_a_graphql_mutation_cut_short_is_not_sent_again(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _github(monkeypatch, cuts=1)
    with pytest.raises(RuntimeError, match="cut short"):
        _send(_req("POST", "/graphql", {"query": "mutation { x }"}))
    assert len(calls) == 1


def test_an_answer_always_cut_short_is_a_runtime_error(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _github(monkeypatch, cuts=99)
    with pytest.raises(RuntimeError, match="IncompleteRead"):
        _send(_req("GET", "/repos/o/r/issues"))
    assert len(calls) == client_module.READ_TRIES
