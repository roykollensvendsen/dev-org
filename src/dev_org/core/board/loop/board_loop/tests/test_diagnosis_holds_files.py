"""A failure-diagnosis session keeps its issue's files taken until it pushes (issue #5437).

On 28.12 the delivery of issue #5378 failed and a diagnosis session took it
over. Its lane had freed the files, and the session had pushed nothing yet,
so the loop picked issue #5412, which expects one of the same files. The two
changes reached main apart and conflicted. These tests replay that order.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.delivery.failures.failure_diagnosis import FailureDiagnosis
from dev_org.entries.commands import work
from dev_org.entries.commands.diagnose import diagnosis_wiring
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    from collections.abc import Callable

Events = list[tuple[str, dict[str, object]]]

#: The failure that handed issue #5378 to a diagnosis on 28.12.
FAILURE: dict[str, object] = {"issue": "5378", "reason": "JSON message exceeded maximum buffer size"}


def _slice(number: str, path: str, *, ready: bool = True) -> BoardIssue:
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        f"## Expected files\n\n- {path}\n\n## Depends on\n\n- nothing\n"
    )
    labels = {"type:delivery", "prio:2"} | ({"ready"} if ready else set())
    return BoardIssue(external_id=number, title=f"Issue {number}", labels=frozenset(labels), body=body)


class _Engine:
    """A diagnosis engine that answers at once, as a session that filed nothing."""

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def diagnose(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return 'DIAGNOSIS: {"result": "none", "ref": "", "cause": "unknown"}'


class _Later:
    """A runner that keeps each diagnosis step until the test lets it run, like a busy worker."""

    def __init__(self) -> None:
        self.jobs: list[Callable[[], None]] = []

    def __call__(self, job: Callable[[], None]) -> None:
        self.jobs.append(job)

    def finish(self) -> None:
        while self.jobs:
            self.jobs.pop(0)()


def _sink(
    running: diagnosis_wiring.RunningDiagnoses, later: _Later, events: Events, engine: _Engine
) -> diagnosis_wiring.Sink:
    diagnosis = FailureDiagnosis(engine, lambda kind, payload: events.append((kind, payload)))
    return diagnosis_wiring.diagnosing_sink(
        diagnosis, Path("/nonexistent/trace.jsonl"), run=later, running=running
    )


def _loop(board: list[BoardIssue], running: diagnosis_wiring.RunningDiagnoses, events: Events) -> BoardLoop:
    loop = BoardLoop(
        fetch=lambda: list(board),
        deliver=lambda _issue: None,
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    loop.diagnosing = running.held
    return loop


def _skip_reason(events: Events, number: str) -> str:
    reasons = [
        str(p["reason"]) for kind, p in events if kind == "loop.skipped" and p["external_id"] == number
    ]
    return reasons[-1] if reasons else ""


def test_the_order_of_28_12_holds_the_overlapping_issue_until_the_diagnosis_ends() -> None:
    """AC3: lane fails, diagnosis starts, the overlapping issue waits until the session ends."""
    events: Events = []
    running, later, engine = diagnosis_wiring.RunningDiagnoses(), _Later(), _Engine()
    sink = _sink(running, later, events, engine)
    shared = "tests/test_no_traceback.py"
    failed = _slice("5378", shared, ready=False)  # the failed issue: started, with no PR and no branch
    board = [failed, _slice("5412", shared)]
    loop = _loop(board, running, events)

    sink("loop.refused", FAILURE)

    assert loop.run_once() is None
    reason = _skip_reason(events, "5412")
    assert "#5378" in reason
    assert diagnosis_wiring.SESSION in reason
    assert shared in reason

    later.finish()  # the session ends
    assert engine.prompts
    chosen = loop.run_once()
    assert chosen is not None
    assert chosen.external_id == "5412"


def test_an_issue_with_other_files_is_picked_while_the_diagnosis_runs() -> None:
    """AC1/AC2: only an overlapping issue waits; one with other files starts beside the session."""
    events: Events = []
    running, later = diagnosis_wiring.RunningDiagnoses(), _Later()
    sink = _sink(running, later, events, _Engine())
    board = [_slice("5378", "src/a.py", ready=False), _slice("5412", "src/a.py"), _slice("5413", "src/b.py")]
    loop = _loop(board, running, events)

    sink("loop.refused", FAILURE)
    chosen = loop.run_once()

    assert chosen is not None
    assert chosen.external_id == "5413"
    assert "#5378's failure-diagnosis session holds src/a.py" in _skip_reason(events, "5412")


def test_the_overlapping_issue_waits_on_the_branch_once_the_diagnosis_pushed() -> None:
    """AC2: after the session, the failed issue's branch holds the files in the usual way."""
    events: Events = []
    running, later = diagnosis_wiring.RunningDiagnoses(), _Later()
    sink = _sink(running, later, events, _Engine())
    board = [_slice("5378", "src/a.py", ready=False), _slice("5412", "src/a.py")]
    loop = _loop(board, running, events)

    sink("loop.refused", FAILURE)
    later.finish()
    board[0] = replace(board[0], has_branch=True)

    assert loop.run_once() is None
    assert "#5378" in _skip_reason(events, "5412")
    assert diagnosis_wiring.SESSION not in _skip_reason(events, "5412")


def test_a_failure_that_passes_on_its_own_holds_nothing() -> None:
    """A timeout gets no diagnosis, so it takes no files."""
    running = diagnosis_wiring.RunningDiagnoses()
    sink = _sink(running, _Later(), [], _Engine())

    sink("loop.refused", {"issue": "5378", "reason": "connection reset by peer"})
    sink("loop.picked", {"external_id": "5378"})

    assert running.held() == {}


def test_two_diagnoses_of_one_issue_hold_it_until_both_end() -> None:
    running = diagnosis_wiring.RunningDiagnoses()
    running.begin("7")
    running.begin("7")
    running.end("7")
    assert running.held() == {"7": diagnosis_wiring.SESSION}
    running.end("7")
    assert running.held() == {}


def test_the_running_loop_reads_the_diagnoses_of_its_own_sink() -> None:
    """The work command hands the loop the diagnoses its event sink starts."""
    loop = BoardLoop(fetch=list, deliver=lambda _issue: None)
    work.wire_steps(loop, "owner/repo")
    assert loop.diagnosing == diagnosis_wiring.RUNNING.held
