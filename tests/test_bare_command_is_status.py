"""CLI-R2: ``dev-org`` with no command is ``dev-org status``, word for word.

Both runs read the same held fixture state: one ready issue with a running
attempt, a fixed clock, and a log store that either answers or cannot be
read. The bare command must print the same stdout and end with the same exit
code as the typed one, so a change to the argument parser that made the bare
command print help, or fail, turns this test red.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.entries.cli.cli_shell import Exit
from dev_org.entries.commands import status as status_module
from dev_org.entries.commands.status import gather
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop import loop_control

if TYPE_CHECKING:
    import pytest

#: The moment both runs read the story at.
NOW = datetime(2026, 12, 2, 9, 31, tzinfo=UTC)

_ISSUE = BoardIssue(
    external_id="13",
    title="Prices show two decimals everywhere",
    labels=frozenset({"ready", "prio:2"}),
    has_open_pr=False,
    body="## Expected files\n\n- src/shop/cart.py\n",
    dependencies={},
)
_ATTEMPT = SimpleNamespace(id="a-13", status="running", started_at=NOW - timedelta(minutes=14), ended_at=None)


class _Log:
    """A readable log store holding one attempt's events."""

    def events_for_attempt(self, _attempt_id: str) -> list[SimpleNamespace]:
        """The attempt's one sign of life, four minutes ago."""
        return [
            SimpleNamespace(
                event_type="work.edited",
                payload={"lane": "a"},
                source="loop",
                occurred_at=NOW - timedelta(minutes=4),
            )
        ]


def _hold_state(monkeypatch: pytest.MonkeyPatch, store: object) -> None:
    """Hold the board, the clock, the loop and the log store at fixed answers."""
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.delenv("COLUMNS", raising=False)
    monkeypatch.setattr(status_module, "_now", lambda: NOW)
    monkeypatch.setattr(status_module, "_board", lambda _repo: [_ISSUE])
    monkeypatch.setattr(status_module, "_store", lambda: store)
    monkeypatch.setattr(status_module, "_attempt_of", lambda _store, _number: _ATTEMPT)
    monkeypatch.setattr(gather, "_settle", lambda _store, held, **_when: (held, True))
    monkeypatch.setattr(loop_control, "STOP_MARKER", SimpleNamespace(exists=lambda: False))


def _run_both(capsys: pytest.CaptureFixture[str]) -> tuple[tuple[int, str], tuple[int, str]]:
    """Run the bare command, then ``status``; return each exit code and stdout."""
    bare_code = cli.main([])
    bare_out = capsys.readouterr().out
    typed_code = cli.main(["status"])
    typed_out = capsys.readouterr().out
    return (bare_code, bare_out), (typed_code, typed_out)


def test_bare_command_prints_what_status_prints_with_the_same_exit_code(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 1: with a readable log, both runs print the same view and exit 0."""
    _hold_state(monkeypatch, _Log())
    bare, typed = _run_both(capsys)
    assert bare == typed
    assert bare[0] == Exit.OK
    assert "#13 " in bare[1]


def test_bare_command_and_status_both_exit_3_when_the_log_store_cannot_be_read(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 2: with the log store unreadable, both print the same and exit 3."""
    _hold_state(monkeypatch, None)
    bare, typed = _run_both(capsys)
    assert bare == typed
    assert bare[0] == 3
    assert bare[1].startswith("LOG DOWN:")
