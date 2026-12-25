"""The loop's event sink, with every unexplained failure sent to a diagnosis (t-GH-2026).

The failure diagnosis policy (``dev_org.core.failure_diagnosis``) starts one
session per unexplained failure, but only once a caller hands it an engine
and the trace. This seam is that caller: it chooses the Claude Code engine
(ADR-DEV-012), gives the policy the diagnoses already in the trace so a
restart repeats none, and puts every event the loop journals in front of it.

A session runs for minutes, so the events go to one worker thread in order;
the loop's own sink returns at once, and the policy never runs on two threads.
"""

from __future__ import annotations

import json
import queue
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol

from dev_org.core import attempt_claim
from dev_org.core.failure_diagnosis import FailureDiagnosis

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

    from dev_org.core.failure_diagnosis import DiagnosisEngine

Sink = Callable[[str, dict[str, object]], None]
Run = Callable[[Callable[[], None]], None]

#: The trace event that records a diagnosis that broke before it could end.
BROKE = "failure.diagnosis_broke"


def _now() -> str:
    return datetime.now(UTC).isoformat()


def trace_records(path: Path) -> Iterator[dict[str, object]]:
    """The readable records of a trace file; nothing when it cannot be read."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict):
            yield record


class InOrder:
    """One daemon thread that runs the jobs it is given, one after another."""

    def __init__(self) -> None:
        """Start with no thread; the first job starts it."""
        self._jobs: queue.Queue[Callable[[], None]] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def __call__(self, job: Callable[[], None]) -> None:
        """Queue a job, and start the thread if it is not running."""
        self._jobs.put(job)
        with self._lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._work, name="failure-diagnosis", daemon=True)
                self._thread.start()

    def _work(self) -> None:
        while True:
            self._jobs.get()()


class DeliveryBoard(Protocol):
    """What the deferral needs from the board host: an issue's open delivery pull request."""

    def open_pr_for_issue(self, external_id: str) -> dict[str, object] | None:
        """The open PR on a ``devorg/<n>-`` branch of the issue, or None."""
        ...


def delivery_holder(board: Callable[[], DeliveryBoard], claims: Path) -> Callable[[str], str]:
    """Name what already delivers an issue: its live claim or its open delivery PR (issue #4237).

    ``board`` opens the board host only when a claim does not already answer.
    A board that cannot be read names nothing, so the diagnosis still runs.
    """

    def holder(issue: str) -> str:
        claim = attempt_claim.live_holder(claims, f"GH-{issue}")
        if claim is not None:
            return f"the live claim of attempt {claim.attempt_id}"
        try:
            pr = board().open_pr_for_issue(f"GH-{issue}")
        except OSError, RuntimeError, ValueError:
            # An unreadable board must not cost the failure its diagnosis.
            return ""
        return f"PR #{pr.get('number')}" if pr else ""

    return holder


def diagnosis_for(
    on_event: Sink,
    engine: DiagnosisEngine,
    readiness: Callable[[str], Sequence[str]] | None = None,
    delivering: Callable[[str], str] | None = None,
) -> FailureDiagnosis:
    """The policy with the engine the caller chose, journaling to the loop's sink.

    ``readiness`` gives the reasons an issue the session filed is not ready (issue #2133).
    ``delivering`` names a delivery already under way on an issue, so the diagnosis opens no PR (issue #4237).
    """
    return FailureDiagnosis(engine, on_event, readiness=readiness, delivering=delivering)


def diagnosing_sink(
    diagnosis: FailureDiagnosis,
    trace: Path,
    *,
    run: Run | None = None,
    today: Callable[[], str] = _now,
) -> Sink:
    """The loop's sink, which also hands each journaled event to the diagnosis.

    The sink journals through the diagnosis's own ``on_event``. ``run`` takes
    each diagnosis step; by default one worker thread, so the loop does not
    wait for a session. A test passes a function that runs it now.
    """
    on_event = diagnosis.on_event
    diagnosis.remember(trace_records(trace))
    watch = diagnosis.watching(lambda _name, _payload: None, today)
    runner: Run = InOrder() if run is None else run

    def step(name: str, payload: dict[str, object]) -> None:
        try:
            watch(name, payload)
        except (OSError, RuntimeError, ValueError, TypeError) as error:
            # A broken diagnosis is journaled, and never stops the loop.
            on_event(BROKE, {"event": name, "error": str(error)[:300]})

    def sink(name: str, payload: dict[str, object]) -> None:
        on_event(name, payload)
        runner(lambda: step(name, payload))

    return sink
