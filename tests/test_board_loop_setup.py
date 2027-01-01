"""The board loop's set-up is short, and each run starts with values of its own (issue #3116)."""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.board_loop.run_state import RunState
from dev_org.model.board.board import pick

if TYPE_CHECKING:
    from dev_org.adapters.agents.protocol import FunctionFacts

FOLDER = Path(__file__).resolve().parents[1] / "src" / "dev_org" / "core" / "board" / "loop" / "board_loop"
#: The longest body the loop's set-up may have, in lines.
BODY_LIMIT = 80
REQUIRED = inspect.Parameter.empty
#: Every argument of ``BoardLoop`` with its default; the callers rely on these.
ARGUMENTS = {
    "fetch": REQUIRED,
    "deliver": REQUIRED,
    "select_fn": pick,
    "on_event": None,
    "stop_requested": None,
    "reconcile": None,
    "log": None,
    "keep_board": None,
    "held_issues": None,
    "check_checkout": None,
    "max_concurrent": 2,
    "places": None,
    "post_delivery": None,
    "measure_delivery": None,
    "tmux_tick": None,
    "merge_pass": None,
    "blockage_check": None,
    "propose_splits": None,
    "probe_engine": None,
    "escalate": None,
    "clock": None,
    "writing_code": None,
    "on_draining": None,
    "held_lanes": None,
    "engine_lanes": None,
    "forgive_attempt": None,  # broken local checks spend no attempt (issue #4791)
}


def _loop() -> BoardLoop:
    return BoardLoop(fetch=list, deliver=str, clock=lambda: 7.0)


class _Memory(RunState):
    """A run's memory with nothing else of the loop around it."""

    def __init__(self) -> None:
        self._clock = lambda: 7.0
        self._start_run_state()


def _remembered() -> dict[str, object]:
    """The values a run starts with, as ``run_state.py`` alone sets them."""
    return {name: value for name, value in vars(_Memory()).items() if name != "_clock"}


def _set_up() -> FunctionFacts:
    """``BoardLoop.__init__`` as dev-org's own quality measure reads it."""
    facts = PythonAdapter().read(FOLDER, FOLDER / "loop.py")
    arguments = len(ARGUMENTS)
    return next(f for f in facts.functions or () if f.name == "__init__" and f.arguments == arguments)


def test_two_loops_share_none_of_the_values_a_run_starts_with() -> None:
    start = _remembered()
    first, second = vars(_loop()), vars(_loop())
    assert {"_started", "_threads", "_engine_streak", "_checks_paused_until", "_round"} <= set(start)
    fixed = (int, float, type(None))  # a value nobody can change in place
    changeable = [name for name, value in start.items() if not isinstance(value, fixed)]
    assert [name for name in changeable if first[name] is second[name]] == []
    plain = [name for name, value in start.items() if isinstance(value, (*fixed, dict, list, set))]
    assert {name: first[name] for name in plain} == {name: start[name] for name in plain}


def test_the_loop_sets_no_starting_value_beside_the_new_file() -> None:
    handed_in = {name for name in vars(_loop()) if name not in _remembered()}
    kept = {"_clock", "_remote_stop"}  # the arguments ``clock`` and ``stop_requested``
    assert handed_in == (set(ARGUMENTS) - {"clock", "stop_requested"}) | kept


def test_the_set_up_is_short_and_every_argument_is_explained() -> None:
    body = _set_up().body_lines
    assert body is not None
    assert body <= BODY_LIMIT
    explained = inspect.getdoc(BoardLoop) or ""
    assert [name for name in ARGUMENTS if f"``{name}``" not in explained] == []


def test_the_loop_takes_the_same_arguments_with_the_same_defaults() -> None:
    parameters = inspect.signature(BoardLoop).parameters
    assert {name: parameter.default for name, parameter in parameters.items()} == ARGUMENTS
    assert {parameter.kind for parameter in parameters.values()} == {inspect.Parameter.KEYWORD_ONLY}
    assert "- `run_state.py`: " in (FOLDER / "AGENTS.md").read_text(encoding="utf-8")
