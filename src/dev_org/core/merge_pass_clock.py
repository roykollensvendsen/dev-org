"""Time each kind of step inside one merge pass, so a slow pass names its slow step (issue #4404).

A pass that takes eighteen minutes pushes the next one back. The merge timer
opens a :class:`PassClock` around each pass; the wiring wraps each step kind
(CI rerun, hand-back, conflict repair, arm) with :func:`timed`. A step's
seconds are its own: time spent in a step nested inside it counts for the
inner kind only. A step run with no pass clock open records nothing, so a
single look outside the timer is unchanged.
"""

from __future__ import annotations

import contextvars
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

#: A single step longer than this is named in the pass's record.
SLOW_STEP_S = 60.0


@dataclass
class PassClock:
    """The seconds one pass spent per step kind, its slow steps and its open pull requests."""

    clock: Callable[[], float] = time.monotonic
    seconds: dict[str, float] = field(default_factory=dict)
    slow: list[dict[str, object]] = field(default_factory=list)
    open_prs: int | None = None
    #: For each step still running, the seconds its nested steps took so far.
    nested: list[float] = field(default_factory=list)

    def begin(self) -> float:
        """Start a step; the answer is its start on this clock."""
        self.nested.append(0.0)
        return self.clock()

    def end(self, kind: str, start: float) -> None:
        """Count the step's own seconds for ``kind`` and its whole length for the step around it."""
        elapsed = self.clock() - start
        own = elapsed - self.nested.pop()
        self.seconds[kind] = round(self.seconds.get(kind, 0.0) + own, 3)
        if own > SLOW_STEP_S:
            self.slow.append({"kind": kind, "seconds": round(own, 3)})
        if self.nested:
            self.nested[-1] += elapsed


_CURRENT: contextvars.ContextVar[PassClock | None] = contextvars.ContextVar("merge_pass_clock", default=None)


def opened(pass_clock: PassClock) -> contextvars.Token[PassClock | None]:
    """Make ``pass_clock`` the one the steps of this thread report to."""
    return _CURRENT.set(pass_clock)


def closed(token: contextvars.Token[PassClock | None]) -> None:
    """Stop reporting to the pass clock :func:`opened` set."""
    _CURRENT.reset(token)


def note_open_prs(count: int) -> None:
    """Record how many open pull requests the running pass read."""
    current = _CURRENT.get()
    if current is not None:
        current.open_prs = count


def timed[T](kind: str, step: Callable[..., T]) -> Callable[..., T]:
    """``step``, its own seconds counted as ``kind`` on the running pass's clock."""

    def _timed(*args: object, **kwargs: object) -> T:
        current = _CURRENT.get()
        if current is None:
            return step(*args, **kwargs)
        start = current.begin()
        try:
            return step(*args, **kwargs)
        finally:
            current.end(kind, start)

    return _timed
