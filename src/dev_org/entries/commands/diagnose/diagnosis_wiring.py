"""The loop's event sink, with every unexplained failure sent to a diagnosis (t-GH-2026).

The failure diagnosis policy (``dev_org.core.delivery.failures.failure_diagnosis``) starts one
session per unexplained failure, but only once a caller hands it an engine
and the trace. This seam is that caller: it chooses the Claude Code engine
(ADR-DEV-012), gives the policy the diagnoses already in the trace so a
restart repeats none, and puts every event the loop journals in front of it.

A session runs for minutes, so the events go to one worker thread in order;
the loop's own sink returns at once, and the policy never runs on two threads.
"""

from __future__ import annotations

import contextlib
import functools
import json
import os
import queue
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Protocol

from dev_org.core.board.loop.repeat_guard import attempt_from_record
from dev_org.core.delivery.attempts import attempt_claim
from dev_org.core.delivery.failures.failure_diagnosis import (
    DAILY_LIMIT,
    FailureDiagnosis,
    issue_of,
    known_issue,
    linked_issues,
    parse_daily_limit,
    passing,
)
from dev_org.foundation.state import forms
from dev_org.service import settings

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from dev_org.core.delivery.failures.failure_diagnosis import DiagnosisEngine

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

    def __init__(self, name: str = "failure-diagnosis") -> None:
        """Start with no thread; the first job starts it, under ``name``."""
        self._name = name
        self._jobs: queue.Queue[Callable[[], None]] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def __call__(self, job: Callable[[], None]) -> None:
        """Queue a job, and start the thread if it is not running."""
        self._jobs.put(job)
        with self._lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._work, name=self._name, daemon=True)
                self._thread.start()

    def _work(self) -> None:
        while True:
            self._jobs.get()()


#: What a running diagnosis is called in the loop's skip reasons (issue #5437).
SESSION = "failure-diagnosis session"


class RunningDiagnoses:
    """The issues a failure-diagnosis session works on now (issue #5437).

    An issue counts from the moment its failure is journaled, while the
    session waits in line too, until the session ends. The loop reads it
    to keep the issue's expected files taken in that gap, when neither a
    lane nor a pull request nor a branch holds them.
    """

    def __init__(self) -> None:
        """Start with no diagnosis running."""
        self._counts: dict[str, int] = {}
        self._lock = threading.Lock()

    def begin(self, issue: str) -> None:
        """Note one more diagnosis of ``issue``, by its bare number."""
        with self._lock:
            self._counts[issue] = self._counts.get(issue, 0) + 1

    def end(self, issue: str) -> None:
        """Note that one diagnosis of ``issue`` ended."""
        with self._lock:
            left = self._counts.get(issue, 0) - 1
            if left > 0:
                self._counts[issue] = left
            else:
                self._counts.pop(issue, None)

    def held(self) -> dict[str, str]:
        """Each issue a diagnosis runs for, to what holds it."""
        with self._lock:
            return dict.fromkeys(self._counts, SESSION)


#: The diagnoses of this process, which the loop's wiring hands the loop.
RUNNING = RunningDiagnoses()


def diagnosed_issue(name: str, payload: dict[str, object]) -> str:
    """The issue whose failure this event hands a diagnosis, or empty when it hands none."""
    record = {"event_type": name, "payload": payload}
    attempt = attempt_from_record(record)
    if attempt is None or passing(attempt.outcome):
        return ""
    return issue_of(record)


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


class DiagnosisPrBoard(DeliveryBoard, Protocol):
    """What the second-diagnosis check needs: open PRs and the last merged ones, with their bodies."""

    def list_open_prs(self) -> list[dict[str, object]]:
        """The open PRs, each with ``number``, ``title``, ``body`` and ``branch``."""
        ...

    def recently_merged_prs(self) -> list[dict[str, object]]:
        """The last merged PRs, each with those keys and ``merged_at``."""
        ...


#: How long a merged diagnosis PR still answers for its test (issue #5470).
RECENT = timedelta(hours=2)

#: The branch prefix every diagnosis pushes its fix to.
DIAGNOSIS_BRANCH = "devorg/diagnosis-"


def _recent(pr: Mapping[str, object], now: datetime) -> bool:
    """Whether a PR is open, or was merged within ``RECENT`` of ``now``."""
    merged = str(pr.get("merged_at") or "")
    if not merged:
        return True
    try:
        return now - datetime.fromisoformat(merged) <= RECENT
    except ValueError:
        return False


def _names_a_test(pr: Mapping[str, object], tests: Sequence[str]) -> bool:
    """Whether a diagnosis PR's title or body names one of ``tests``, as given."""
    if not str(pr.get("branch") or "").startswith(DIAGNOSIS_BRANCH):
        return False
    text = f"{pr.get('title') or ''}\n{pr.get('body') or ''}"
    return any(test in text for test in tests)


def fixing_pr(
    board: Callable[[], DiagnosisPrBoard], now: Callable[[], datetime] = lambda: datetime.now(UTC)
) -> Callable[[Sequence[str]], str]:
    """Name the open or just-merged diagnosis PR that already names a failing test (issue #5470).

    A board that cannot be read names nothing, so the diagnosis still runs.
    """

    def find(tests: Sequence[str]) -> str:
        try:
            host = board()
            prs = [*host.list_open_prs(), *host.recently_merged_prs()]
        except OSError, RuntimeError, ValueError:
            return ""
        when = now()
        found = [pr for pr in prs if _recent(pr, when) and _names_a_test(pr, tests)]
        return str(found[0].get("number")) if found else ""

    return find


class CauseBoard(DiagnosisPrBoard, Protocol):
    """What the known-cause check needs: a PR's comments and the open issues with their bodies."""

    def issue_comments(self, external_id: str) -> list[str]:
        """Every comment body of an issue or pull request, oldest first."""
        ...

    def fetch_changes(self) -> list[dict[str, object]]:
        """The open issues, each with ``external_id`` and ``body``."""
        ...


def _own_issue(branch: str) -> str:
    """The issue a ``devorg/<n>-`` delivery branch names, or empty."""
    head = branch.removeprefix("devorg/").split("-", 1)[0]
    return head if branch.startswith("devorg/") and head.isdigit() else ""


def cause_issue(board: Callable[[], CauseBoard]) -> Callable[[str, Sequence[str]], str]:
    """Name the open issue that already carries a red PR's cause, by the files it names (issue #5508).

    The issues the PR's body and comments link come first. The PR's own
    issue, and every open PR, never count. A board that cannot be read names
    nothing, so the diagnosis files as before.
    """

    def find(pr: str, files: Sequence[str]) -> str:
        try:
            host = board()
            prs = host.list_open_prs()
            comments = host.issue_comments(f"GH-{pr}")
            issues = host.fetch_changes()
        except OSError, RuntimeError, ValueError:
            return ""
        mine = [open_pr for open_pr in prs if str(open_pr.get("number")) == pr]
        skip = {pr, *(str(open_pr.get("number")) for open_pr in prs)}
        skip |= {_own_issue(str(open_pr.get("branch") or "")) for open_pr in mine}
        linked = linked_issues([*(str(open_pr.get("body") or "") for open_pr in mine), *comments], skip)
        return known_issue(files, linked, issues, skip)

    return find


#: The name a running diagnosis's claim gives in the loop's skip reasons (issue #5438).
DIAGNOSIS_HOLDER = "a flow diagnosis session"


@contextlib.contextmanager
def _claimed(root: Path, issue: str) -> Iterator[object]:
    """Hold issue ``issue``'s diagnosis claim while the block runs; a claim held elsewhere is left alone."""
    attempt_id = f"diagnosis-{issue}-{os.getpid()}"
    try:
        claim = attempt_claim.take(root, external_id=f"GH-{issue}", attempt_id=attempt_id)
    except attempt_claim.ClaimRefusedError:
        claim = None  # another live diagnosis already holds the issue for the loop
    try:
        yield claim
    finally:
        if claim is not None:
            attempt_claim.release(claim)


def claim_hold(root: Path) -> Callable[[str], contextlib.AbstractContextManager[object]]:
    """A hold that claims an issue in ``root`` while its diagnosis session runs (issue #5438).

    The claim names this process, so a loop that crashes leaves a claim that no longer blocks.
    """
    return functools.partial(_claimed, root)


def diagnosing(
    root: Path | None = None, *, alive: Callable[[int], bool] = attempt_claim.pid_alive
) -> dict[str, str]:
    """The issues a live diagnosis session holds, by bare number, each naming the session (issue #5438).

    A claim whose process is gone, as after a crash, holds nothing.
    """
    folder = forms.diagnosis_claims_dir() if root is None else root
    held: dict[str, str] = {}
    for path in sorted(folder.glob("*.json")):
        claim = attempt_claim.live_holder(folder, path.stem, alive=alive)
        if claim is not None:
            held[claim.external_id.removeprefix("GH-")] = f"{DIAGNOSIS_HOLDER}, process {claim.pid}"
    return held


def outside_claims() -> dict[str, str]:
    """The issues a live attempt outside this loop's process claims, to its claim (BOARD-R48)."""
    return attempt_claim.outside_holders(forms.claims_dir(), own_pid=os.getpid())


def held_with(held: Callable[[], Mapping[str, str]]) -> Callable[[], dict[str, str]]:
    """The loop's held issues: those ``held`` names, an outside claim or a diagnosis holds (issue #5438)."""
    return lambda: {**outside_claims(), **held(), **diagnosing()}


def daily_limit(path: Path | None = None) -> int:
    """The settings' ``[flow] diagnoses_per_day`` (issue #4828); a file or value it cannot read keeps 30."""
    try:
        return parse_daily_limit((path or settings.PROJECT_SETTINGS_FILE).read_text(encoding="utf-8"))
    except OSError, ValueError:
        return DAILY_LIMIT


def diagnosis_for(
    on_event: Sink,
    engine: DiagnosisEngine,
    readiness: Callable[[str], Sequence[str]] | None = None,
    limit: int | None = None,
    board: Callable[[], CauseBoard] | None = None,
) -> FailureDiagnosis:
    """The policy with the engine the caller chose, journaling to the loop's sink.

    ``readiness`` gives the reasons an issue the session filed is not ready (issue #2133).
    ``board`` opens the board host. With it, a delivery already under way gets the cause as a comment
    (issue #4237), and a test a diagnosis PR already names gets no second session (issue #5470).
    ``limit`` is the sessions a day; without one the settings' ``[flow] diagnoses_per_day`` decides.
    """
    per_day = daily_limit() if limit is None else limit
    delivering = None if board is None else delivery_holder(board, forms.claims_dir())
    policy = FailureDiagnosis(engine, on_event, per_day, readiness=readiness, delivering=delivering)
    # A running session claims its issue, so the loop starts nothing on its files (issue #5438).
    policy.hold = claim_hold(forms.diagnosis_claims_dir())
    policy.fixing = None if board is None else fixing_pr(board)
    # A red PR whose cause an open issue carries gets a comment there, not a second issue (issue #5508).
    policy.known = None if board is None else cause_issue(board)
    return policy


def diagnosing_sink(
    diagnosis: FailureDiagnosis,
    trace: Path,
    *,
    run: Run | None = None,
    today: Callable[[], str] = _now,
    running: RunningDiagnoses = RUNNING,
) -> Sink:
    """The loop's sink, which also hands each journaled event to the diagnosis.

    The sink journals through the diagnosis's own ``on_event``. ``run`` takes
    each diagnosis step; by default one worker thread, so the loop does not
    wait for a session. A test passes a function that runs it now.
    ``running`` holds a failed issue from its failure until its diagnosis ends (issue #5437).
    """
    on_event = diagnosis.on_event
    diagnosis.remember(trace_records(trace))
    watch = diagnosis.watching(lambda _name, _payload: None, today)
    runner: Run = InOrder() if run is None else run

    def step(name: str, payload: dict[str, object], issue: str) -> None:
        try:
            watch(name, payload)
        except (OSError, RuntimeError, ValueError, TypeError) as error:
            # A broken diagnosis is journaled, and never stops the loop.
            on_event(BROKE, {"event": name, "error": str(error)[:300]})
        finally:
            if issue:
                running.end(issue)

    def sink(name: str, payload: dict[str, object]) -> None:
        on_event(name, payload)
        issue = diagnosed_issue(name, payload)
        if issue:
            running.begin(issue)  # before the loop's next look, so no pick slips in
        runner(lambda: step(name, payload, issue))

    return sink
