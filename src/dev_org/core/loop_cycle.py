"""The pacing parts of one board-loop cycle (t-GH-1070).

A cycle used to start at most one delivery and ran the slow split proposal
every time, so a loop allowed four lanes kept only two busy (15 Dec). This
module holds the pieces that fix that, apart from the large loop file:

- :func:`fill_free_lanes` starts a delivery on every free lane the board
  has an eligible, non-overlapping issue for, in the same cycle.
- :class:`SplitCadence` lets the split proposal run at most once every
  :data:`SPLIT_PROPOSAL_INTERVAL_S` seconds; the cycles between skip it.
- :func:`guarded_cycle` and :func:`guarded_step` write a fault in a look,
  or in one step of it, as ``loop.cycle_failed`` naming the stage (DEL-R47).

They know only plain callables, never the loop itself, so the module graph
keeps one direction (ADR-DEV-012).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

#: The shortest gap between two split proposals: 30 minutes (t-GH-1070 AC2).
SPLIT_PROPOSAL_INTERVAL_S = 30 * 60


class SplitCadence:
    """Whether the split proposal is due this cycle, at most once per interval.

    The first ask is always due; after a due answer every ask within
    ``interval_s`` seconds of it is not, so the slow board scan stays off the
    path that starts deliveries.
    """

    def __init__(self, clock: Callable[[], float], interval_s: float = SPLIT_PROPOSAL_INTERVAL_S) -> None:
        """Bind the cadence to the loop's clock and the shortest gap between runs."""
        self._clock = clock
        self._interval_s = interval_s
        self._last_run: float | None = None

    def due(self) -> bool:
        """True when the proposal should run now; records the run when it is."""
        now = self._clock()
        if self._last_run is not None and now - self._last_run < self._interval_s:
            return False
        self._last_run = now
        return True


def fill_free_lanes[Issue](
    first: Issue,
    *,
    free_lanes: int,
    has_free_lane: Callable[[], bool],
    start: Callable[[Issue], None],
    next_pick: Callable[[], Issue | None],
) -> int:
    """Start ``first`` and then one more delivery per free lane; return the count.

    ``next_pick`` chooses again from the same look of the board, after the
    started issues joined the running account, so an issue whose files
    overlap a lane just started is left for a later cycle. At most
    ``free_lanes`` start, the lanes free when the cycle began, so a delivery
    that fails at once cannot spin through the board within one cycle. The
    filling also stops when ``has_free_lane`` says no or no issue is left.
    ``first`` is asked about too: a stop request that landed during the
    cycle's slow steps starts nothing at all (t-GH-1297).
    """
    if not has_free_lane():
        return 0
    start(first)
    started = 1
    while started < free_lanes and has_free_lane():
        chosen = next_pick()
        if chosen is None:
            break
        start(chosen)
        started += 1
    return started


def sleep_with_tick(
    sleep: Callable[[float], None],
    total: float,
    tick_interval: float,
    tick: Callable[[], None] | None,
    wake: Callable[[], bool] = lambda: False,
) -> None:
    """Sleep ``total`` seconds, running the ordering tick on its own cadence.

    ``TMUX-R23``/``TMUX-R22`` — the one session stays in order at least
    every 5 seconds even while the loop sleeps up to 60 seconds between board
    looks. ``tick`` runs at ``tick_interval`` marks through the sleep and must
    swallow its own failures (TMUX-R28). With no tick, or a non-positive
    ``tick_interval`` (``--interval 0``), this is a plain sleep, so a bounded
    one-shot run never busy-waits. ``wake`` is asked after each step and ends
    the sleep early, so a lane that frees meanwhile is filled (issue #2542).
    """
    if tick is None or tick_interval <= 0:
        sleep(total)
        return
    remaining = total
    while remaining > 0:
        tick()
        step = min(tick_interval, remaining)
        sleep(step)
        if wake():
            return
        remaining -= step


def guarded_cycle(
    cycle: Callable[[], int],
    emit: Callable[[str, dict[str, object]], None],
    *,
    passthrough: tuple[type[BaseException], ...] = (),
) -> int:
    """Run one cycle; a failure is written down as ``loop.cycle_failed``, not raised (t-GH-826).

    A single GitHub hiccup while the loop reads the board or picks (a
    timeout, unreadable JSON, a ``gh`` error) used to end the whole loop,
    which started the chain of ghost loops and restarts. Now the failure
    becomes one event naming the stage and the error, the cycle counts as
    starting nothing, and the loop goes on to its pause. An exception in
    ``passthrough`` is meant to stop the loop and is raised as before.
    """
    guard = _CycleGuard(cycle, emit, passthrough)
    with guard:
        return cycle()
    return 0  # reached only when the guard wrote the failure down


class _CycleGuard:
    """Turn any ordinary exception out of one cycle into ``loop.cycle_failed``.

    A context manager rather than an ``except`` clause: it lets through what
    is not an ordinary ``Exception`` (an interrupt, a system exit) and every
    type in ``passthrough``, and swallows the rest after writing them down.
    """

    def __init__(
        self,
        cycle: Callable[[], int],
        emit: Callable[[str, dict[str, object]], None],
        passthrough: tuple[type[BaseException], ...],
    ) -> None:
        """Keep the cycle (for naming the stage), the event sink and the types to let through."""
        self._cycle = cycle
        self._emit = emit
        self._passthrough = passthrough

    def __enter__(self) -> None:
        """Start guarding; nothing to set up."""

    def __exit__(self, _type: object, error: BaseException | None, _tb: object) -> bool:
        """Write down an ordinary failure and swallow it; let anything else through."""
        if not isinstance(error, Exception) or isinstance(error, self._passthrough):
            return False
        payload: dict[str, object] = {
            "stage": _failed_stage(error, self._cycle),
            "error": str(error) or repr(error),
        }
        self._emit("loop.cycle_failed", payload)
        return True


class StageError(Exception):
    """A fault from a named step inside a larger one, so the look's record names that step (issue #5551)."""

    def __init__(self, stage: str, error: Exception) -> None:
        """Keep the inner step's name and say the inner error's words."""
        super().__init__(str(error) or repr(error))
        self.stage = stage


def in_stage[T](stage: str, step: Callable[[], T]) -> T:
    """Run ``step``; an ordinary fault out of it comes back as a :class:`StageError` naming ``stage``."""
    try:
        return step()
    except StageError:
        raise
    except Exception as error:
        raise StageError(stage, error) from error


def look_step_failed(stage: str, error: Exception, emit: Callable[[str, dict[str, object]], None]) -> None:
    """Write one ``loop.cycle_failed`` for a step of a look that raised (DEL-R47, issue #5551).

    The stage is the step's own name, or the inner step a :class:`StageError`
    names. Such a fault never counts as a failed look: the look still picked,
    so the pause between looks stays as it was.
    """
    named = error.stage if isinstance(error, StageError) else stage
    emit("loop.cycle_failed", {"stage": named, "error": str(error) or repr(error)})


def guarded_step(
    stage: str, step: Callable[[], object], emit: Callable[[str, dict[str, object]], None]
) -> None:
    """Run one step of a look; an ordinary fault is written down by :func:`look_step_failed`, never raised.

    An interrupt or a system exit is not an ordinary fault, so it still ends the loop.
    """
    with _StepGuard(stage, emit):
        step()


class _StepGuard:
    """Write down an ordinary fault out of one step of a look, and let anything else through."""

    def __init__(self, stage: str, emit: Callable[[str, dict[str, object]], None]) -> None:
        """Keep the step's name and the event sink."""
        self._stage = stage
        self._emit = emit

    def __enter__(self) -> None:
        """Start guarding; nothing to set up."""

    def __exit__(self, _type: object, error: BaseException | None, _tb: object) -> bool:
        """Swallow an ordinary fault after writing it down; an interrupt goes on up."""
        if not isinstance(error, Exception):
            return False
        look_step_failed(self._stage, error, self._emit)
        return True


#: The longest pause between two looks while looks keep failing: 10 minutes (t-GH-827 AC1).
MAX_FAILURE_PAUSE_S = 10 * 60

#: How many looks failing in a row make the loop write ``loop.unhealthy`` (t-GH-827 AC2).
UNHEALTHY_AFTER = 30


class CycleBackoff:
    """Slow the loop down while its looks keep failing, and say so after many (t-GH-827).

    A lasting fault (GitHub down, a lost token) would otherwise fail a look
    every pause for hours. The first failed look keeps the ordinary pause;
    each further one in a row doubles it, up to ``cap_s``. The
    ``unhealthy_after``-th failure in a row writes ``loop.unhealthy`` once,
    and the loop still never exits on its own. A look that does not fail
    resets the count and the pause.
    """

    def __init__(
        self,
        emit: Callable[[str, dict[str, object]], None],
        interval_s: float,
        *,
        cap_s: float = MAX_FAILURE_PAUSE_S,
        unhealthy_after: int = UNHEALTHY_AFTER,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """Bind the event sink, the ordinary pause, the cap and the unhealthy threshold."""
        self._emit = emit
        self._interval_s = interval_s
        self._cap_s = cap_s
        self._unhealthy_after = unhealthy_after
        self._clock = clock
        self.in_a_row = 0
        self._since: datetime | None = None

    @property
    def pause_s(self) -> float:
        """The pause before the next look: doubled per failure after the first, capped."""
        if self.in_a_row <= 1:
            return self._interval_s
        doubled = self._interval_s * float(2 ** min(self.in_a_row - 1, 32))
        return max(self._interval_s, min(doubled, self._cap_s))

    def run(self, cycle: Callable[[], int], *, passthrough: tuple[type[BaseException], ...] = ()) -> int:
        """Run one guarded cycle and account whether it failed; return how many deliveries it started."""
        failed = False

        def record(kind: str, payload: dict[str, object]) -> None:
            nonlocal failed
            if kind == "loop.cycle_failed":
                failed = True
                payload = self._count_failure(payload)
            self._emit(kind, payload)
            if failed and self.in_a_row == self._unhealthy_after and self._since is not None:
                since_at = self._since.isoformat()
                self._emit("loop.unhealthy", {"in_a_row": self.in_a_row, "since_at": since_at})

        started = guarded_cycle(cycle, record, passthrough=passthrough)
        if not failed:
            self.in_a_row = 0
            self._since = None
        return started

    def _count_failure(self, payload: dict[str, object]) -> dict[str, object]:
        """Count one more failure in a row, add it and the next pause to the payload."""
        self.in_a_row += 1
        if self._since is None:
            self._since = self._clock()
        return {**payload, "in_a_row": self.in_a_row, "pause_s": self.pause_s}


def _failed_stage(error: BaseException, cycle: Callable[[], int]) -> str:
    """The name of the step the cycle was running when ``error`` was raised.

    The step is the function the cycle itself called, read from the
    traceback, such as ``_select_candidate``; ``cycle`` when the cycle
    raised in its own body. A helper whose name starts with the cycle's
    name, such as ``_cycle_pick``, counts as the cycle's body (t-GH-2467).
    """
    cycle_name = getattr(cycle, "__name__", "cycle")
    frames = []
    tb = error.__traceback__
    while tb is not None:
        frames.append(tb.tb_frame.f_code.co_name)
        tb = tb.tb_next
    body = [n for n, name in enumerate(frames) if name.startswith(cycle_name)]
    if body and body[-1] + 1 < len(frames):
        return frames[body[-1] + 1].lstrip("_")
    return "cycle"
