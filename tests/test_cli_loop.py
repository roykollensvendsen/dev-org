"""The loop's switches: start, stop, stop one issue, and one look.

`start` and `stop` are the operator's switches over the loop (CLI-R26): they
return at once, report the state that now holds, and asking for a state that
already holds changes nothing. `stop <issue>` ends one attempt and keeps its
work (CLI-R37), and `start --once` is the loop for one look (CLI-R39). The
seams below stand in for the real process and the real delivery, so the suite
never starts a loop or an engine.
"""

from __future__ import annotations

import argparse
import os

import pytest

from dev_org import service
from dev_org.cli_shell import CliError, Code
from dev_org.commands import start as start_command
from dev_org.commands import stop as stop_command
from dev_org.core.board import BoardIssue
from dev_org.core.board_loop import BoardLoop


def issue(number: str) -> BoardIssue:
    """A clear eligible board issue."""
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=frozenset({"ready", "type:delivery"}),
        body="## Expected files\n- src/x.py\n",
    )


@pytest.fixture
def marker(monkeypatch, tmp_path):
    """An isolated loop-stop marker, never the operator's own."""
    path = tmp_path / "loop-stop"
    monkeypatch.setattr(service, "STOP_MARKER", path)
    return path


@pytest.fixture
def pid_file(monkeypatch, tmp_path):
    """An isolated loop pid record, never the operator's own."""
    path = tmp_path / "loop.pid"
    monkeypatch.setattr(service, "LOOP_PID", path)
    return path


def test_start_when_the_loop_runs_reports_it_and_changes_nothing(marker, pid_file, monkeypatch, capsys):
    pid_file.write_text(f"{os.getpid()}\n")
    monkeypatch.setattr(service, "_spawn_loop", lambda _args: pytest.fail("must not spawn"))

    assert start_command.start(argparse.Namespace(dry_run=False, once=False, repo="example/shop")) == 0

    out = capsys.readouterr().out
    assert "loop already running" in out
    assert "nothing was started" in out
    assert not marker.exists()


def test_start_takes_a_stop_back_for_the_same_loop(marker, pid_file, monkeypatch, capsys):
    marker.write_text("", encoding="utf-8")
    pid_file.write_text(f"{os.getpid()}\n")
    monkeypatch.setattr(service, "_spawn_loop", lambda _args: pytest.fail("must not spawn"))

    assert start_command.start(argparse.Namespace(dry_run=False, once=False, repo="example/shop")) == 0

    assert not marker.exists()
    assert "the stop is taken back" in capsys.readouterr().out


def test_stop_returns_at_once_and_a_second_stop_changes_nothing(marker, monkeypatch, capsys):
    monkeypatch.setattr(service, "_running_issues", lambda: [13])

    assert stop_command.stop(argparse.Namespace(dry_run=False, issue=None)) == 0
    first = capsys.readouterr().out
    assert "loop stopped" in first
    assert "#13 runs on after the stop" in first
    assert marker.exists()

    assert stop_command.stop(argparse.Namespace(dry_run=False, issue=None)) == 0
    second = capsys.readouterr().out
    assert "loop already stopped" in second
    assert "nothing was changed" in second


def test_stop_one_issue_refuses_when_no_attempt_runs(monkeypatch):
    monkeypatch.setattr(service, "_attempt_running", lambda _n: False)

    with pytest.raises(CliError) as refused:
        stop_command.stop(argparse.Namespace(dry_run=False, issue="17"))

    assert refused.value.code is Code.WRONG_STATE
    assert refused.value.exit == 1
    assert refused.value.message == "#17 has no attempt running"
    assert refused.value.next == "dev-org show 17"


def test_stop_one_issue_dry_run_changes_nothing(monkeypatch, tmp_path, capsys):
    marker = tmp_path / "stop-13"
    monkeypatch.setattr(service, "_attempt_running", lambda _n: True)
    monkeypatch.setattr(service, "_issue_stop_marker", lambda _n: marker)

    assert stop_command.stop(argparse.Namespace(dry_run=True, issue="13")) == 0

    assert not marker.exists()
    out = capsys.readouterr().out
    assert "would end the attempt on #13" in out
    assert "nothing was stopped" in out


def test_stop_one_issue_keeps_the_work_and_asks_the_operator(monkeypatch, tmp_path, capsys):
    marker = tmp_path / "stop-13"
    ended: list[int] = []
    monkeypatch.setattr(service, "_attempt_running", lambda _n: True)
    monkeypatch.setattr(service, "_issue_stop_marker", lambda _n: marker)
    monkeypatch.setattr(service, "_end_attempt", ended.append)

    assert stop_command.stop(argparse.Namespace(dry_run=False, issue="13")) == 0

    assert marker.exists()
    assert ended == [13]
    out = capsys.readouterr().out
    assert "needs you: stopped by you" in out
    assert "dev-org deliver 13" in out


def test_the_loop_leaves_a_stopped_issue_alone():
    delivered: list[str] = []

    def deliver(chosen: BoardIssue) -> str:
        delivered.append(chosen.external_id)
        return "PR"

    loop = BoardLoop(
        fetch=lambda: [issue("13"), issue("14")],
        deliver=deliver,
        held=lambda: {"13"},
    )

    chosen = loop.run_once()

    assert chosen is not None
    assert chosen.external_id == "14"
    assert delivered == ["14"]


def test_start_once_looks_once_then_stops(marker, monkeypatch, capsys):
    monkeypatch.setattr(service, "_fetch_open_issues", lambda _repo: [issue("17")])
    monkeypatch.setattr(service, "_run_delivery", lambda _args, **_named: 0)
    monkeypatch.setattr(service, "_loop_event_sink", lambda: None)
    monkeypatch.setattr(service, "_reconcile_hook", lambda _repo: None)
    monkeypatch.setattr(service, "_held_issues", set)

    assert start_command.start(argparse.Namespace(dry_run=False, once=True, repo="example/shop")) == 0

    out = capsys.readouterr().out
    assert "looked once and stopped" in out
    assert "started #17" in out
    assert marker.exists()
