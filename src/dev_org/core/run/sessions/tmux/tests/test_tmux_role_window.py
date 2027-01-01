"""The tmux commands that set up a fixed window, held while the code is split (issue #2801).

A stand-in answers every command, so no real tmux server is ever reached.
"""

from __future__ import annotations

import ast
import pathlib
from dataclasses import dataclass, field

import pytest

from dev_org.adapters.agents.quality_python import complexity
from dev_org.core.run.sessions.tmux import TmuxSessions, frame

#: The pane command the ``loop`` window runs in these tests.
VIEW = "dev-org log --follow"

LIST = [
    "tmux",
    "list-windows",
    "-t",
    "=devorg",
    "-F",
    "#{window_id}|#{window_index}|#{@devorg_view}|#{@devorg_issue}",
]
NEW = ["tmux", "new-window", "-d", "-P", "-F", "#{window_id}", "-t", "=devorg", "-n", "loop"]
OWN = ["tmux", "set-window-option", "-t", "=devorg:@9", "@devorg", "1"]


def _move(window_id: str, index: int = 1) -> list[str]:
    return ["tmux", "move-window", "-d", "-s", window_id, "-t", f"=devorg:{index}"]


def _mark(window_id: str, role: str = "loop") -> list[str]:
    return ["tmux", "set-window-option", "-t", f"=devorg:{window_id}", "@devorg_view", role]


def _owned(window_id: str) -> list[str]:
    return ["tmux", "show-options", "-w", "-v", "-q", "-t", f"=devorg:{window_id}", "@devorg"]


def _start(window_id: str) -> list[str]:
    return ["tmux", "respawn-pane", "-t", f"=devorg:{window_id}.0", "-k", VIEW]


@dataclass
class StandIn:
    """Answers tmux commands from a list of windows, and fails the one it is told to."""

    windows: list[str]
    failing: list[str] | None = None
    seen: list[list[str]] = field(default_factory=list)
    unmarked: bool = False

    def run(self, argv: list[str]) -> tuple[int, str]:
        """Record one command and answer it as tmux would."""
        self.seen.append(argv)
        if argv == self.failing:
            return 1, "refused\n"
        if argv[1] == "show-options":
            return 0, "" if self.unmarked else "1\n"
        if argv[1] == "list-windows":
            return 0, "\n".join(self.windows)
        if argv[1] == "new-window":
            self.windows.append("@9|7||")
            return 0, "@9\n"
        return 0, ""


@dataclass(frozen=True)
class Case:
    """The windows there are, what runs, and the commands and messages expected."""

    windows: list[str]
    commands: list[list[str]]
    messages: list[str] = field(default_factory=list)
    view: str | None = VIEW
    failing: list[str] | None = None
    unmarked: bool = False


#: A status window and a delivery window, neither of which may become ``loop``.
OTHERS = ["@1|0|status|", "@2|13||13"]
MARKED = [*OTHERS, "@3|1|loop|"]
MARKED_ELSEWHERE = [*OTHERS, "@3|5|loop|"]
UNCLAIMED = [*OTHERS, "@4|1||"]
UNCLAIMED_ELSEWHERE = [*OTHERS, "@4|5||"]

#: What laying the frame runs before the ``loop`` window: the session, and a ``status`` window in place.
SESSION = [
    ["tmux", "has-session", "-t", "=devorg"],
    ["tmux", "set-option", "-t", "=devorg:", "renumber-windows", "off"],
    ["tmux", "set-option", "-t", "=devorg:", "window-size", "latest"],
]
STATUS = [LIST, LIST, _mark("@1", "status")]

REUSE = [LIST, LIST, _owned("@4"), LIST, _move("@4"), _mark("@4"), _start("@4")]
CREATE = [LIST, LIST, [*NEW, VIEW], OWN, LIST, _move("@9"), _mark("@9")]

#: Every situation a fixed window can be found in, with nothing going wrong.
_SITUATIONS = {
    "already in place": Case(MARKED, [LIST, LIST, _mark("@3")]),
    "already there at another index": Case(MARKED_ELSEWHERE, [LIST, LIST, _move("@3"), _mark("@3")]),
    "marked window wins over an unclaimed one": Case(["@4|5||", *MARKED], [LIST, LIST, _mark("@3")]),
    "unclaimed window in place": Case(UNCLAIMED, [LIST, LIST, _owned("@4"), LIST, _mark("@4"), _start("@4")]),
    "unclaimed window at another index": Case(UNCLAIMED_ELSEWHERE, REUSE),
    "unclaimed window for a plain shell": Case(
        UNCLAIMED, [LIST, LIST, _owned("@4"), LIST, _mark("@4")], view=None
    ),
    "the operator's unmarked window is never taken over": Case(
        UNCLAIMED, [LIST, LIST, _owned("@4"), *CREATE[2:]], unmarked=True
    ),
    "new window": Case(OTHERS, CREATE),
    "new window for a plain shell": Case(
        OTHERS, [LIST, LIST, NEW, OWN, LIST, _move("@9"), _mark("@9")], view=None
    ),
}

#: Every step that can be refused, with the message it leaves and what still runs after it.
_FAILURES = {
    "creating fails": Case(
        OTHERS,
        [LIST, LIST, [*NEW, VIEW]],
        ["devorg: cannot create the loop window: refused"],
        failing=[*NEW, VIEW],
    ),
    "marking a new window as owned fails": Case(
        OTHERS,
        [LIST, LIST, [*NEW, VIEW], OWN],
        ["devorg: cannot create the loop window: cannot mark window owned: refused"],
        failing=OWN,
    ),
    "moving fails": Case(
        UNCLAIMED_ELSEWHERE,
        REUSE,
        ["devorg: cannot place a window at index 1: refused"],
        failing=_move("@4"),
    ),
    "marking the role fails": Case(
        UNCLAIMED_ELSEWHERE, REUSE, ["devorg: cannot mark loop: refused"], failing=_mark("@4")
    ),
    "starting the command fails": Case(
        UNCLAIMED_ELSEWHERE, REUSE, ["devorg: cannot start the loop view: refused"], failing=_start("@4")
    ),
}


def _lay_frame(case: Case) -> tuple[list[list[str]], list[str]]:
    """Lay the frame for one case; return the commands it sent and its messages."""
    tmux = StandIn(list(case.windows), case.failing, unmarked=case.unmarked)
    commands = {} if case.view is None else {"loop": case.view}
    messages = TmuxSessions(run=tmux.run, window_commands=commands).ensure_devorg_frame()
    return tmux.seen, messages


@pytest.mark.parametrize("name", _SITUATIONS)
def test_a_role_window_gets_the_same_commands_in_every_situation(name: str) -> None:
    """The exact commands, in their order, and no message when nothing fails."""
    case = _SITUATIONS[name]
    seen, messages = _lay_frame(case)
    assert seen == [*SESSION, *STATUS, *case.commands]
    assert messages == []


@pytest.mark.parametrize("name", _FAILURES)
def test_each_failed_step_of_a_role_window_is_reported(name: str) -> None:
    """A refused step leaves its message, and the steps that still make sense run."""
    case = _FAILURES[name]
    seen, messages = _lay_frame(case)
    assert seen == [*SESSION, *STATUS, *case.commands]
    assert messages == case.messages


def test_windows_that_cannot_be_listed_are_made_anew() -> None:
    """A refused listing reads as no windows, so both fixed windows are created."""
    tmux = StandIn(list(MARKED), LIST)
    messages = TmuxSessions(run=tmux.run, window_commands={"loop": VIEW}).ensure_devorg_frame()
    new_status = [*NEW[:-1], "status"]
    status = [LIST, LIST, new_status, OWN, LIST, _move("@9", 0), _mark("@9", "status")]
    assert tmux.seen == [*SESSION, *status, *CREATE]
    assert messages == []


def test_the_role_window_code_stays_in_small_steps() -> None:
    """Finding, marking and starting are steps of their own; every function is simple, no limit is off."""
    source = pathlib.Path(frame.__file__).read_text(encoding="utf-8")
    assert "noqa" not in source
    tree = ast.parse(source)
    found = {node.name: complexity(node) for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    assert {"_find_or_make_role_window", "_mark_role_window", "_start_role_command"} <= set(found)
    assert {name: score for name, score in found.items() if score > 10} == {}
