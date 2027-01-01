"""A command the operator is meant to run stands alone on its line (CLI-R13, issue #5953).

``status``, ``next``, ``show`` and ``doctor`` run through the real parser in
the reference story of the command-line page, and in the turns of it that
make them suggest more: a stopped loop, a refused delivery, a paused loop,
and doctor rows that are missing. Every ``dev-org`` command their output
names must be the whole of its line after exactly two spaces, so it can be
copied on a phone without picking it out of a sentence. A miss is named by
its view and its line.
"""

from __future__ import annotations

import re
from datetime import timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from tests.test_cli_status import NOW, _stall_row, _write_trace, story_env

from dev_org import cli
from dev_org.entries.commands import doctor as doctor_module
from dev_org.entries.commands.doctor import checks
from dev_org.entries.commands.doctor.checks import _check_github, _check_main, _check_tmux
from dev_org.entries.commands.status.tests.test_cli_show import _rows, hold_story
from dev_org.service.loop import loop_control

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["story_env"]

#: A command name after ``dev-org``: a word the parser knows, so "dev-org made" is no command.
_NAMED = re.compile(r"\bdev-org ([a-z][a-z-]*)")

#: The only shape a suggested command may stand in: two spaces, then the command, alone.
_ALONE = re.compile(r"^  dev-org \S")


def suggested(line: str) -> bool:
    """Whether a line of output names a ``dev-org`` command the parser knows."""
    return any(name in cli.COMMANDS for name in _NAMED.findall(line))


def misplaced(view: str, lines: list[str]) -> list[str]:
    """One line for each suggested command that does not stand alone: the view, its line and text."""
    return [
        f"{view}: line {number}: {line!r}"
        for number, line in enumerate(lines, start=1)
        if suggested(line) and not _ALONE.match(line)
    ]


def _out(capsys: pytest.CaptureFixture[str], argv: list[str]) -> list[str]:
    """What one command prints, stdout then stderr, as lines."""
    cli.main(argv)
    captured = capsys.readouterr()
    return [*captured.out.splitlines(), *captured.err.splitlines()]


# --------------------------------------------------------------------------
# The turns of the story that make the views suggest more
# --------------------------------------------------------------------------


def _loop_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    """The operator stopped the loop, so the overview asks for ``dev-org start``."""
    monkeypatch.setattr(loop_control, "STOP_MARKER", SimpleNamespace(exists=lambda: True))


def _refused_and_paused(_monkeypatch: pytest.MonkeyPatch) -> None:
    """A delivery refused with its next step, an open stall, and a loop paused for credit."""
    paused = {"reason": "no_credit", "error": "Error code: 402", "resumes": None, "asks": "act"}
    refused = {"external_id": "GH-17", "error": "no board access", "why": "old token"}
    _write_trace(
        _event("loop.paused", 41, paused),
        _stall_row("flow.stalled", "PR #40"),
        _event("loop.failed", 5, {**refused, "next": "dev-org deliver 17"}),
    )


def _event(kind: str, minutes_ago: int, payload: dict[str, object]) -> dict[str, object]:
    """One record of the trace, the given minutes before the story's moment."""
    return {
        "event_type": kind,
        "occurred_at": (NOW - timedelta(minutes=minutes_ago)).isoformat(),
        "payload": payload,
    }


class _ForeignSession:
    """A tmux server holding a ``devorg`` session dev-org did not make."""

    def devorg_session_present(self) -> bool:
        return True

    def devorg_owned(self) -> bool:
        return False


def _checks_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    """GitHub cannot be reached and tmux holds a session that is not dev-org's, as the real checks say it."""
    monkeypatch.setattr(checks.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(checks, "_run", lambda *_a, **_k: None)
    monkeypatch.setattr(checks.tmux_core, "tmux_available", lambda: True)
    monkeypatch.setattr(checks.tmux_core, "TmuxSessions", _ForeignSession)
    found = {"github": _check_github(), "main": _check_main(), "tmux": _check_tmux()}
    monkeypatch.setattr(doctor_module, "_rows", lambda: _rows(**found))


def _as_told(_monkeypatch: pytest.MonkeyPatch) -> None:
    """The story as the command-line page tells it."""


#: Each view of the story by name: the command typed, and the turn the story takes first.
VIEWS: dict[str, tuple[list[str], Callable[[pytest.MonkeyPatch], None]]] = {
    "status": (["status"], _as_told),
    "status, loop stopped": (["status"], _loop_stopped),
    "status, a refused delivery and a paused loop": (["status"], _refused_and_paused),
    "next": (["next"], _as_told),
    "next, loop stopped": (["next"], _loop_stopped),
    "show 13": (["show", "13"], _as_told),
    "show 15": (["show", "15"], _as_told),
    "show 16": (["show", "16"], _as_told),
    "doctor": (["doctor"], _as_told),
    "doctor, checks missing": (["doctor"], _checks_missing),
}


def _view_lines(name: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> list[str]:
    """The lines one view of the story prints."""
    argv, turn = VIEWS[name]
    hold_story(monkeypatch)
    turn(monkeypatch)
    return _out(capsys, argv)


@pytest.mark.parametrize("name", list(VIEWS))
def test_every_command_a_view_suggests_stands_alone_after_two_spaces(
    name: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI-R13: each suggested command is the whole of its line, after exactly two spaces."""
    assert misplaced(name, _view_lines(name, monkeypatch, capsys)) == []


#: Commands each view is known to suggest, so the reading is never blind.
KNOWN = {
    "status": {"  dev-org show 16", "  dev-org approve 16", '  dev-org answer 15 "<your answer>"'},
    "status, loop stopped": {"  dev-org start"},
    "status, a refused delivery and a paused loop": {"  dev-org deliver 17", "  dev-org start"},
    "show 15": {'  dev-org answer 15 "<your answer>"'},
    "show 16": {"  dev-org approve 16"},
    "doctor": {"  dev-org start"},
    "doctor, checks missing": {"  dev-org doctor"},
}


@pytest.mark.parametrize("name", list(KNOWN))
def test_the_reading_finds_the_commands_each_view_is_known_to_suggest(
    name: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every command the story is known to suggest is found by the reading, on its own line."""
    found = {line for line in _view_lines(name, monkeypatch, capsys) if suggested(line)}
    assert KNOWN[name] <= found


def test_a_command_inside_a_sentence_or_after_other_spacing_is_named_with_its_view_and_line() -> None:
    """A command after a label, after three spaces or in prose is a miss; a mention of ``dev-org`` is not."""
    lines = [
        "  dev-org start",
        "   next: dev-org deliver 17",
        "top up the provider, then start the loop again: dev-org start",
        "nothing dev-org made is left without a delivery",
        "    dev-org show 16",
    ]
    assert misplaced("status", lines) == [
        "status: line 2: '   next: dev-org deliver 17'",
        "status: line 3: 'top up the provider, then start the loop again: dev-org start'",
        "status: line 5: '    dev-org show 16'",
    ]
