"""Put the retry gate in front of the loop's pick (issue #2029).

The gate (``dev_org.core.delivery.attempts.retry_gate``, issue #1984) holds the policy: an issue
whose last failure has no ``failure.diagnosed`` record waits, and one whose
diagnosis named a fix in a pull request waits until it merged. This seam is
where the command hands it to the loop, so the core keeps knowing only
callables (ADR-DEV-012):

- before each pick the selection reads the trace's new lines into the gate,
  and every issue the gate holds is left out and named through ``on_skip``;
- the dry run replays the trace and names each held issue with its reason.

Whether a pull request merged is asked through the ``merged`` callable the
caller chooses; a question that cannot be answered counts as not merged.
"""

from __future__ import annotations

import dataclasses
import json
from typing import TYPE_CHECKING

from dev_org.core.delivery.attempts.retry_gate import RetryGate

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence
    from pathlib import Path

    from dev_org.model.board.board import BoardIssue

    Select = Callable[..., BoardIssue | None]


def issue_number(issue: BoardIssue) -> str:
    """The bare number an issue is known by in the gate: ``GH-12`` and ``12`` give ``12``."""
    return str(issue.external_id).rsplit("-", 1)[-1]


def _parsed(lines: Iterator[str]) -> Iterator[dict[str, object]]:
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            yield record


def answering(merged: Callable[[str], bool]) -> Callable[[str], bool]:
    """``merged`` with the leading ``#`` dropped, and an unanswerable question as not merged."""

    def _merged(ref: str) -> bool:
        try:
            return bool(merged(ref.lstrip("#")))
        except OSError, RuntimeError, TypeError, ValueError:
            # An unreachable host holds the retry rather than stopping the loop.
            return False

    return _merged


class TraceGate:
    """The retry gate kept current from the trace, reading only the lines added since."""

    def __init__(self, trace: Path, merged: Callable[[str], bool]) -> None:
        """Hold the trace to follow and the caller's answer to whether a PR merged."""
        self._trace = trace
        self._merged = answering(merged)
        self._gate = RetryGate()
        self._offset = 0

    def _catch_up(self) -> None:
        try:
            size = self._trace.stat().st_size
        except OSError:
            return
        if size < self._offset:  # the trace was rotated: read it again from its start
            self._gate, self._offset = RetryGate(), 0
        with self._trace.open("rb") as handle:
            handle.seek(self._offset)
            data = handle.read()
        complete = data[: data.rfind(b"\n") + 1]  # a half-written last line waits for the next look
        self._offset += len(complete)
        for record in _parsed(iter(complete.decode("utf-8", errors="replace").splitlines())):
            self._gate.observe(record)

    def waits(self, issue: BoardIssue) -> str | None:
        """Why an issue may not be picked yet, or None when it may."""
        self._catch_up()
        return self._gate.waits(issue_number(issue), self._merged)

    def briefed(self, issue: BoardIssue) -> BoardIssue:
        """The issue with an undiagnosed failure's note at the head of its brief (issue #4828).

        When the day's diagnoses ran out, the attempt is told to find the cause first,
        with the failure's text; any other issue is handed on unchanged.
        """
        found = self._gate.last(issue_number(issue))
        if found is None or not found.capped or found.diagnosed:
            return issue
        return dataclasses.replace(issue, body=self._gate.brief(issue_number(issue), issue.body))

    def selecting(self, select: Select) -> Select:
        """The loop's selection with every issue the gate holds left out and named."""

        def _select(issues: list[BoardIssue], **kwargs: object) -> BoardIssue | None:
            on_skip = kwargs.get("on_skip")
            kept = []
            for issue in issues:
                reason = self.waits(issue)
                if reason is None:
                    kept.append(self.briefed(issue))
                elif callable(on_skip):
                    on_skip(issue, reason)
            return select(kept, **kwargs)

        return _select


def dry_run_lines(issues: Sequence[BoardIssue], trace: Path, merged: Callable[[str], bool]) -> list[str]:
    """Each open issue the retry gate holds now, with its reason, as the dry run names it."""
    gate = TraceGate(trace, merged)
    lines = []
    for issue in issues:
        reason = gate.waits(issue)
        if reason is not None:
            lines.append(f"  retry gate holds #{issue_number(issue)}: {reason}")
    return lines
