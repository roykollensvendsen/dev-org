"""Put the repeat guard in front of the loop's deliveries and steps (issue #2027).

The guard (issue #1957) only holds the policy: three identical bad endings of
one step on one subject stop that step and file one "A step repeats" issue.
This seam is where the command hands it to the loop, so the core keeps
knowing only callables (ADR-DEV-012):

- each delivery is asked about before it is picked, and a raising delivery
  counts one bad ending for its issue;
- each loop step (the merge pass, the blockage check, the split proposals)
  is asked about before it runs, and a raising step counts one bad ending;
- every trace event the guard knows as a failed step is counted too.

A refused step is not run; ``repeat.skipped`` names it and the stop's reason.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Protocol, TypeVar

from dev_org.core.board.loop.repeat_guard import STEPS, Attempt, RepeatGuard, attempt_from_record, normalise

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from pathlib import Path

    from dev_org.core.board.loop.board_loop.loop import BoardLoop
    from dev_org.model.board.board import BoardIssue

    #: The loop's event sink: an event type and its payload.
    Sink = Callable[[str, dict[str, object]], None]

T = TypeVar("T")

#: The step name a delivery is counted under.
DELIVERY = "delivery"

#: The loop's optional steps the guard sits in front of.
LOOP_STEPS = ("merge_pass", "blockage_check", "propose_splits")


class MainIssueBoard(Protocol):
    """The board calls the main watch files its issues with, reused here."""

    def open_issue_titled(self, mark: str) -> str | None:
        """The open issue whose title starts with a mark."""
        ...

    def file_main_issue(self, *, title: str, body: str, labels: Sequence[str]) -> str:
        """File a priority-1 issue; return its number."""
        ...


class FilingBoard:
    """The guard's issue gateway over a board that files the main watch's issues."""

    def __init__(self, board: Callable[[], MainIssueBoard]) -> None:
        """Hold the factory for the board, opened at the first issue only."""
        self._board = board

    def open_issue_titled(self, mark: str) -> str | None:
        """The open issue whose title starts with the mark."""
        return self._board().open_issue_titled(mark)

    def file_repeat_issue(self, *, title: str, body: str, labels: tuple[str, ...]) -> str:
        """File the guard's issue through the board's own filing call."""
        return self._board().file_main_issue(title=title, body=body, labels=labels)


class NotFiling:
    """A gateway that files nothing, for the dry run's replay of the trace."""

    def open_issue_titled(self, mark: str) -> str | None:
        """Nothing is open for a replay."""
        del mark
        return None

    def file_repeat_issue(self, *, title: str, body: str, labels: tuple[str, ...]) -> str:
        """Pretend to file; the dry run says what would happen."""
        del title, body, labels
        return "(not filed: dry run)"


def issue_subject(issue: BoardIssue) -> str:
    """The subject a delivery of an issue is counted under, as the trace names it."""
    return f"issue:{issue.external_id}"


def step_subject(step: str) -> str:
    """The subject a loop step with no subject of its own is counted under."""
    return f"step:{step}"


class LoopGuard:
    """The repeat guard as the loop meets it: a sink, a selection and step wrappers."""

    def __init__(self, guard: RepeatGuard) -> None:
        """Hold the guard every wrapper asks and counts with."""
        self.guard = guard

    def _skipped(self, step: str, subject: str) -> None:
        self.guard.on_event(
            "repeat.skipped",
            {"step": step, "subject": subject, "reason": f"stopped after {self.guard.limit} same endings"},
        )

    def _issue_stopped(self, issue: BoardIssue) -> bool:
        subject = issue_subject(issue)
        steps = (DELIVERY, *STEPS)
        return any(not self.guard.allowed(step, subject) for step in steps)

    def sink(self, on_event: Sink) -> Sink:
        """The loop's event sink, counting each event the guard knows as a failed step."""

        def emit(event_type: str, payload: dict[str, object]) -> None:
            on_event(event_type, payload)
            attempt = attempt_from_record({"event_type": event_type, "payload": payload})
            # A failure with no subject of its own (a failed merge pass) is counted by its step wrapper.
            if attempt is None or attempt.subject == step_subject(event_type):
                return
            if self.guard.allowed(attempt.step, attempt.subject, attempt.state):
                self.guard.record(attempt)

        return emit

    def selecting(self, select: Callable[..., BoardIssue | None]) -> Callable[..., BoardIssue | None]:
        """The loop's selection with every issue whose delivery the guard stopped left out."""

        def _select(issues: list[BoardIssue], **kwargs: object) -> BoardIssue | None:
            kept = []
            for issue in issues:
                if self._issue_stopped(issue):
                    self._skipped(DELIVERY, issue_subject(issue))
                else:
                    kept.append(issue)
            return select(kept, **kwargs)

        return _select

    def delivering(self, deliver: Callable[[BoardIssue], T]) -> Callable[[BoardIssue], T]:
        """The loop's delivery, counting one bad ending for its issue each time it raises."""

        def _deliver(issue: BoardIssue) -> T:
            try:
                return deliver(issue)
            except Exception as error:
                self.guard.record(Attempt(DELIVERY, issue_subject(issue), normalise(str(error))))
                raise

        return _deliver

    def step(self, name: str, run: Callable[[], T] | None) -> Callable[[], T | None] | None:
        """A loop step the guard asks about first; a raising run counts one bad ending."""
        if run is None:
            return None
        subject = step_subject(name)

        def _run() -> T | None:
            if not self.guard.allowed(name, subject):
                self._skipped(name, subject)
                return None
            try:
                return run()
            except Exception as error:
                self.guard.record(Attempt(name, subject, normalise(str(error))))
                raise

        return _run


def for_loop(on_event: Sink, board: Callable[[], MainIssueBoard]) -> LoopGuard:
    """The loop's guard: it journals on the loop's sink and files through the board."""
    return LoopGuard(RepeatGuard(FilingBoard(board), on_event))


def guard_loop(loop: BoardLoop, guard: LoopGuard) -> None:
    """Put the guard in front of the loop's delivery, selection and steps."""
    loop.deliver = guard.delivering(loop.deliver)
    loop.select_fn = guard.selecting(loop.select_fn)
    for name in LOOP_STEPS:
        setattr(loop, name, guard.step(name, getattr(loop, name)))


def _records(trace: Path) -> Iterable[Mapping[str, object]]:
    if not trace.exists():
        return
    with trace.open(encoding="utf-8") as lines:
        for line in lines:
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict):
                yield record


def dry_run_lines(trace: Path) -> Sequence[str]:
    """What the guard would refuse now, replayed from the trace without filing."""
    guard = RepeatGuard(NotFiling(), lambda _event, _payload: None)
    return [
        f"  repeat guard refuses {stop.step} on {stop.subject}: "
        f"the same outcome {stop.count} times ({stop.outcome or 'no outcome given'})"
        for stop in guard.replay(_records(trace))
    ]
