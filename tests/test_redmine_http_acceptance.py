"""Acceptance tests that pin each criterion of the Redmine board's real server client (issue #4329).

One test per acceptance criterion, so the delivery report can point at a
test that names exactly what it proves: the REST client meets the board
contract against a local fake server, the address and key come from the
operator's settings with no key ever leaked, and a silent or erroring
server raises the gateway's error with the status within the time bound.
"""

from __future__ import annotations

import logging
import socket
import threading
import time
from http.server import ThreadingHTTPServer
from typing import TYPE_CHECKING

import pytest
from test_redmine_http import PLANTED_KEY, FakeRedmine, _handler

from dev_org import settings
from dev_org.gateway.redmine import RedmineAdapter
from dev_org.gateway.redmine_http import RedmineError, RedmineHttpClient

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture
def redmine() -> Iterator[tuple[FakeRedmine, str]]:
    """A fake Redmine server on this machine, as (store, base url)."""
    fake = FakeRedmine()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _handler(fake))
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield fake, f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def test_criterion_1_the_client_lists_reads_and_updates_against_a_fake_server(redmine):
    """Criterion 1: list, read and update issues over the REST API against a fake server."""
    fake, url = redmine
    fake.seed(1)
    client = RedmineHttpClient(url=url, key=PLANTED_KEY)
    [listed] = client.list_issues()
    assert (listed["external_id"], listed["title"]) == ("1", "Fix the title helper")
    assert client.get_issue("1")["body"] == "Bug report"
    client.update_issue("1", {"state": "In review", "title": "Orders export"})
    updated = client.get_issue("1")
    assert (updated["state"], updated["title"]) == ("In review", "Orders export")


def test_criterion_2_the_address_and_key_come_from_the_settings_and_never_leak(
    redmine, tmp_path, monkeypatch, caplog
):
    """Criterion 2: settings hold address and key; a missing one is named; the key never shows."""
    fake, url = redmine
    caplog.set_level(logging.DEBUG)
    (tmp_path / "config.toml").write_text(f'[redmine]\nurl = "{url}"\n')
    (tmp_path / "keys.env").write_text(f"REDMINE_API_KEY={PLANTED_KEY}\n")
    monkeypatch.setattr(settings, "PROJECT_SETTINGS_FILE", tmp_path / "config.toml")
    monkeypatch.setattr(settings, "KEYS_FILE", tmp_path / "keys.env")
    found = settings.redmine_settings()
    assert (found.url, found.key) == (url, PLANTED_KEY)
    (tmp_path / "keys.env").write_text("")
    missing = settings.redmine_settings()
    assert "REDMINE_API_KEY" in str(missing.reason)
    client = RedmineHttpClient(url=url, key=PLANTED_KEY, timeout=0.3)
    texts = [repr(client)]
    fake.fail_with = 500
    with pytest.raises(RedmineError) as caught:
        client.get_issue("404")
    texts += [str(caught.value), repr(caught.value), caplog.text]
    assert not [text for text in texts if PLANTED_KEY in text]


def test_criterion_2_the_planted_key_never_reaches_a_log_line(redmine, caplog):
    """Criterion 2: a failing and a silent request log nothing that holds the key."""
    fake, url = redmine
    caplog.set_level(logging.DEBUG)
    fake.fail_with = 500
    with pytest.raises(RedmineError):
        RedmineHttpClient(url=url, key=PLANTED_KEY).list_issues()
    fake.fail_with = None
    fake.seed(1)
    fake.delay = 1.0
    with pytest.raises(RedmineError):
        RedmineHttpClient(url=url, key=PLANTED_KEY, timeout=0.2).get_issue("1")
    assert PLANTED_KEY not in caplog.text


def test_a_board_built_from_the_settings_reads_the_server(redmine, tmp_path, monkeypatch):
    """The address and key the settings give are the ones the board reaches the server with."""
    fake, url = redmine
    fake.seed(1)
    (tmp_path / "config.toml").write_text(f'[redmine]\nurl = "{url}"\n')
    (tmp_path / "keys.env").write_text(f"REDMINE_API_KEY={PLANTED_KEY}\n")
    monkeypatch.setattr(settings, "PROJECT_SETTINGS_FILE", tmp_path / "config.toml")
    monkeypatch.setattr(settings, "KEYS_FILE", tmp_path / "keys.env")
    found = settings.redmine_settings()
    board = RedmineAdapter(client=RedmineHttpClient(url=str(found.url), key=str(found.key)))
    [change] = board.fetch_changes()
    assert change["title"] == "Fix the title helper"
    assert PLANTED_KEY not in repr(found)


def test_criterion_3_a_silent_or_erroring_server_raises_the_gateway_error(redmine):
    """Criterion 3: an error answer gives the gateway's error with the status, within the bound."""
    fake, url = redmine
    fake.fail_with = 503
    with pytest.raises(RedmineError, match="503") as caught:
        RedmineHttpClient(url=url, key=PLANTED_KEY).list_issues()
    assert caught.value.status == 503
    fake.fail_with = None
    fake.seed(1)
    fake.delay = 2.0
    started = time.monotonic()
    with pytest.raises(RedmineError, match="did not answer") as silent:
        RedmineHttpClient(url=url, key=PLANTED_KEY, timeout=0.3).get_issue("1")
    assert time.monotonic() - started < 1.5
    assert silent.value.status is None
    fake.delay = 0.0
    fake.raw_answer = b"{}"
    with pytest.raises(RedmineError, match="without a list of issues"):
        RedmineHttpClient(url=url, key=PLANTED_KEY).list_issues()


def test_criterion_3_an_address_where_nothing_listens_raises_at_once():
    """Criterion 3: a server that is not there gives the gateway's error with no status, never a hang."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    started = time.monotonic()
    with pytest.raises(RedmineError, match="did not answer") as caught:
        RedmineHttpClient(url=f"http://127.0.0.1:{port}", key=PLANTED_KEY, timeout=0.5).list_issues()
    assert time.monotonic() - started < 2.0
    assert caught.value.status is None
    assert PLANTED_KEY not in str(caught.value)
