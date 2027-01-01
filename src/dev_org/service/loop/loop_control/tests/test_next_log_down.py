"""``dev-org next`` names a log it cannot read and still answers from the board (issue #5878).

The board is read through the same seam as the real command; the durable
log is the one ``next`` opens, made to fail as an unreachable PostgreSQL
does. CLI-R18 asks ``next`` to open as ``status`` does then, mark the
check only the log can answer as unknown, and exit 3.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from dev_org import cli
from dev_org.entries.cli import cli_view, durable_store
from dev_org.entries.commands import next as next_module
from dev_org.model.board.board import BoardIssue
from dev_org.service.board.stored_board_wiring import BoardRead
from dev_org.service.loop import loop_control

_NOW = datetime(2026, 12, 2, 9, 31, tzinfo=UTC)


def _issue(number: str, *labels: str) -> BoardIssue:
    """An open issue with a file of its own."""
    return BoardIssue(
        external_id=number,
        title=f"Task {number}",
        labels=frozenset(labels),
        body=f"## Expected files\n\n- src/shop/part_{number}.py\n",
    )


def _no_log(**_: object) -> None:
    """The durable log refuses the connection, as a stopped PostgreSQL does."""
    raise OSError


class _EmptyLog:
    """A durable log that answers and holds no delivery."""

    def all_tasks(self) -> list[object]:
        """No task in the log."""
        return []

    def attempts_for_task(self, _task: str) -> list[object]:
        """No attempt in the log."""
        return []


@pytest.fixture(autouse=True)
def board(monkeypatch: pytest.MonkeyPatch) -> None:
    """A readable board with one ready issue, a running loop and a UTC clock."""
    monkeypatch.setenv("TZ", "UTC")
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.setenv("COLUMNS", "80")
    time.tzset()
    monkeypatch.setattr(loop_control, "STOP_MARKER", SimpleNamespace(exists=lambda: False))
    monkeypatch.setattr(next_module, "_now", lambda: _NOW)
    monkeypatch.setattr(next_module, "_board", lambda _repo: BoardRead([_issue("17", "ready", "prio:2")]))


def _run(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], log: object
) -> tuple[int, list[str]]:
    """The exit code and the printed lines of ``dev-org next`` against one log."""
    monkeypatch.setattr(durable_store, "open_store", log)
    code = cli.main(["next", "--repo", "acme/shop"])
    return code, capsys.readouterr().out.splitlines()


def test_a_lost_log_opens_with_the_status_banner_and_still_names_the_pick(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Line 1 carries the alarm, the log's header and banner follow, and the pick is named."""
    _code, lines = _run(monkeypatch, capsys, _no_log)

    assert lines[0] == "LOG DOWN: next is #17"
    assert lines[1:4] == [
        "acme/shop, read 09:31 UTC",
        "log unreachable since 09:31:",
        "the durable log cannot be read",
    ]
    assert lines[4] == cli_view.degraded_log_banner(note="")[0]
    assert any(line.endswith("#17 Task 17") for line in lines)


def test_the_overlap_check_reads_unknown_since_when_the_log_is_lost(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The check only the log can answer says so, rather than passing silently."""
    _code, lines = _run(monkeypatch, capsys, _no_log)

    assert "  overlap with a running delivery: unknown since 09:31" in lines


def test_next_exits_3_with_the_log_lost_and_0_when_every_source_answers(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Exit 3 marks the partial answer of CLI-R18; a full answer exits 0 with no alarm."""
    lost_code, _lost = _run(monkeypatch, capsys, _no_log)
    code, lines = _run(monkeypatch, capsys, lambda **_: _EmptyLog())

    assert lost_code == 3
    assert code == 0
    assert lines[0] == "next is #17"
    assert not any("unknown" in line for line in lines)
