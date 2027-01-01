"""``status``, ``next`` and ``show`` answer within 5 seconds with 1000 open issues (CLI-R45, issue #5792).

The cold-start tests of issue #5615 hold the three commands to the limit on
a board of 500 open issues. CLI-R45 asks for the limit whatever the number
of open issues, so this board holds twice as many, and its stand-in ``gh``
hands over all of them even though dev-org asks for at most 500: the most
work a command could be given.

Each command runs in a new process, with every folder it may write under a
temporary folder, and no durable log to read.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from conftest import in_operator_folder

from dev_org.foundation.state.tests.test_cold_start_speed import (
    LIMIT_S,
    STAND_IN_GH,
    STARTS,
    WATCHED_START,
    Board,
    Run,
    _environment,
    _run,
)
from dev_org.foundation.support.hub_repo import DEFAULT_REPOSITORY

#: How many open issues the made-up board holds.
ISSUES = 1000
#: The issue ``show`` is asked about. It waits for the last issue on the board.
SHOWN = 1

STATUS = ("status",)
NEXT = ("next",)
SHOW = ("show", str(SHOWN))

#: What ``next`` and ``show`` print only when they have read every issue.
READ_ALL = {
    NEXT: f"the other {ISSUES - 1} open issues",
    SHOW: f"waiting for #{ISSUES} to merge",
}

#: How each command ends with no durable log; ``status`` and ``next`` name the lost log (CLI-R18).
EXIT_WITHOUT_LOG = {STATUS: 3, NEXT: 3, SHOW: 0}


def _issue(number: int) -> dict[str, object]:
    """One open, ready issue of the owner's; the shown one waits for the last on the board."""
    waits = f"#{ISSUES}" if number == SHOWN else "nothing"
    body = (
        f"## Why\n\nMade-up issue {number}.\n\n## Acceptance criteria\n\n- [ ] 1. It works.\n\n"
        f"## Expected files\n\n- src/made_up_{number}.py\n\n## Depends on\n\n- {waits}\n"
    )
    return {
        "number": number,
        "title": f"Made-up issue {number}",
        "labels": [{"name": "ready"}, {"name": f"prio:{number % 4}"}],
        "body": body,
        "author": {"login": DEFAULT_REPOSITORY.split("/", maxsplit=1)[0]},
        "state": "OPEN",
    }


def _write_json(path: Path, answer: object) -> None:
    path.write_text(json.dumps(answer), encoding="utf-8")


@pytest.fixture
def board(tmp_path: Path) -> Board:
    """A board folder of 1000 open issues, served by a stand-in ``gh``."""
    (tmp_path / "home").mkdir()
    issues = [_issue(number) for number in range(1, ISSUES + 1)]
    _write_json(tmp_path / "board.json", issues)
    _write_json(tmp_path / "numbers.json", [{"number": issue["number"]} for issue in issues])
    for issue in issues:
        _write_json(tmp_path / f"issue-{issue['number']}.json", issue)
    stand_in = tmp_path / "bin" / "gh"
    stand_in.parent.mkdir()
    stand_in.write_text(STAND_IN_GH, encoding="utf-8")
    stand_in.chmod(0o755)
    return Board(folder=tmp_path, env=_environment(tmp_path))


def _within_limit(board: Board, command: tuple[str, ...]) -> Run:
    """The command's first run within the limit; fails when every start takes longer."""
    runs = []
    for _ in range(STARTS):
        runs.append(_run(board, command))
        if runs[-1].seconds <= LIMIT_S:
            return runs[-1]
    fastest = min(run.seconds for run in runs)
    return pytest.fail(
        f"`dev-org {' '.join(command)}` took {fastest:.1f} seconds from a cold start "
        f"with {ISSUES} open issues on the board; the limit is {LIMIT_S:g} seconds (CLI-R45)"
    )


def _counted_in_next(out: str) -> int:
    """How many issues the overview's NEXT block counts, ready and waiting together."""
    found = re.search(r"^NEXT (\d+) ready, (\d+) waiting", out, flags=re.MULTILINE)
    assert found, out
    return int(found[1]) + int(found[2])


def _assert_answered(run: Run, board: Board, command: tuple[str, ...]) -> None:
    """The command ended as it does without a log, and asked the stand-in nothing it could not answer."""
    assert run.code == EXIT_WITHOUT_LOG[command], run.err
    assert board.noted("refused") == []


@pytest.mark.speed
def test_status_answers_within_five_seconds_with_a_thousand_open_issues(board: Board) -> None:
    run = _within_limit(board, STATUS)
    _assert_answered(run, board, STATUS)
    assert _counted_in_next(run.out) == ISSUES


@pytest.mark.speed
@pytest.mark.parametrize("command", [NEXT, SHOW], ids=" ".join)
def test_next_and_show_answer_within_five_seconds_with_a_thousand_open_issues(
    board: Board, command: tuple[str, ...]
) -> None:
    run = _within_limit(board, command)
    _assert_answered(run, board, command)
    assert READ_ALL[command] in run.out, run.out


def _watched(board: Board, command: tuple[str, ...]) -> list[list[str]]:
    """What one watched run of the command opened, started and called."""
    run = _run(board, command, start=WATCHED_START)
    _assert_answered(run, board, command)
    return [line.split(" ", maxsplit=1) for line in board.noted("watched")]


@pytest.mark.parametrize("command", [STATUS, NEXT, SHOW], ids=" ".join)
def test_the_thousand_issue_board_calls_no_github_and_touches_no_live_state(
    board: Board, command: tuple[str, ...]
) -> None:
    noted = _watched(board, command)
    programs = {what for kind, what in noted if kind == "start" and Path(what).name == "gh"}
    assert programs == {str(board.folder / "bin" / "gh")}
    assert [what for kind, what in noted if kind == "call"] == []
    opened = [what for kind, what in noted if kind == "open"]
    assert opened, "the watch noted no opened file, so it proves nothing"
    assert [path for path in opened if in_operator_folder(path)] == []
