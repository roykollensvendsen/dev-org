"""Each branch of ``dev-org next``, from the board and the log to the exit code (issue #2787).

``tests/test_next_steps.py`` pins the wording of the answers with the
deliveries in flight handed in. Here only the board, the log and the clock
are stood in for, so the branches that read them are run too.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.board.loop import loop_handover
from dev_org.entries.cli import durable_store
from dev_org.entries.commands import next as next_module
from dev_org.model.board.board import BoardIssue
from dev_org.service.hosts import board_wiring
from dev_org.service.loop import loop_control

if TYPE_CHECKING:
    from collections.abc import Iterator

#: The most paths one function may have.
_LIMIT = 10
_NOW = datetime(2026, 12, 2, 9, 31, tzinfo=UTC)
_READ = "acme/shop, read 09:31 UTC"


@dataclass(frozen=True)
class _Entry:
    """One task in the log, with the one attempt made on it."""

    task: str
    number: str | None = None
    status: str = "running"
    ended: datetime | None = None


@dataclass(frozen=True)
class _World:
    """What the command finds when it looks; None stands for what cannot be read."""

    board: tuple[BoardIssue, ...] | None
    log: tuple[_Entry, ...] | None = ()
    stopped: bool = False
    running_loop: bool = False

    def open_issues(self, _repo: str) -> list[BoardIssue]:
        """The board, or the failure to read it."""
        if self.board is None:
            msg = "no network"
            raise RuntimeError(msg)
        return list(self.board)

    def store(self, **_: object) -> _World:
        """The log, or the failure to read it."""
        if self.log is None:
            raise OSError
        return self

    def all_tasks(self) -> list[SimpleNamespace]:
        """Every task in the log."""
        return [SimpleNamespace(id=entry.task, external_id=entry.number) for entry in self.log or ()]

    def attempts_for_task(self, task: str) -> list[SimpleNamespace]:
        """The attempts made on one task."""
        return [
            SimpleNamespace(status=entry.status, ended_at=entry.ended)
            for entry in self.log or ()
            if entry.task == task
        ]


def _issue(number: str, *labels: str, file: str = "", waits_on: str | None = None) -> BoardIssue:
    """An open issue with a file of its own, unless one is named."""
    return BoardIssue(
        external_id=number,
        title=f"Task {number}",
        labels=frozenset(labels),
        body=f"## Expected files\n\n- src/shop/{file or f'part_{number}'}.py\n",
        dependencies={waits_on: "open"} if waits_on else {},
    )


_FIRST = _issue("21", "ready", "prio:2")
_TIED = _issue("22", "ready", "prio:2")
_LOWER = _issue("23", "ready", "prio:3")
_UNRANKED = _issue("24", "ready")
_SAME_FILE = _issue("25", "ready", "prio:1", file="part_22")
_EPICS = (_issue("10", "type:epic"), _issue("11", "type:epic"))
_NOT_READY = _issue("26")
_FAR = _issue("27", "ready", waits_on="26")
_NEAR = _issue("20", "ready", waits_on="21")
_ASKING = _issue("28", "needs:human")
_IN_REVIEW = replace(_TIED, has_open_pr=True)
_BRANCHED = replace(_issue("29", "ready"), has_branch=True)

#: Entries that hold nothing back: an ended attempt, a task off the board, a task with no issue.
_IDLE = (_Entry("t-GH-23", status="failed", ended=_NOW), _Entry("t-GH-99"), _Entry("tidy-up"))


def _picked(number: str, band: str, why: str, when: str = "at the next look, within 60s") -> list[str]:
    """The lines that name the pick; ``band`` is empty when it has no priority."""
    return [
        f"next is #{number}",
        _READ,
        "",
        f"○ #{number} Task {number}",
        f"  ready{band}, next to be picked",
        f"  why: {why}",
        f"  when: {when}",
    ]


_ONLY_FIRST = _picked("21", ", priority 2", "the only ready issue (priority 2)")
_PAST_THE_RUNNING_ONE = [
    *_picked("23", ", priority 3", "the only ready issue (priority 3)"),
    "",
    "the other 3 open issues",
    "  1 in flight   #22",
    "  1 waiting     #25, shares files with #22",
    "  1 need you    #28",
]


@pytest.fixture(autouse=True)
def _still_world(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A fixed clock in UTC and a fixed terminal, so the text is the same everywhere."""
    with monkeypatch.context() as world:
        world.setenv("TZ", "UTC")
        world.setenv("LC_ALL", "C.UTF-8")
        world.setenv("COLUMNS", "80")
        time.tzset()
        world.setattr(next_module, "_now", lambda: _NOW)
        yield
    time.tzset()


@pytest.mark.parametrize(
    ("world", "code", "lines"),
    [
        pytest.param(
            _World(board=()), 0, ["nothing is ready", _READ, "", "no open issues"], id="empty board"
        ),
        pytest.param(
            _World(board=(_NOT_READY,)),
            0,
            [
                "nothing is ready",
                _READ,
                "",
                "soonest: none",
                "",
                "the other 1 open issue",
                "  1 waiting     #26",
            ],
            id="nothing ready and nothing to wait for",
        ),
        pytest.param(
            _World(board=(_NOT_READY, _FAR, _NEAR)),
            0,
            [
                "nothing is ready",
                _READ,
                "",
                "soonest: #20 when #21 is delivered",
                "",
                "the other 3 open issues",
                "  3 waiting     #26 #27 for #26 #20 for #21",
            ],
            id="nothing ready, the oldest wait is soonest",
        ),
        pytest.param(_World(board=(_FIRST,)), 0, _ONLY_FIRST, id="the only open issue"),
        pytest.param(
            _World(board=(_UNRANKED, *_EPICS)),
            0,
            [
                *_picked("24", "", "the only ready issue (no priority)"),
                "",
                "the other 2 open issues",
                "  2 epic        #10 #11 collect the others",
            ],
            id="no priority, several epics",
        ),
        pytest.param(
            _World(board=(_LOWER, _FIRST)),
            0,
            [
                *_picked("21", ", priority 2", "highest priority 2 of 2 ready issues"),
                "",
                "the other 1 open issue",
                "  1 waiting     #23 for its turn",
            ],
            id="the highest priority wins",
        ),
        pytest.param(
            _World(board=(_TIED, _FIRST, _LOWER)),
            0,
            [
                *_picked("21", ", priority 2", "lowest number of 2 ready issues with priority 2"),
                "",
                "the other 2 open issues",
                "  2 waiting     #22 for its turn #23 for its turn",
            ],
            id="the lowest number breaks a tie",
        ),
        pytest.param(
            _World(board=(_TIED, _SAME_FILE, _LOWER, _ASKING), log=(_Entry("task-1", number="22"), *_IDLE)),
            0,
            _PAST_THE_RUNNING_ONE,
            id="a running delivery holds the same file",
        ),
        pytest.param(
            _World(board=(_TIED, _SAME_FILE, _LOWER, _ASKING), log=(_Entry("t-GH-22"), *_IDLE)),
            0,
            _PAST_THE_RUNNING_ONE,
            id="a running delivery known by its task name",
        ),
        pytest.param(
            _World(board=(_IN_REVIEW, _SAME_FILE, _LOWER, _ASKING), log=_IDLE),
            0,
            _PAST_THE_RUNNING_ONE,
            id="an open pull request holds the same file",
        ),
        pytest.param(
            _World(board=(_BRANCHED,)),
            0,
            [
                "nothing is ready",
                _READ,
                "",
                "soonest: none",
                "",
                "the other 1 open issue",
                "  1 waiting     #29, a branch already exists for it",
            ],
            id="a ready issue the loop holds back says why",
        ),
        pytest.param(
            _World(board=(_FIRST,), stopped=True),
            0,
            [*_ONLY_FIRST[:-1], "  when: when the loop starts again"],
            id="the loop is stopped",
        ),
        pytest.param(
            _World(board=(_FIRST,), stopped=True, running_loop=True),
            0,
            _ONLY_FIRST,
            id="the loop is draining but another runs and picks",
        ),
        pytest.param(
            _World(board=None),
            3,
            ["error: the board cannot be read", "  why:  no network", "  next: dev-org status"],
            id="the board cannot be read",
        ),
    ],
)
def test_each_branch_keeps_its_text_and_exit_code(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    world: _World,
    code: int,
    lines: list[str],
) -> None:
    """An answer goes to stdout and an error to stderr, with the other stream empty."""
    monkeypatch.setattr(board_wiring, "fetch_open_issues", world.open_issues)
    monkeypatch.setattr(durable_store, "open_store", world.store)
    monkeypatch.setattr(loop_control, "STOP_MARKER", SimpleNamespace(exists=lambda: world.stopped))
    monkeypatch.setattr(next_module, "_running_loop", lambda: world.running_loop)

    assert cli.main(["next", "--repo", "acme/shop"]) == code

    printed = capsys.readouterr()
    streams = (lines, []) if code == 0 else ([], lines)
    assert (printed.out.splitlines(), printed.err.splitlines()) == streams


def _printed(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], world: _World) -> list[str]:
    """What the command prints for one board and log, with the loop read from its own files."""
    monkeypatch.setattr(board_wiring, "fetch_open_issues", world.open_issues)
    monkeypatch.setattr(durable_store, "open_store", world.store)
    assert cli.main(["next", "--repo", "acme/shop"]) == 0
    return capsys.readouterr().out.splitlines()


#: One ready issue shares a file with running #22, one asks the owner, and two can start.
_MIXED = _World(board=(_TIED, _SAME_FILE, _ASKING, _LOWER, _UNRANKED), log=(_Entry("t-GH-22"),))


def test_only_a_label_that_asks_the_owner_puts_an_issue_under_need_you(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A held-back issue names the delivery it waits for, and an unpicked one waits its turn."""
    assert _printed(monkeypatch, capsys, _MIXED)[-4:] == [
        "the other 4 open issues",
        "  1 in flight   #22",
        "  2 waiting     #25, shares files with #22 #24 for its turn",
        "  1 need you    #28",
    ]


def test_a_draining_loop_beside_a_running_one_picks_at_the_next_look(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The stop marker of the old loop stops nothing once a new loop holds the picking lease."""
    old, new = os.getppid(), os.getpid()
    assert loop_handover.claim(pid=old) is None
    loop_control.STOP_MARKER.parent.mkdir(parents=True, exist_ok=True)
    loop_control.STOP_MARKER.write_text("{}\n", encoding="utf-8")
    loop_handover.release(pid=old)

    assert "  when: when the loop starts again" in _printed(monkeypatch, capsys, _MIXED)

    assert loop_handover.claim(pid=new) is None

    assert "  when: at the next look, within 60s" in _printed(monkeypatch, capsys, _MIXED)


def _too_complex(path: Path) -> dict[str, int]:
    """The functions in one file over the limit, counted the way the quality report counts them."""
    facts = PythonAdapter().read(path.parent, path)
    counts = {f.name: f.complexity or 0 for f in facts.functions or ()}
    return {name: count for name, count in counts.items() if count > _LIMIT}


def test_no_step_of_the_command_grows_past_complexity_ten(tmp_path: Path) -> None:
    """Every function of the command is within the limit, and one that is not would be named."""
    command = Path(next_module.__file__)
    branches = "".join(f"    if x == {n}:\n        return {n}\n" for n in range(_LIMIT))
    grown = tmp_path / "grown.py"
    grown.write_text(f"{command.read_text(encoding='utf-8')}\n\ndef grown(x):\n{branches}", encoding="utf-8")

    assert _too_complex(command) == {}
    assert _too_complex(grown) == {"grown": _LIMIT + 1}
