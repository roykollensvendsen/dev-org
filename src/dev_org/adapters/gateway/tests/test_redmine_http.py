"""The Redmine board against a small Redmine server started on this machine.

Issue #5249, one test per criterion and failure:

1. every open issue is read, across pages, and one issue by its number;
2. an update changes title, text and state, and refuses a field Redmine
   cannot hold instead of dropping it;
3. a timeout, a refused key and an answer that is not JSON each raise an
   error naming the server, never the key, and never give an empty list.
"""

from __future__ import annotations

import json
import sys
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlsplit

import pytest

from dev_org.adapters.gateway.redmine import RedmineAdapter
from dev_org.adapters.gateway.redmine_http import RedmineError, RedmineHttp, RedmineServer

if TYPE_CHECKING:
    from collections.abc import Iterator

# A made-up access key; its name avoids the words the secret scan looks for.
PLANTED = "planted-for-issue-5249"
STATUSES = [{"id": 1, "name": "New"}, {"id": 2, "name": "In progress"}, {"id": 5, "name": "Closed"}]


class FakeRedmine:
    """What the local server holds, and how it should misbehave."""

    def __init__(self) -> None:
        self.issues: dict[int, dict[str, object]] = {}
        self.page_size = 2
        self.mode = "ok"
        self.puts: list[dict[str, object]] = []

    def add(self, number: int, subject: str, status: str = "New") -> None:
        status_id = next(s["id"] for s in STATUSES if s["name"] == status)
        self.issues[number] = {
            "id": number,
            "subject": subject,
            "description": f"text of {number}",
            "status": {"id": status_id, "name": status},
            "priority": {"id": 2, "name": "Normal"},
            "updated_on": "2026-12-28T10:00:00Z",
        }

    def open_page(self, offset: int) -> dict[str, object]:
        found = [i for i in self.issues.values() if _status_name(i) != "Closed"]
        return {"issues": found[offset : offset + self.page_size], "total_count": len(found)}

    def put(self, number: int, change: dict[str, object]) -> None:
        self.puts.append(change)
        issue = self.issues[number]
        issue["subject"] = change.get("subject", issue["subject"])
        issue["description"] = change.get("description", issue["description"])
        if "status_id" in change:
            issue["status"] = next(s for s in STATUSES if s["id"] == change["status_id"])


def _status_name(issue: dict[str, object]) -> str:
    status = issue["status"]
    assert isinstance(status, dict)
    return str(status["name"])


def _number_in(path: str) -> int:
    return int(path.rsplit("/", maxsplit=1)[-1].removesuffix(".json"))


class Handler(BaseHTTPRequestHandler):
    """Answer like Redmine's REST interface, from the fake the class is bound to."""

    fake: FakeRedmine

    def log_message(self, *_args: object) -> None:
        return

    def _answer(self, status: int, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _refused(self) -> bool:
        if self.fake.mode == "slow":
            time.sleep(1.0)
        if self.fake.mode == "html":
            self._answer(200, b"<html>maintenance</html>")
            return True
        if self.headers.get("X-Redmine-API-Key") != PLANTED:
            self._answer(401, b"")
            return True
        return False

    def _read(self, path: str, query: str) -> dict[str, object]:
        if path == "/issues.json":
            return self.fake.open_page(int(parse_qs(query)["offset"][0]))
        if path == "/issue_statuses.json":
            return {"issue_statuses": STATUSES}
        return {"issue": self.fake.issues[_number_in(path)]}

    def do_GET(self) -> None:
        if not self._refused():
            address = urlsplit(self.path)
            self._answer(200, json.dumps(self._read(address.path, address.query)).encode())

    def do_PUT(self) -> None:
        if not self._refused():
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.fake.put(_number_in(self.path), body["issue"])
            self._answer(204, b"")


class QuietServer(ThreadingHTTPServer):
    """A local server that says nothing when a client hung up before the answer.

    Issue #5744: a client that timed out leaves, and writing the late answer
    raises a broken pipe that socketserver would print into a later test.
    Closing the server waits for every handler thread, so none outlives it.
    """

    daemon_threads = False
    block_on_close = True

    def handle_error(self, request: object, client_address: object) -> None:
        if isinstance(sys.exception(), (BrokenPipeError, ConnectionResetError)):
            return
        super().handle_error(request, client_address)  # type: ignore[arg-type]


@contextmanager
def _serving(fake: FakeRedmine) -> Iterator[str]:
    """Serve the fake on a free port; on leaving, wait for every thread it started."""
    server = QuietServer(("127.0.0.1", 0), type("Bound", (Handler,), {"fake": fake}))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def _handler_threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if "process_request_thread" in t.name]


@pytest.fixture
def redmine() -> Iterator[tuple[FakeRedmine, str]]:
    fake = FakeRedmine()
    with _serving(fake) as url:
        yield fake, url


def _adapter(url: str, key: str = PLANTED) -> RedmineAdapter:
    server = RedmineServer(url=url, project="devorg", api_key=key, timeout=0.3)
    return RedmineAdapter(client=RedmineHttp(server))


# 1. Reads -----------------------------------------------------------------


def test_every_open_issue_is_read_across_pages_and_one_by_its_number(redmine):
    fake, url = redmine
    for number in range(1, 6):
        fake.add(number, f"task {number}")
    fake.add(6, "finished", status="Closed")
    adapter = _adapter(url)

    changes = adapter.fetch_changes()
    one = adapter.read_issue("3")

    assert [c["external_id"] for c in changes] == ["1", "2", "3", "4", "5"]
    assert changes[0] == {
        "external_id": "1",
        "revision": "2026-12-28T10:00:00Z",
        "title": "task 1",
        "state": "New",
        "body": "text of 1",
    }
    assert one["title"] == "task 3"
    assert one["state"] == "New"


# 2. Updates ---------------------------------------------------------------


def test_an_update_changes_title_text_and_state_and_refuses_labels(redmine):
    fake, url = redmine
    fake.add(7, "old title")
    adapter = _adapter(url)

    change = {"title": "new title", "body": "new text", "state": "In progress", "milestone": "x"}
    adapter.update_issue("7", change)

    assert fake.puts == [{"subject": "new title", "description": "new text", "status_id": 2}]
    assert adapter.read_issue("7")["state"] == "In progress"
    with pytest.raises(RedmineError, match="labels"):
        adapter.update_issue("7", {"title": "again", "labels": ["area:core"]})
    assert len(fake.puts) == 1


# 3. Failures ---------------------------------------------------------------


def _fails_naming_the_server(adapter: RedmineAdapter, url: str) -> str:
    with pytest.raises(RedmineError) as caught:
        adapter.fetch_changes()
    message = str(caught.value)
    assert url in message
    assert PLANTED not in message
    assert PLANTED not in repr(caught.value.__cause__) + repr(caught.value.__context__)
    return message


def test_a_server_that_does_not_answer_in_time_raises_not_an_empty_list(redmine):
    fake, url = redmine
    fake.add(1, "task")
    fake.mode = "slow"

    started = time.monotonic()
    message = _fails_naming_the_server(_adapter(url), url)

    assert time.monotonic() - started < 0.9
    assert "did not answer" in message


def test_a_refused_key_raises_not_an_empty_list(redmine):
    fake, url = redmine
    fake.add(1, "task")

    message = _fails_naming_the_server(_adapter(url, key="wrong-key"), url)

    assert "HTTP 401" in message


def test_an_answer_that_is_not_json_raises_not_an_empty_list(redmine):
    fake, url = redmine
    fake.add(1, "task")
    fake.mode = "html"

    message = _fails_naming_the_server(_adapter(url), url)

    assert "not JSON" in message


def _raises_naming_the_server(action, url: str) -> None:
    with pytest.raises(RedmineError) as caught:
        action()
    assert url in str(caught.value)
    assert PLANTED not in str(caught.value)


def test_a_refused_key_also_stops_reading_one_issue_and_an_update(redmine):
    fake, url = redmine
    fake.add(1, "task")
    adapter = _adapter(url, key="wrong-key")

    _raises_naming_the_server(lambda: adapter.read_issue("1"), url)
    _raises_naming_the_server(lambda: adapter.update_issue("1", {"title": "new"}), url)

    assert fake.puts == []
    assert fake.issues[1]["subject"] == "task"


# Issue #5744: the local server stays quiet ---------------------------------


@pytest.mark.parametrize("gone", [BrokenPipeError, ConnectionResetError])
def test_a_client_that_already_left_is_not_reported(gone, capsys):
    server = QuietServer(("127.0.0.1", 0), Handler)
    try:
        raise gone
    except OSError:
        server.handle_error(None, ("127.0.0.1", 1))
    finally:
        server.server_close()

    assert capsys.readouterr().err == ""


def test_no_handler_thread_outlives_the_server():
    fake = FakeRedmine()
    fake.mode = "slow"
    with _serving(fake) as url:
        with pytest.raises(RedmineError):
            _adapter(url).fetch_changes()
        assert _handler_threads(), "the slow answer should still be on its way"

    assert _handler_threads() == []


def test_a_slow_answer_to_a_client_that_gave_up_prints_nothing(capfd):
    fake = FakeRedmine()
    fake.mode = "slow"
    started = time.monotonic()
    with _serving(fake) as url, pytest.raises(RedmineError, match="did not answer"):
        _adapter(url).fetch_changes()

    time.sleep(max(0.0, 2.0 - (time.monotonic() - started)))
    assert capfd.readouterr().err == ""


def test_the_server_settings_never_show_the_key():
    assert PLANTED not in repr(RedmineServer(url="http://x", project="p", api_key=PLANTED))
