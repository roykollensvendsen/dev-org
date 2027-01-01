"""The log keeps the why and next lines of the deliver command's own refusals (LOG-R28, issue #6235).

``dev-org deliver <issue>`` checks the board before anything starts (DEL-R33).
These tests refuse an issue each way those checks do, and read the same words
back from the log store and from ``dev-org log``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.core.observe.views.views import log_view
from dev_org.entries.cli.cli_shell import wrong_state
from dev_org.entries.commands.deliver import deliver_guard
from dev_org.service.hosts import board_wiring
from dev_org.service.journal.sinks import records
from dev_org.service.journal.sinks.records import log_store

if TYPE_CHECKING:
    from pathlib import Path


@dataclass(frozen=True)
class _Issue:
    external_id: str


@pytest.fixture(autouse=True)
def _own_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test reads and writes a log of its own, with no database beside it."""
    monkeypatch.setenv("DEVORG_LOG_DIR", str(tmp_path / "log"))
    monkeypatch.setattr(records, "durable_event_sink", lambda: None)


def _board(monkeypatch: pytest.MonkeyPatch, issues: list[_Issue], reasons: list[str]) -> None:
    monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda _repo: issues)
    monkeypatch.setattr(deliver_guard, "wait_reasons", lambda _target, **_peers: reasons)


def _printed(err: str) -> dict[str, str]:
    """The ``why:`` and ``next:`` words ``deliver`` printed on stderr."""
    lines = [line.strip() for line in err.splitlines()]
    return {
        label: line.removeprefix(f"{label}:").strip()
        for line in lines
        for label in ("why", "next")
        if line.startswith(f"{label}:")
    }


@pytest.mark.parametrize(
    ("issues", "reasons"),
    [
        pytest.param([], [], id="not-on-the-board"),
        pytest.param([_Issue("7")], ["it depends on #12, which is still open"], id="not-ready"),
    ],
)
def test_each_guard_refusal_is_logged_with_the_words_deliver_printed(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    issues: list[_Issue],
    reasons: list[str],
) -> None:
    """Criterion 1: the refused record holds the why and next that deliver printed."""
    _board(monkeypatch, issues, reasons)
    assert cli.main(["deliver", "7"]) == 1
    printed = _printed(capsys.readouterr().err)
    assert set(printed) == {"why", "next"}
    (kept,) = log_store().read_all()
    assert (kept.event_type, kept.issue) == ("delivery.refused", 7)
    assert kept.payload["detail"] == printed


def test_the_log_command_shows_the_refusal_within_80_columns(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 2: ``dev-org log`` prints the why and next lines under the refused line."""
    _board(monkeypatch, [_Issue("7")], ["it depends on #12, which is still open"])
    assert cli.main(["deliver", "7"]) == 1
    capsys.readouterr()
    assert cli.main(["log", "7"]) == 0
    lines = capsys.readouterr().out.splitlines()
    refused = next(n for n, line in enumerate(lines) if " refused " in line)
    assert "#7 was refused: it depends on #12" in lines[refused]
    labels = [line.split()[0] for line in lines[refused + 1 :] if line.split()[0] in {"why:", "next:"}]
    assert labels == ["why:", "next:"]
    assert "next: dev-org show 7" in " ".join(lines)
    assert max(len(line) for line in lines) <= log_view.STANDARD_WIDTH


def test_a_refusal_with_no_next_step_stores_and_prints_none(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 3: no next step is kept, and the page has no empty ``next:`` line."""

    def refuse(_number: int, **_repo: str) -> None:
        message = "#7 was refused: it is closed"
        raise wrong_state(message, why="the issue is closed on the board")

    monkeypatch.setattr(deliver_guard, "guard_deliverable", refuse)
    assert cli.main(["deliver", "7"]) == 1
    assert "next:" not in capsys.readouterr().err
    (kept,) = log_store().read_all()
    assert kept.payload["detail"] == {"why": "the issue is closed on the board"}
    assert cli.main(["log", "7"]) == 0
    out = capsys.readouterr().out
    assert "why: the issue is closed on the board" in out
    assert "next:" not in out
