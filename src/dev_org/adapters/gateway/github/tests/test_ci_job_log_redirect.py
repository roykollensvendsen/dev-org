"""A job's log is downloaded although GitHub redirects it to blob storage (issue #4195).

GitHub answers a job-log request with a redirect to another host. urllib
forwarded the GitHub token there, the storage refused it, and the log came
back empty, so no hand-back named its failing test. Two local servers stand
in: one redirects like GitHub, the other refuses any request with a token.
"""

from __future__ import annotations

import http.server
import logging
import threading
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.adapters.gateway.github import ci
from dev_org.adapters.gateway.github.ci import GitHubCiMixin
from dev_org.core.merge.ci import ci_handback
from dev_org.core.merge.ci.ci_handback import CiHandback
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    from collections.abc import Iterator

_LOG = (Path(__file__).parent / "fixtures" / "ci_job_log_run_51772332503_checks_3_14_2.txt").read_text(
    encoding="utf-8"
)
_TEST = "tests/test_architecture_diagram.py::test_the_committed_layer_diagram_matches_the_code_and_is_linked"


class _Storage(http.server.BaseHTTPRequestHandler):
    """Blob storage: refuses a bearer token, as Azure does for a signed link."""

    def do_GET(self) -> None:
        refused = self.headers.get("Authorization") is not None
        body = b"token not allowed" if refused else _LOG.encode()
        self.send_response(403 if refused else 200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: Any) -> None:
        del args


def _serve(handler: type[http.server.BaseHTTPRequestHandler]) -> http.server.HTTPServer:
    server = http.server.HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def github() -> Iterator[str]:
    """A GitHub stand-in whose job-log path redirects to the storage server; yields its host."""
    storage = _serve(_Storage)
    target = f"http://127.0.0.1:{storage.server_address[1]}/blob"

    class _Api(_Storage):
        def do_GET(self) -> None:
            self.send_response(302)
            self.send_header("Location", target)
            self.send_header("Content-Length", "0")
            self.end_headers()

    api = _serve(_Api)
    yield f"127.0.0.1:{api.server_address[1]}"
    api.shutdown()
    storage.shutdown()


class _Adapter(GitHubCiMixin):
    repo = "o/r"

    def __init__(self, host: str) -> None:
        self.host = host

    def installation_token(self) -> str:
        return "ghs_test"

    def _request(
        self, method: str, path: str, *, headers: dict[str, str], **_: Any
    ) -> urllib.request.Request:
        req = urllib.request.Request(f"http://{self.host}{path}", method=method)
        for key, value in headers.items():
            req.add_header(key, value)
        return req


class _Pr4178(_Adapter):
    """PR #4178's failed test group, with its log downloaded over the redirect."""

    def _api(self, method: str, path: str, *, body: dict[str, Any] | None = None) -> dict[str, Any]:
        del method, body
        if path.endswith("/pulls/4178"):
            return {"head": {"sha": "abc"}}
        if "/check-runs" in path:
            return {"check_runs": [{"id": 2, "name": "checks (3.14, 2)", "conclusion": "failure"}]}
        return {"id": 160071494075, "run_id": 51772332503, "run_attempt": 2, "steps": []}

    def _required_check_names(self) -> frozenset[str]:
        return frozenset()


def test_run_51772332503_hand_back_names_the_test_through_the_redirect(github: str) -> None:
    """The hand-back built from the downloaded log carries the diagram test in ``tests``."""
    jobs = _Pr4178(github).failed_check_jobs(pr="4178")
    red = ci_handback.red_run(pr="4178", head_sha="abc", jobs=jobs, in_progress=False)
    assert red is not None
    events: list[dict[str, object]] = []
    step = CiHandback(
        source=lambda _issue: red,
        give_up=lambda _red: None,
        rerun=lambda _red: None,
        emit=lambda _event, payload: events.append(payload),
    )
    assert step(BoardIssue(external_id="GH-4109", title="a delivery", has_open_pr=True)) is not None
    assert events
    assert all(payload["tests"] == [_TEST] for payload in events)


def test_a_redirected_job_log_arrives_with_its_failed_test(github: str) -> None:
    """The log behind GitHub's redirect arrives, ending as the saved log ends and naming the test."""
    (job,) = _Pr4178(github).failed_check_jobs(pr="4178")
    log = str(job["log"])
    assert log.endswith(_LOG[-16_000:])
    assert _TEST in log


def test_a_refused_log_download_is_logged_with_its_status(
    github: str, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A log storage refuses is no longer dropped silently: the warning names the job and status."""
    monkeypatch.setattr(ci, "_NoAuthAcrossHosts", urllib.request.HTTPRedirectHandler)
    with caplog.at_level(logging.WARNING, logger=ci.__name__):
        (job,) = _Pr4178(github).failed_check_jobs(pr="4178")
    assert job["log"] == ""
    assert "ci.log_unavailable job=160071494075 status=403" in caplog.text
