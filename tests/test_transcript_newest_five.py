"""``dev-org transcript`` shows the newest five entries, oldest first (CLI-R23).

The board, the log, the engine's store and the clock are replaced by the
command's own seams, so the command runs through the parser as it does for
an operator: an issue with eight entries shows the newest five in the order
they happened, and an issue with two attempts shows only the newer one,
under a header that says the account is the engine's own (CLI-R19).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.entries.commands import transcript as transcript_module
from dev_org.entries.commands.transcript import transcript_journal
from dev_org.model.board.board import BoardIssue
from dev_org.service.delivery.session_history_wiring import Entry

if TYPE_CHECKING:
    import pytest

#: The moment the view is read.
NOW = datetime(2026, 12, 2, 9, 31, tzinfo=UTC).astimezone()

ISSUE = BoardIssue(
    external_id="21",
    title="Prices show two decimals everywhere",
    labels=frozenset({"ready"}),
    has_open_pr=False,
    body="",
    dependencies={},
)

OLDER = SimpleNamespace(
    status="failed", started_at=NOW - timedelta(hours=2), ended_at=NOW - timedelta(hours=1)
)
NEWER = SimpleNamespace(status="running", started_at=NOW - timedelta(minutes=30), ended_at=None)

#: The engine session each attempt recorded.
SESSIONS = {id(OLDER): "sess-older", id(NEWER): "sess-newer"}


def _entries_of(session_id: str) -> list[Entry]:
    """Eight entries of the session, oldest first, each naming its session and place."""
    return [
        Entry(at=NOW - timedelta(minutes=20 - i), kind="says", text=f"{session_id} entry {i}")
        for i in range(1, 9)
    ]


def _hold(monkeypatch: pytest.MonkeyPatch, attempts: list[SimpleNamespace]) -> None:
    """Hold the board, the log, the engine's store and the clock for one issue."""
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.delenv("COLUMNS", raising=False)
    monkeypatch.setattr(transcript_module, "_now", lambda: NOW)
    monkeypatch.setattr(transcript_module, "_issue", lambda _repo, number: ISSUE if number == "21" else None)
    monkeypatch.setattr(transcript_module, "_store", object)
    monkeypatch.setattr(transcript_module, "_attempts_of", lambda _store, _number: attempts)
    monkeypatch.setattr(
        transcript_module, "_session_of", lambda _store, _number, attempt: SESSIONS[id(attempt)]
    )
    monkeypatch.setattr(transcript_module, "_entries", _entries_of)
    monkeypatch.setattr(transcript_journal, "started_sessions", lambda _number: [])


def _entry_lines(capsys: pytest.CaptureFixture[str]) -> tuple[list[str], list[str]]:
    """Run ``dev-org transcript 21``; return all lines, and the entry lines alone."""
    assert cli.main(["transcript", "21"]) == 0
    lines = capsys.readouterr().out.splitlines()
    return lines, lines[lines.index("") + 1 :]


def test_eight_entries_show_the_newest_five_oldest_first(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 1: of eight entries, entries 4 to 8 are shown, in that order."""
    _hold(monkeypatch, [NEWER])
    lines, shown = _entry_lines(capsys)
    assert "the last 5 of 8 entries; for all of them:" in lines
    assert [line.split("says  ", 1)[1] for line in shown] == [f"sess-newer entry {i}" for i in range(4, 9)]


def test_two_attempts_show_only_the_newer_under_the_engine_header(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 2: the newer attempt's entries only, under a header naming the engine's account."""
    _hold(monkeypatch, [OLDER, NEWER])
    lines, shown = _entry_lines(capsys)
    assert "attempt 2, as the engine tells it" in lines
    assert len(shown) == 5
    assert all("sess-newer" in line for line in shown)
    assert not any("sess-older" in line for line in lines)
