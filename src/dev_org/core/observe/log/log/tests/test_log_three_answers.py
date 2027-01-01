"""``dev-org log`` tells nothing, unreadable and refused apart (CLI-R8, BOX-R6, issue #6291).

"There is nothing" is a line on stdout with exit 0, "it could not be read"
an error with exit 3, and "you may not read it" an error with exit 4. An
empty answer never stands in for one of the other two.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.core.observe.log import log as log_core
from dev_org.core.observe.log.log import LOG_DIR_ENV

if TYPE_CHECKING:
    from pathlib import Path


def _record(issue: int) -> log_core.LogRecord:
    """One picked event for an issue, so the store is read and not empty."""
    return log_core.make_record(
        "delivery.picked",
        "roykollensvendsen/dev-org",
        {"title": "another", "priority": 1, "reason": "highest_priority"},
        issue=issue,
        text="another",
    )


def test_a_log_with_nothing_for_the_question_says_so_and_exits_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A read store with no matching event prints a line in words on stdout and exits 0."""
    monkeypatch.setenv(LOG_DIR_ENV, str(tmp_path / "log"))
    log_core.FileLogStore(tmp_path / "log").append(_record(1))
    capsys.readouterr()
    assert cli.main(["log", "17"]) == 0
    captured = capsys.readouterr()
    assert "no events for #17 yet" in captured.out
    assert "another" not in captured.out
    assert "error:" not in captured.err


def test_a_store_that_is_down_names_the_store_and_exits_three(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A store that cannot be read gives an error whose why: names the store, and exit 3."""
    place = tmp_path / "log"
    # A folder where the store file should be: the read fails, and not for lack of access.
    (place / log_core.STORE_FILENAME).mkdir(parents=True)
    monkeypatch.setenv(LOG_DIR_ENV, str(place))
    assert cli.main(["log"]) == 3
    captured = capsys.readouterr()
    assert captured.out == ""
    lines = captured.err.splitlines()
    assert lines[0] == "error: the log cannot be read"
    assert lines[1] == "  why:  the log store cannot be read"


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its mode")
def test_a_caller_the_system_refuses_gets_an_error_and_exits_four(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A store this user may not read gives the refused-read error and exit 4, never empty."""
    place = tmp_path / "log"
    log_core.FileLogStore(place).append(_record(1))
    store = place / log_core.STORE_FILENAME
    monkeypatch.setenv(LOG_DIR_ENV, str(place))
    store.chmod(0)
    try:
        code = cli.main(["log"])
    finally:
        store.chmod(0o600)
    captured = capsys.readouterr()
    assert code == 4
    assert captured.out == ""
    lines = captured.err.splitlines()
    assert lines[0] == "error: you may not read the log"
    assert lines[1] == "  why:  file access check: this user may not read the log store"


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its mode")
def test_a_refused_read_with_json_is_one_not_allowed_object(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """With --json the refused read is one error object coded not_allowed, and exit 4."""
    place = tmp_path / "log"
    log_core.FileLogStore(place).append(_record(1))
    store = place / log_core.STORE_FILENAME
    monkeypatch.setenv(LOG_DIR_ENV, str(place))
    store.chmod(0)
    try:
        code = cli.main(["log", "--json"])
    finally:
        store.chmod(0o600)
    captured = capsys.readouterr()
    assert code == 4
    assert captured.out == ""
    assert '"not_allowed"' in captured.err
