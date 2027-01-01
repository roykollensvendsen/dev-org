"""Ends a delivery that has gone silent, so a draining loop can exit (issue #5159).

A draining loop waits for its lanes to finish. A delivery whose thread is
blocked forever, with no journal event and no live child process, would hold
the loop, its memory and its issue's claim for good. While the loop joins its
lanes it asks the caller's :class:`SilenceWatch` how long each delivery has
been quiet; one quiet past the limit is ended as ``attempt.stalled`` and its
lane is let go. Lane threads are daemons, so a let-go thread never keeps the
process alive.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, MutableMapping
    from threading import Thread

    from dev_org.model.board.board import BoardIssue

#: How long a delivery may stay without an event and without a live child.
SILENCE_LIMIT_S = 15 * 60

#: How often the join looks at each lane again while one still runs.
SILENCE_POLL_S = 30.0

#: The trace event written for a delivery ended for its silence.
STALLED_EVENT = "attempt.stalled"


@dataclass(frozen=True)
class SilenceWatch:
    """The caller's view of a delivery's life, and its way to end one.

    ``quiet_for`` returns the seconds since the delivery's last journal
    event, or None while a child (engine, check container or command) still
    lives. ``last_step`` names the last step the delivery reached.
    ``end_stalled`` releases the claim and keeps the partial work under a
    ``partial/`` tag; it is handed the issue and that last step.
    """

    quiet_for: Callable[[BoardIssue], float | None]
    last_step: Callable[[BoardIssue], str]
    end_stalled: Callable[[BoardIssue, str], None]
    limit_s: float = SILENCE_LIMIT_S


def is_silent(watch: SilenceWatch, issue: BoardIssue) -> bool:
    """Whether the delivery has been quiet past the limit with no live child."""
    quiet = watch.quiet_for(issue)
    return quiet is not None and quiet >= watch.limit_s


def end_silent(
    watch: SilenceWatch, issue: BoardIssue, *, lane: str, emit: Callable[[str, dict[str, object]], None]
) -> None:
    """End one silent delivery: trace ``attempt.stalled``, then let the caller free it."""
    step = watch.last_step(issue)
    emit(STALLED_EVENT, {"external_id": issue.external_id, "lane": lane, "last_step": step})
    watch.end_stalled(issue, step)


def join_watching(
    threads: MutableMapping[str, Thread],
    issues: MutableMapping[str, BoardIssue],
    watch: SilenceWatch,
    *,
    emit: Callable[[str, dict[str, object]], None],
    poll_s: float | None = None,
) -> None:
    """Join every lane, ending and dropping any whose delivery went silent."""
    wait = SILENCE_POLL_S if poll_s is None else poll_s
    while threads:
        for lane, thread in list(threads.items()):
            thread.join(timeout=wait)
            issue = issues.get(lane)
            if thread.is_alive() and (issue is None or not is_silent(watch, issue)):
                continue
            if thread.is_alive() and issue is not None:
                end_silent(watch, issue, lane=lane, emit=emit)
            threads.pop(lane, None)
            issues.pop(lane, None)


__all__ = ["SILENCE_LIMIT_S", "STALLED_EVENT", "SilenceWatch", "end_silent", "is_silent", "join_watching"]
