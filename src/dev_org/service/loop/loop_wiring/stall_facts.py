"""Read what the stall watch is handed: pull request facts and running attempts (issues #2677, #2682).

GitHub's list of open pull requests says neither whether the checks passed nor
whether a pull request conflicts with main, so the stall watch, whose rules
read both, never named a stuck one. This module reads them through the
gateway's own reads, one pull request at a time, and adds them to the merge
pass's snapshots under the names the watch reads: ``checks``, ``check_runs``,
``conflict``, ``hold`` and ``unfinished_checks``. The merge gates read none of
those names.

A fact that cannot be read is left out, so no rule judges the pull request on
it, and the others are still read. ``checks_unread`` says that the unfinished
checks are such a fact, so a failed read is not taken for checks that finished.
``conflict_unread`` says the same of the conflict (issue #2763).

The watch also names an attempt still recorded as running after its issue was
closed. The attempts are read from the loop's own trace, and each one's issue
state from the board. When either cannot be read the answer is None, never an
empty list, so the watch does not take a failed read for work that has ended.

The unexplained-idle lesson also builds here: the event sink that carries one
``prio:1`` lesson per idle spell no flow rule explains (epic #3611), on the
board contract the core's ``UnexplainedIdle`` reads.

The same facts tell whether dev-org is stuck: ``stuck_record`` writes one
``org.stuck`` when nothing merged for the set time while green work waits.
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from http.client import HTTPException
from typing import TYPE_CHECKING, Protocol

from dev_org.core.observe.flow.flow.unexplained_idle import UnexplainedIdle
from dev_org.core.observe.watch.stall.lesson import FAILURES as LESSON_FAILURES
from dev_org.core.observe.watch.stall.lesson import record_safely
from dev_org.core.observe.watch.stuck import STUCK
from dev_org.foundation.state.trace_records.trace import _DELIVERY_ENDS
from dev_org.model.names.labels import NEEDS_HUMAN_LABEL, label_names
from dev_org.service.loop.loop_wiring.flow_lesson import RULE as IDLE_RULE
from dev_org.service.loop.loop_wiring.trace_lines import TraceLines

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

    from dev_org.adapters.gateway.github import GitHubAdapter
    from dev_org.core.observe.flow.flow.response import LessonBoard
    from dev_org.core.observe.watch.stuck import StuckWatch

_LOG = logging.getLogger(__name__)

#: The events the unexplained-idle lesson reads; any other event only moves its clock on.
_IDLE_EVENTS = frozenset({"flow.idle", "flow.relieved", "flow.idle_ended", "loop.picked"})

#: The conclusions of a check that has finished; any other word means it still runs.
_FINISHED = frozenset(
    {
        "success",
        "neutral",
        "skipped",
        "failure",
        "cancelled",
        "timed_out",
        "action_required",
        "startup_failure",
    }
)

#: GitHub's merge state while it has not yet worked out whether a PR conflicts.
_UNKNOWN = "unknown"


def with_stall_facts(
    snapshots: Sequence[Mapping[str, object]], adapter: GitHubAdapter
) -> list[dict[str, object]]:
    """The snapshots with the checks, conflict and hold the stall watch's rules read.

    GitHub works out a merge state only when asked, and forgets it when main
    moves. A state still unknown is therefore asked for once more, after every
    other pull request has been read.
    """
    states = [_merge_status(snapshot, adapter) for snapshot in snapshots]
    return [
        {
            **snapshot,
            **_facts(snapshot, state if _known(state) else _merge_status(snapshot, adapter), adapter),
        }
        for snapshot, state in zip(snapshots, states, strict=True)
    ]


def _merge_status(snapshot: Mapping[str, object], adapter: GitHubAdapter) -> dict[str, object]:
    """The gateway's merge state and failed required checks; empty when unreadable."""
    with contextlib.suppress(Exception):  # an unread fact is left out, never guessed
        return dict(adapter.pr_merge_status(pr=str(snapshot.get("number") or "")))
    return {}


def _known(status: Mapping[str, object]) -> bool:
    """Whether GitHub has said if the pull request conflicts."""
    return str(status.get("state") or _UNKNOWN) != _UNKNOWN


def _conclusions(snapshot: Mapping[str, object], adapter: GitHubAdapter) -> dict[str, str]:
    """Each check's conclusion on the head commit; empty when unreadable or none has started."""
    head = str(snapshot.get("head_sha") or "")
    if head:
        with contextlib.suppress(Exception):  # an unread fact is left out, never guessed
            return dict(adapter.check_conclusions(sha=head))
    return {}


def _facts(
    snapshot: Mapping[str, object], status: Mapping[str, object], adapter: GitHubAdapter
) -> dict[str, object]:
    """What could be read about one pull request, under the names the watch reads."""
    facts: dict[str, object] = {}
    if NEEDS_HUMAN_LABEL in {name.lower() for name in label_names(snapshot.get("labels"))}:
        facts["hold"] = True
    if _known(status):
        facts["conflict"] = status["state"] == "dirty"
    else:
        facts["conflict_unread"] = True
    facts.update(_unfinished_facts(status))
    if status:
        facts.update(_check_facts(status, _conclusions(snapshot, adapter)))
    return facts


def _unfinished_facts(status: Mapping[str, object]) -> dict[str, object]:
    """The required checks that have not finished, or that they could not be read this pass."""
    names = status.get("unfinished_checks")
    return {"unfinished_checks": names} if isinstance(names, list) else {"checks_unread": True}


def _check_facts(status: Mapping[str, object], conclusions: Mapping[str, str]) -> dict[str, object]:
    """The check verdict and the failed required checks; nothing until every check has finished."""
    if not conclusions or not _FINISHED.issuperset(conclusions.values()):
        return {}
    failed = status.get("failed_checks")
    if isinstance(failed, list) and failed:
        # The gateway judged each check by its newest run; only a cancelled one is told apart,
        # because the watch does not call a cancelled run a failure.
        runs = [
            {"name": name, "conclusion": "cancelled" if conclusions.get(name) == "cancelled" else "failure"}
            for name in failed
        ]
        return {"checks": "FAILURE", "check_runs": runs}
    # Green counts as able to merge, so it is not said while the conflict is unknown.
    return {"checks": "SUCCESS"} if _known(status) else {}


def stuck_record(
    watch: StuckWatch,
    last_merge: datetime | None,
    snapshots: Sequence[Mapping[str, object]],
    emit: Callable[[str, dict[str, object]], None],
    now: datetime,
) -> None:
    """Write one ``org.stuck`` when nothing merged for the set time while green work waits (issue #6821).

    The snapshots carry the ``checks`` this module read, so the core's rule
    reads green from the same facts as the stall watch.
    """
    payload = watch.look(last_merge, snapshots, now)
    if payload is not None:
        emit(STUCK, payload)


def unexplained_idle_sink(
    emit: Callable[[str, dict[str, object]], None],
    board: Callable[[], LessonBoard],
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> Callable[[str, dict[str, object]], None]:
    """The event sink, plus one lesson issue for each idle spell no rule explains (epic #3611).

    The board is built at the first spell, so a loop that never idles never
    reads the GitHub App key. Each lesson records ``flow.lesson_filed`` or
    ``flow.lesson_commented``; a failed one records one ``flow.lesson_failed``
    and never stops the loop (issue #3989). The watch's own records, such as one
    ``flow.unexplained`` per spell no rule explains (issue #4347), are written
    before the lesson's. The core decides what is due; the
    caller chooses the board adapter (ADR-DEV-012).
    """
    watch: list[UnexplainedIdle] = []

    def sink(kind: str, payload: dict[str, object]) -> None:
        emit(kind, payload)
        if not watch and kind != "flow.idle":
            return
        try:
            if not watch:
                watch.append(UnexplainedIdle(board=board()))
            number = watch[0].on_event(kind if kind in _IDLE_EVENTS else "", payload, clock())
        except LESSON_FAILURES as error:
            facts = {"rule": IDLE_RULE, "subject": payload.get("blocker"), "error": str(error)[:300]}
            record_safely(emit, "flow.lesson_failed", facts)
            return
        for record_kind, record in watch[0].records:
            record_safely(emit, record_kind, record)
        watch[0].records.clear()
        if number is not None:
            done = watch[0].last
            rule = done.get("rule", IDLE_RULE)
            facts = {"rule": rule, "subject": done["subject"], "issue": f"issue #{number}"}
            record_safely(emit, f"flow.lesson_{done['action']}", facts)

    return sink


#: How far back an attempt may have started. The trace keeps attempts from
#: weeks ago that never wrote an end; they are lost records, not stalls.
WINDOW = timedelta(hours=24)

_UNREADABLE = (OSError, HTTPException, ValueError, LookupError, TypeError, AttributeError, RuntimeError)


class IssueReader(Protocol):
    """What this module needs of the board: one issue with its ``state``."""

    def read_issue(self, external_id: str) -> dict[str, object]:
        """The issue's facts, read from the board."""
        ...


@dataclass(frozen=True)
class Attempt:
    """One attempt as the trace shows it: its issue, its start, and whether it still runs."""

    id: str
    issue: int
    started_at: datetime
    running: bool = True


def _dates(since: datetime, now: datetime) -> tuple[bytes, ...]:
    """Every UTC date a record from ``since`` until just after ``now`` can carry."""
    first = since.astimezone(UTC).date()
    days = (now.astimezone(UTC).date() - first).days + 2
    return tuple(str(first + timedelta(days=n)).encode() for n in range(days))


def _parsed(line: bytes) -> dict[str, object]:
    """The record one trace line holds; empty when it holds none."""
    try:
        record = json.loads(line)
    except ValueError:
        return {}
    return record if isinstance(record, dict) else {}


def _moment(record: dict[str, object]) -> datetime | None:
    """When the record happened, or None when it does not say."""
    try:
        moment = datetime.fromisoformat(str(record.get("occurred_at")))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


class RunningAttempts:
    """The attempts one trace shows as running, read again only where the file grew.

    Each read takes only the lines appended since the last one.
    """

    def __init__(self, path: Path) -> None:
        """Nothing read yet; the first :meth:`read` goes through the whole file once."""
        self._lines = TraceLines(path)
        self._attempts: dict[str, Attempt] = {}

    def read(self, now: datetime) -> list[Attempt]:
        """The attempts started within the window that have not ended; raises when the trace is unreadable."""
        since = now - WINDOW
        dates = _dates(since, now)
        for line in self._lines.new(self._attempts.clear):
            if any(date in line for date in dates):
                self._take(_parsed(line))
        self._attempts = {key: a for key, a in self._attempts.items() if a.started_at >= since}
        return [attempt for attempt in self._attempts.values() if attempt.running]

    def _take(self, record: dict[str, object]) -> None:
        """Note the attempt a record names, and end its issue's attempts when the delivery ended."""
        found = re.fullmatch(r"t-GH-(\d+)", str(record.get("task_id") or ""))
        if found is None:
            return
        issue = int(found.group(1))
        self._note(record, issue)
        if record.get("event_type") in _DELIVERY_ENDS:
            for key, attempt in self._attempts.items():
                if attempt.issue == issue:
                    self._attempts[key] = replace(attempt, running=False)

    def _note(self, record: dict[str, object], issue: int) -> None:
        """Remember an attempt from the first record that names it."""
        named, moment = str(record.get("attempt_id") or ""), _moment(record)
        if named and moment:
            self._attempts.setdefault(named, Attempt(named, issue, moment))


def running_lanes(
    attempts: RunningAttempts, board: IssueReader, now: datetime | None = None
) -> list[dict[str, object]] | None:
    """Each running attempt with its issue's state, as the stall watch reads them; None when unreadable."""
    try:
        running = attempts.read(now or datetime.now(UTC))
        states = {issue: _issue_state(board, issue) for issue in {a.issue for a in running}}
    except _UNREADABLE as error:
        _LOG.warning("the running attempts cannot be read for the stall watch: %s", error)
        return None
    return [
        {
            "issue": attempt.issue,
            "attempt": attempt.id,
            "state": "running",
            "issue_state": states[attempt.issue],
            "started_at": attempt.started_at.isoformat(),
        }
        for attempt in running
    ]


def _issue_state(board: IssueReader, issue: int) -> str:
    """The issue's state on the board; an answer without one counts as unreadable."""
    state = str(board.read_issue(str(issue)).get("state") or "")
    if not state:
        msg = f"the board gave no state for issue #{issue}"
        raise ValueError(msg)
    return state


__all__ = [
    "WINDOW",
    "Attempt",
    "IssueReader",
    "RunningAttempts",
    "running_lanes",
    "stuck_record",
    "unexplained_idle_sink",
    "with_stall_facts",
]
