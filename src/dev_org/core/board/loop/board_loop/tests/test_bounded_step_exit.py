"""Issue #5731: a step cut short by its time bound never keeps a stopped loop alive."""

from __future__ import annotations

import subprocess
import sys
import textwrap

import pytest

from dev_org.core.board.loop.board_loop.bounded_step import ENDED, BoundedStep

#: A loop process whose split proposal never ends: one look, then the normal exit.
_LOOP_CHILD = textwrap.dedent(
    """
    import threading

    from dev_org.core.board.loop.board_loop import BoardLoop

    events = []
    loop = BoardLoop(
        fetch=list,
        deliver=lambda _issue: None,
        on_event=lambda kind, payload: events.append(kind),
        propose_splits=threading.Event().wait,
    )
    loop.split_bound_s = 0.05
    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)
    print(" ".join(events), flush=True)
    """
)

#: A process that cuts a never-ending step short, then leaves as a stopped loop does.
_STEP_CHILD = textwrap.dedent(
    """
    import sys
    import threading

    from dev_org.core.board.loop.board_loop.bounded_step import BoundedStep

    outcome, _result = BoundedStep().run(threading.Event().wait, 0.05)
    print(outcome, flush=True)
    sys.exit(0)
    """
)


def _run_child(code: str) -> subprocess.CompletedProcess[str]:
    """Run ``code`` in a fresh Python; a child still alive after 5 seconds fails the test."""
    try:
        return subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, timeout=5.0, check=False
        )
    except subprocess.TimeoutExpired:
        pytest.fail("the process stayed alive after its step was cut short")


def test_a_loop_whose_split_proposal_never_ends_exits_within_five_seconds() -> None:
    done = _run_child(_LOOP_CHILD)
    assert done.returncode == 0, done.stderr
    assert "loop.split_proposal_cut_short" in done.stdout


def test_a_cut_short_step_does_not_hold_the_process_at_exit() -> None:
    done = _run_child(_STEP_CHILD)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "cut_short"


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_step_that_ends_in_time_still_gives_its_result_and_its_raise() -> None:
    step = BoundedStep()
    assert step.run(lambda: 7, 5.0) == (ENDED, 7)

    def broken() -> object:
        message = "the board read broke"
        raise RuntimeError(message)

    with pytest.raises(RuntimeError, match="the board read broke"):
        step.run(broken, 5.0)
