"""Every end of the loop process says why on the trace (issue #1826).

The loop used to end without a word when a signal it did not handle, or a
crash, took it down. :class:`StopReasons` routes the stop signals to a
graceful stop and remembers which one came, and :meth:`StopReasons.run`
writes ``loop.started`` when the run begins, so a reader can tell this run's
events from the last one's (CLI-R46), and one ``loop.stopped`` record with
the reason however the run ends: a
stop marker, a drain after a new rig, a signal, or a crash with the last
lines of its traceback. :func:`exit_noted` leaves the process's exit code
where the watch reads it before it starts the next loop.
"""

from __future__ import annotations

import contextlib
import os
import signal
import time
import traceback
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol

from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

#: A start and its stop carry the same process id: a draining loop stops after the next one started.
STARTED_EVENT = "loop.started"
STOPPED_EVENT = "loop.stopped"

#: The signals that ask the loop to stop at its next boundary.
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)

#: The reasons a stop request caused, whose record names who asked (LOG-R26).
ASKED_REASONS = frozenset({"stop marker", "drain after a new rig"})

#: How many traceback lines a crash's reason keeps.
TRACEBACK_LINES = 6


class StoppableLoop(Protocol):
    """The part of the board loop a stop reason reads."""

    @property
    def on_draining(self) -> object:
        """The drain hook; one that handed off marks a drain after a new rig."""

    def request_stop(self) -> None:
        """Ask the loop to stop at the next boundary."""

    @property
    def requested_stop(self) -> bool:
        """Whether a stop was asked for, here or by the marker."""


def crash_reason(error: BaseException) -> str:
    """The crash's reason: its type, message and the last lines of its traceback."""
    lines = "".join(traceback.format_exception(error)).strip().splitlines()
    return "crash: " + " | ".join(line.strip() for line in lines[-TRACEBACK_LINES:])


class StopReasons:
    """Remember why the loop stops and write it on the trace once."""

    def __init__(
        self,
        loop: StoppableLoop,
        emit: Callable[[str, dict[str, object]], None],
        *,
        clock: Callable[[], float] = time.monotonic,
        requester: Callable[[], dict[str, object]] | None = None,
        lost: Callable[[], dict[str, object] | None] | None = None,
    ) -> None:
        """Bind the reasons to one loop, one trace, one clock and the reader of who asked.

        ``lost`` reads the ``loop.stopped`` payload an old loop that ended
        without a stop request never wrote, or None; it is written before
        this loop's own start (DEL-R17, issue #5888).
        """
        self.loop = loop
        self.emit = emit
        self.clock = clock
        self.requester = requester
        self.lost = lost
        #: Reads which copy of dev-org runs, for the ``loop.started`` record (DEL-R35); the caller sets it.
        self.install: Callable[[], dict[str, object]] | None = None
        self.signal_name: str | None = None

    def install_signals(self) -> None:
        """Route the stop signals to a graceful stop, noting which one came."""
        try:
            for signum in STOP_SIGNALS:
                signal.signal(signum, self.on_signal)
        except ValueError:
            # Only the main thread may set handlers; the marker stop still works.
            return

    def on_signal(self, signum: int, _frame: object) -> None:
        """Note the signal and ask the loop to stop at the next boundary."""
        self.signal_name = signal.Signals(signum).name
        self.loop.request_stop()

    def reason(self, error: BaseException | None = None) -> str:
        """Why the loop stopped, the most telling cause first."""
        if error is not None and not isinstance(error, KeyboardInterrupt):
            return crash_reason(error)
        if self.signal_name is not None:
            return f"signal {self.signal_name}"
        if error is not None:
            return "signal SIGINT"
        if getattr(self.loop.on_draining, "handed_off", False):
            return "drain after a new rig"
        if self.loop.requested_stop:
            return "stop marker"
        return "ran its cycles"

    def run(self, body: Callable[[], int]) -> int:
        """Write ``loop.started``, run the loop, and write ``loop.stopped`` however it ends."""
        started = self.clock()
        self._close_lost()
        self.emit(STARTED_EVENT, self._started_payload())
        try:
            result = body()
        except BaseException as error:
            self._stopped(self.reason(error), started)
            raise
        self._stopped(self.reason(), started)
        return result

    def _started_payload(self) -> dict[str, object]:
        """The start's payload, with the copy it runs from when a reader was given."""
        payload: dict[str, object] = {"started_by": "dev-org", "pid": os.getpid()}
        if self.install is not None:
            payload.update(self.install())
        return payload

    def _close_lost(self) -> None:
        """Write the stop a lost loop never wrote; a failed read writes nothing."""
        payload = None
        with contextlib.suppress(Exception):  # an unreadable trace never stops the start
            payload = self.lost() if self.lost is not None else None
        if payload is not None:
            self.emit(STOPPED_EVENT, payload)

    def _stopped(self, reason: str, started: float) -> None:
        """Write one ``loop.stopped`` record; a stop someone asked for names who (LOG-R26)."""
        payload: dict[str, object] = {
            "reason": reason,
            "ran_s": int(self.clock() - started),
            "last_event_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "runs_on": [],
            "pid": os.getpid(),
        }
        if self.requester is not None and reason in ASKED_REASONS:
            payload["requested_by"] = self.requester()
        self.emit(STOPPED_EVENT, payload)


def write_exit(code: int, path: Path | None = None) -> None:
    """Leave this process's exit code for the watch; a failed write is not fatal."""
    target = path or forms.loop_exit_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f"code={code}\npid={os.getpid()}\n", encoding="utf-8")
    except OSError:
        return


def exit_noted(body: Callable[[], int], path: Path | None = None) -> int:
    """Run the loop process's body and leave its exit code, a crash's as 1."""
    try:
        code = body()
    except BaseException:
        write_exit(1, path)
        raise
    write_exit(code, path)
    return code
