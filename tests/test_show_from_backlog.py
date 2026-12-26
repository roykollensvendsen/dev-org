"""``dev-org show <issue>`` answers from dev-org's own backlog while GitHub is lost."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

from dev_org import cli_shell
from dev_org.commands import show as show_cmd
from dev_org.commands.status import show_backlog, show_gather
from dev_org.state.models import BacklogTask

if TYPE_CHECKING:
    import pytest


class _Backlog:
    def all_backlog_tasks(self) -> list[BacklogTask]:
        return [
            BacklogTask(
                id="t-1",
                title="An old issue",
                status="closed",
                dependencies=["4286"],
                author="roy",
                tracker_numbers={"github": 4743},
            )
        ]


_LOST = "the board cannot be read"


def _lost_board(*_args: object, **_kwargs: object) -> show_gather.Shown:
    raise cli_shell.unreachable(_LOST)


def _run(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], number: str) -> str:
    monkeypatch.setattr(show_gather, "gather", _lost_board)
    monkeypatch.setattr(show_backlog, "_backlog", _Backlog)
    assert show_cmd.show(argparse.Namespace(issue=number)) == 0
    return capsys.readouterr().out


def test_show_prints_title_state_and_dependencies_from_backlog(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    out = _run(monkeypatch, capsys, "4743")
    assert "An old issue" in out
    assert "closed" in out
    assert "#4286" in out


def test_read_line_names_the_backlog_and_the_lost_board(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    out = _run(monkeypatch, capsys, "4743")
    assert "board could not be read" in out
    assert "own backlog" in out


def test_issue_the_backlog_lacks_reads_as_not_known(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    out = _run(monkeypatch, capsys, "99")
    assert "not known" in out
    assert "closed" not in out
