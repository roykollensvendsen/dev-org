"""The Redmine board on a real REST client, against a local fake Redmine (issue #4329).

1. the board contract cases that run on the in-memory store pass on the
   REST client too, against a fake HTTP server on this machine;
2. the address and key come from the operator's settings, a missing one is
   named, and a planted key never shows in an error or a log line;
3. a silent server or an error answer raises ``RedmineError`` with the
   status, within the time bound.
"""

from __future__ import annotations

import contextlib
import json
import logging
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, Any

import pytest

from dev_org import settings
from dev_org.core.adapter_contracts.board import BoardAdapter
from dev_org.gateway.redmine import InMemoryRedmine, RedmineAdapter, RedmineClient
from dev_org.gateway.redmine_http import RedmineError, RedmineHttpClient

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

PLANTED_KEY = "planted-fake-key-7f3a9c"
STATUSES = [{"id": 1, "name": "In progress"}, {"id": 2, "name": "In review"}, {"id": 5, "name": "Done"}]


class FakeRedmine:
    """The parts of Redmine's REST API the client uses, held in memory."""

    def __init__(self) -> None:
        self.issues: dict[int, dict[str, Any]] = {}
        self.keys_seen: list[str | None] = []
        self.fail_with: int | None = None
        self.delay = 0.0
        self.raw_answer: bytes | None = None
        self.drip = 0.0

    def seed(self, issue_id: int, *, state: str = "In progress") -> None:
        status = next(s for s in STATUSES if s["name"] == state)
        self.issues[issue_id] = {
            "id": issue_id,
            "subject": "Fix the title helper",
            "description": "Bug report",
            "status": dict(status),
            "priority": {"id": 4, "name": "Urgent"},
            "updated_on": "2026-12-24T10:00:00Z",
        }

    def answer(self, method: str, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        route, _, query = path.partition("?")
        if route == "/issue_statuses.json":
            return 200, {"issue_statuses": STATUSES}
        if route == "/issues.json":
            return 200, self._page(dict(part.split("=") for part in query.split("&")))
        issue_id = int(route.removeprefix("/issues/").removesuffix(".json"))
        if issue_id not in self.issues:
            return 404, {}
        if method == "PUT":
            self._update(issue_id, body["issue"])
            return 204, {}
        return 200, {"issue": self.issues[issue_id]}

    def _page(self, query: dict[str, str]) -> dict[str, Any]:
        offset, limit = int(query["offset"]), int(query["limit"])
        issues = list(self.issues.values())
        return {"issues": issues[offset : offset + limit], "total_count": len(issues)}

    def _update(self, issue_id: int, fields: dict[str, Any]) -> None:
        issue = self.issues[issue_id]
        issue.update({name: fields[name] for name in ("subject", "description") if name in fields})
        if "status_id" in fields:
            issue["status"] = next(dict(s) for s in STATUSES if s["id"] == fields["status_id"])


def _handler(fake: FakeRedmine) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def _serve(self) -> None:
            fake.keys_seen.append(self.headers.get("X-Redmine-API-Key"))
            time.sleep(fake.delay)
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length)) if length else {}
            status, answer = (
                (fake.fail_with, {}) if fake.fail_with else fake.answer(self.command, self.path, body)
            )
            data = json.dumps(answer).encode() if status != 204 else b""
            data = fake.raw_answer if fake.raw_answer is not None else data
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self._send(data)

        def _send(self, data: bytes) -> None:
            if not fake.drip:
                self.wfile.write(data)
                return
            with contextlib.suppress(OSError):
                for byte in data:
                    self.wfile.write(bytes([byte]))
                    time.sleep(fake.drip)

        def do_GET(self) -> None:
            self._serve()

        def do_PUT(self) -> None:
            self._serve()

        def log_message(self, *_args: object) -> None:
            return

    return Handler


@pytest.fixture
def server() -> Iterator[tuple[FakeRedmine, str]]:
    fake = FakeRedmine()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _handler(fake))
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield fake, f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def _in_memory(_server: tuple[FakeRedmine, str]) -> tuple[RedmineAdapter, Callable[[], dict[str, object]]]:
    client = InMemoryRedmine()
    client.issues["1"] = {
        "external_id": "1",
        "revision": "3",
        "title": "Fix the title helper",
        "state": "In progress",
        "body": "Bug report",
    }
    return RedmineAdapter(client=client), lambda: client.issues["1"]


def _over_http(server: tuple[FakeRedmine, str]) -> tuple[RedmineAdapter, Callable[[], dict[str, object]]]:
    fake, url = server
    fake.seed(1)
    client = RedmineHttpClient(url=url, key=PLANTED_KEY, timeout=2)
    return RedmineAdapter(client=client), lambda: client.get_issue("1")


BOTH = pytest.mark.parametrize("make", [_in_memory, _over_http], ids=["in-memory", "rest"])


# 1. The board contract, on the in-memory store and over REST ------------


def test_the_rest_client_is_a_redmine_client():
    """Criterion 1: the REST client is a ``RedmineClient`` the adapter accepts."""
    assert isinstance(RedmineHttpClient(url="https://r.example", key=PLANTED_KEY), RedmineClient)


@BOTH
def test_the_board_contract_passes_on_both_redmine_clients(make, server):
    adapter, stored = make(server)
    assert isinstance(adapter, BoardAdapter)
    [change] = adapter.fetch_changes()
    assert change["external_id"] == "1"
    assert change["title"] == "Fix the title helper"
    assert change["state"] == "In progress"
    assert adapter.read_issue("1")["body"] == "Bug report"
    adapter.update_issue("1", {"state": "In review", "title": "Orders export", "not-owned": "x"})
    assert stored()["state"] == "In review"
    assert stored()["title"] == "Orders export"
    assert "not-owned" not in stored()


def test_a_done_issue_is_left_out_of_the_changes_over_rest(server):
    fake, url = server
    fake.seed(1)
    fake.seed(2, state="Done")
    adapter = RedmineAdapter(client=RedmineHttpClient(url=url, key=PLANTED_KEY))
    assert [c["external_id"] for c in adapter.fetch_changes()] == ["1"]
    assert len(adapter.client.list_issues()) == 2


def test_the_rest_client_reads_every_page(server, monkeypatch):
    fake, url = server
    for issue_id in range(1, 6):
        fake.seed(issue_id)
    monkeypatch.setattr("dev_org.gateway.redmine_http.PAGE_SIZE", 2)
    issues = RedmineHttpClient(url=url, key=PLANTED_KEY).list_issues()
    assert [i["external_id"] for i in issues] == ["1", "2", "3", "4", "5"]


def test_the_rest_client_sends_the_key_in_the_header(server):
    fake, url = server
    fake.seed(1)
    RedmineHttpClient(url=url, key=PLANTED_KEY).get_issue("1")
    assert fake.keys_seen == [PLANTED_KEY]


# 2. Address and key from the settings; the key never leaks ---------------


def _settings_folder(tmp_path: Path, monkeypatch, *, toml: str, keys: str) -> None:
    (tmp_path / "config.toml").write_text(toml)
    (tmp_path / "keys.env").write_text(keys)
    monkeypatch.setattr(settings, "PROJECT_SETTINGS_FILE", tmp_path / "config.toml")
    monkeypatch.setattr(settings, "KEYS_FILE", tmp_path / "keys.env")


def test_the_address_and_key_come_from_the_operators_settings(tmp_path, monkeypatch):
    toml = '[redmine]\nurl = "https://redmine.example"\n'
    _settings_folder(tmp_path, monkeypatch, toml=toml, keys=f"REDMINE_API_KEY={PLANTED_KEY}\n")
    found = settings.redmine_settings()
    assert (found.url, found.key, found.reason) == ("https://redmine.example", PLANTED_KEY, None)
    assert PLANTED_KEY not in repr(found)


def test_a_missing_key_or_address_names_the_setting(tmp_path, monkeypatch):
    _settings_folder(tmp_path, monkeypatch, toml='[redmine]\nurl = "https://r.example"\n', keys="")
    assert "REDMINE_API_KEY" in str(settings.redmine_settings().reason)
    _settings_folder(tmp_path, monkeypatch, toml="", keys=f"REDMINE_API_KEY={PLANTED_KEY}\n")
    assert "[redmine] url" in str(settings.redmine_settings().reason)


def test_a_planted_key_never_shows_in_an_error_or_a_log_line(server, caplog):
    fake, url = server
    client = RedmineHttpClient(url=url, key=PLANTED_KEY, timeout=0.3)
    texts = [repr(client)]
    caplog.set_level(logging.DEBUG)
    for fail_with, delay in ((None, 0.0), (500, 0.0), (None, 1.0)):
        fake.fail_with, fake.delay = fail_with, delay
        with pytest.raises(RedmineError) as caught:
            client.get_issue("404")
        texts += [str(caught.value), repr(caught.value), repr(caught.value.__cause__)]
    texts += [record.getMessage() for record in caplog.records]
    assert not [text for text in texts if PLANTED_KEY in text]


# 3. A silent server or an error answer ------------------------------------


def test_an_error_answer_raises_the_gateway_error_with_the_status(server):
    fake, url = server
    fake.fail_with = 503
    with pytest.raises(RedmineError, match="503") as caught:
        RedmineHttpClient(url=url, key=PLANTED_KEY).list_issues()
    assert caught.value.status == 503


def test_a_silent_server_raises_within_the_time_bound(server):
    fake, url = server
    fake.seed(1)
    fake.delay = 2.0
    started = time.monotonic()
    with pytest.raises(RedmineError, match="did not answer") as caught:
        RedmineHttpClient(url=url, key=PLANTED_KEY, timeout=0.3).get_issue("1")
    assert time.monotonic() - started < 1.5
    assert caught.value.status is None


def test_an_answer_that_is_not_json_raises_the_gateway_error(server):
    fake, url = server
    fake.seed(1)
    fake.raw_answer = b"<html>Bad gateway page from a proxy</html>"
    with pytest.raises(RedmineError, match="not a JSON object") as caught:
        RedmineHttpClient(url=url, key=PLANTED_KEY).get_issue("1")
    assert caught.value.status == 200


def test_an_error_answer_to_an_update_raises_with_the_status(server):
    fake, url = server
    fake.seed(1)
    client = RedmineHttpClient(url=url, key=PLANTED_KEY)
    fake.fail_with = 422
    with pytest.raises(RedmineError, match="422") as caught:
        client.update_issue("1", {"title": "Orders export"})
    assert caught.value.status == 422


def test_a_state_the_server_does_not_know_raises_the_gateway_error(server):
    fake, url = server
    fake.seed(1)
    with pytest.raises(RedmineError, match="no status called 'Shipped'"):
        RedmineHttpClient(url=url, key=PLANTED_KEY).update_issue("1", {"state": "Shipped"})
    assert fake.issues[1]["status"]["name"] == "In progress"


def test_an_address_that_is_not_http_is_refused():
    with pytest.raises(RedmineError, match="not an http"):
        RedmineHttpClient(url="file:///etc/passwd", key=PLANTED_KEY)


@pytest.mark.parametrize("port", ["abc", "99999"])
def test_an_address_with_a_bad_port_is_refused(port):
    with pytest.raises(RedmineError, match="not an http"):
        RedmineHttpClient(url=f"https://redmine.example:{port}", key=PLANTED_KEY)


@pytest.mark.parametrize("odd", ["\n", "\x07", "\u201d"])
def test_a_key_a_header_cannot_carry_is_refused_without_showing_it(odd):
    with pytest.raises(RedmineError, match="key") as caught:
        RedmineHttpClient(url="https://redmine.example", key=f"{PLANTED_KEY}{odd}x")
    assert PLANTED_KEY not in "".join(traceback.format_exception(caught.value))


def test_a_server_that_answers_one_byte_at_a_time_is_given_up_within_the_bound(server):
    fake, url = server
    fake.seed(1)
    fake.drip = 0.05
    started = time.monotonic()
    with pytest.raises(RedmineError, match="did not answer"):
        RedmineHttpClient(url=url, key=PLANTED_KEY, timeout=0.3).get_issue("1")
    assert time.monotonic() - started < 1.5


def test_a_redirected_update_is_an_error_and_not_a_silent_success(server):
    fake, url = server
    fake.seed(1)
    fake.fail_with, fake.raw_answer = 302, b""
    with pytest.raises(RedmineError, match="302") as caught:
        RedmineHttpClient(url=url, key=PLANTED_KEY).update_issue("1", {"title": "Orders export"})
    assert caught.value.status == 302


def test_an_empty_answer_to_a_read_raises_the_gateway_error(server):
    fake, url = server
    fake.seed(1)
    fake.raw_answer = b""
    with pytest.raises(RedmineError, match="not a JSON object"):
        RedmineHttpClient(url=url, key=PLANTED_KEY).get_issue("1")


@pytest.mark.parametrize("answer", [b"{}", b'{"issue": null}', b'{"issue": {"subject": "No id"}}'])
def test_an_answer_without_the_issue_raises_the_gateway_error(server, answer):
    fake, url = server
    fake.seed(1)
    fake.raw_answer = answer
    with pytest.raises(RedmineError, match="no id") as caught:
        RedmineHttpClient(url=url, key=PLANTED_KEY).get_issue("1")
    assert caught.value.status == 200


@pytest.mark.parametrize("answer", [b"{}", b'{"issues": null}'])
def test_an_answer_without_a_list_of_issues_is_not_an_empty_board(server, answer):
    fake, url = server
    fake.raw_answer = answer
    with pytest.raises(RedmineError, match="without a list of issues") as caught:
        RedmineHttpClient(url=url, key=PLANTED_KEY).list_issues()
    assert caught.value.status == 200
