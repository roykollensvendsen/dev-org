"""Time each gate of ``dev-org check`` and journal them as one record (issue #5862).

The delivery measured the whole check as one step, so the fixed time could
not be split into lint, typing and the test runs. Each gate's seconds are
kept as it runs, passed or failed, and written once at the end, even when the
check fails or is ended by SIGTERM; a check killed outright writes nothing.
"""

from __future__ import annotations

import contextlib
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow import check_gates
from dev_org.foundation.state import trace_file

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable, Iterator


class GateTimer:
    """The gates a check ran so far, each with its seconds and whether it passed."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        """Start with no gates; ``clock`` gives the seconds each gate is timed by."""
        self._clock = clock
        self.gates: list[dict[str, object]] = []
        self._seconds: list[float] = []
        self._passed: list[bool] = []

    @contextlib.contextmanager
    def timed(self, command: str) -> Iterator[None]:
        """Time one gate; it counts as failed unless its body ends normally."""
        started = self._clock()
        passed = False
        try:
            yield
            passed = True
        finally:
            seconds = round(self._clock() - started, 2)
            name = check_gates.gate_name(command)
            self.gates.append({"gate": name, "command": command, "seconds": seconds, "passed": passed})
            self._seconds.append(seconds)
            self._passed.append(passed)

    def record(self, *, tests: list[str]) -> dict[str, object]:
        """The one ``check.gates_timed`` record for this check."""
        return {
            "event_type": check_gates.GATES_TIMED_EVENT,
            "source": "dev-org",
            "occurred_at": datetime.now(UTC).isoformat(),
            "payload": {
                "gates": self.gates,
                "total_s": round(sum(self._seconds), 2),
                "passed": all(self._passed),
                "tests": tests,
            },
        }


def journal(trace: pathlib.Path, timer: GateTimer, *, tests: list[str]) -> None:
    """Append the check's record to the trace; a check that ran no gate writes none.

    The write is best-effort: a trace that cannot be written never fails a check.
    """
    if not timer.gates:
        return
    with contextlib.suppress(OSError):
        trace_file.append_record(trace, timer.record(tests=tests))


__all__ = ["GateTimer", "journal"]
