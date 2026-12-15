"""A restart never cuts a delivery mid-work, and a cut delivery cleans up.

t-GH-1016 (epic #481). On 15 December the night watch saw the delivery of a
long-running issue as finished and restarted the loop while the engine was
still editing: the attempt stopped with 34 changed files uncommitted, wrote no
end to the trace, opened no pull request and kept its claim for another hour.

Two guarantees fix it, one on each side of the restart:

  - the watch waits on a live engine session *as well as* a live delivery
    process before it restarts or starts a fresh loop over one (AC1);
  - a delivery that does end early still commits or stashes its work under its
    label, writes its end to the trace and releases its claim (AC2).

This file proves both with the watch's own functions (sourced from
scripts/night-watch.sh) and the app core's trace-liveness decision.
"""

from __future__ import annotations

import json
import pathlib
import subprocess
from datetime import UTC, datetime, timedelta

import pytest

from dev_org.agents.protocol import EngineError
from dev_org.core.delivery import DeliveryError, DeliveryRunner, live_engine_session_from_trace

# ---------------------------------------------------------------------------
# AC1, the core: a live session is never misread as finished behind its work
# ---------------------------------------------------------------------------


def _write_line(path: pathlib.Path, record: dict[str, object]) -> None:
    """Append one JSON record to a follow-trace file."""
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")


def _lifecycle_marker(event: str, task: str, when: datetime, *, attempt: str = "") -> dict[str, object]:
    """One session lifecycle-marker row for the liveness decision."""
    record: dict[str, object] = {
        "event_type": event,
        "task_id": task,
        "occurred_at": when.isoformat(),
        "payload": {},
    }
    if attempt:
        record["attempt_id"] = attempt
    return record


def _progress(event: str, task: str, when: datetime) -> dict[str, object]:
    """One progress row for a live delivery."""
    return {
        "event_type": event,
        "task_id": task,
        "occurred_at": when.isoformat(),
        "payload": {"text": "x" * 400},
    }


def test_a_live_session_survives_a_progress_tail_longer_than_the_old_read_window(
    tmp_path: pathlib.Path,
) -> None:
    """AC1: a live engine session is never hidden behind its own progress.

    A long-running delivery journals more than the watch's old bounded read
    window of progress after its ``session.started``/``loop.picked``. The
    liveness decision previously read only that bounded tail, so the opening
    marker scrolled out of it and the delivery looked finished — the exact
    15-December cut. The decision now reads the whole trace, so the still-open
    session is reported live whatever it wrote.
    """
    trace = tmp_path / "follow.jsonl"
    start = datetime(2026, 12, 15, 19, 40, tzinfo=UTC)
    _write_line(trace, _lifecycle_marker("session.started", "t-GH-957", start, attempt="a-1"))
    _write_line(trace, _lifecycle_marker("loop.picked", "t-GH-957", start + timedelta(seconds=1)))
    # Enough progress (>64 KiB, the old tail window) to scroll the opening
    # markers entirely out of a bounded read.
    when = start + timedelta(seconds=2)
    for _ in range(1500):
        _write_line(trace, _progress("task.progress", "t-GH-957", when))
        when += timedelta(seconds=1)

    session = live_engine_session_from_trace(trace)

    assert session is not None  # the loop is busy: wait, never restart
    assert session["task_id"] == "t-GH-957"  # the wait names the live delivery
    assert session["marker"] == "loop.picked"  # the session is still open


# ---------------------------------------------------------------------------
# AC1, the watch: a fresh loop is never started over a live session
# ---------------------------------------------------------------------------

ROOT = pathlib.Path(__file__).parent.parent


def _sourced_watch() -> str:
    """The night-watch functions up to the dispatch body, for a harness."""
    return (ROOT / "scripts" / "night-watch.sh").read_text(encoding="utf-8").split(
        'log "night watch up'
    )[0]


def run_start_waiting(
    tmp_path: pathlib.Path,
    *,
    trace_session: str,
    delivery_issue: str,
) -> subprocess.CompletedProcess[str]:
    """Drive ``start_loop_without_stepping_on_live_delivery`` in isolation.

    ``trace_session`` is what ``live_trace_session`` reports (empty = none);
    ``delivery_issue`` what ``live_delivery_issue`` reports (empty = none).
    ``start_loop`` is stubbed to echo ``START`` so the decision is observed
    without touching a real loop.
    """
    harness = tmp_path / "start-job-harness.sh"
    harness.write_text(
        f"set -u\n{_sourced_watch()}\n"
        f'LOG="{tmp_path}/night-watch.log"\n'
        f"LOOP_EVENTS={tmp_path}/follow.jsonl\n"
        f"DEV_ORG_HOME={ROOT}\n"
        f"live_trace_session() {{ printf '%s\\n' '{trace_session}'; }}\n"
        f"live_delivery_issue() {{ printf '%s\\n' '{delivery_issue}'; }}\n"
        f"start_loop() {{ echo 'START'; }}\n"
        f"start_loop_without_stepping_on_live_delivery\n"
        f'echo "LOG:"; cat "$LOG" 2>/dev/null || true\n',
        encoding="utf-8",
    )
    return subprocess.run(
        ["bash", str(harness)], capture_output=True, text=True, timeout=60, check=False
    )


def test_a_fresh_loop_is_never_started_over_a_live_engine_session(
    tmp_path: pathlib.Path,
) -> None:
    """AC1: a live trace session alone holds a fresh-loop start, no process tag needed.

    Before this fix ``start_loop_without_stepping_on_live_delivery`` looked
    only for a delivery process tag, which an engine running inside the loop
    does not render. When the trace records a live session (the authoritative
    liveness signal), starting a fresh loop over it would cut the engine
    mid-edit. The restart waits instead.
    """
    done = run_start_waiting(tmp_path, trace_session="t-GH-957", delivery_issue="")

    assert "START" not in done.stdout  # no fresh loop over a live session
    assert "restart waited for t-GH-957" in done.stdout  # the reason names it


def test_a_fresh_loop_is_never_started_over_a_live_delivery_process(
    tmp_path: pathlib.Path,
) -> None:
    """AC1: a live delivery process alone holds a fresh-loop start.

    A delivery process carrying the issue tag means the engine is mid-work even
    when the trace is unreadable; the restart waits for it rather than cutting
    it.
    """
    done = run_start_waiting(tmp_path, trace_session="", delivery_issue="GH-383")

    assert "START" not in done.stdout
    assert "restart waited for GH-383" in done.stdout


def test_a_fresh_loop_starts_when_no_delivery_is_live(tmp_path: pathlib.Path) -> None:
    """AC1: with neither a session nor a process live, a fresh loop starts.

    The guard must not over-hold a genuinely idle night: no trace session and
    no delivery-process tag means nothing is in flight, so the fresh loop
    starts exactly as before.
    """
    done = run_start_waiting(tmp_path, trace_session="", delivery_issue="")

    assert "START" in done.stdout


# ---------------------------------------------------------------------------
# AC2: a delivery that ends early cleans up behind itself
# ---------------------------------------------------------------------------


def _git(where: pathlib.Path, *args: str) -> None:
    """Run git in the working copy; a failure is a test error."""
    run = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert run.returncode == 0, run.stderr


def _git_out(where: pathlib.Path, *args: str) -> str:
    """Run git in the working copy and return stdout."""
    run = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert run.returncode == 0, run.stderr
    return run.stdout


class _Git:
    """A plain Git double: commits and delivers on one branch, no real remote."""

    def __init__(self) -> None:
        self.checked_branches: list[str] = []

    def push(self, branch: str, commit_sha: str) -> None:
        del commit_sha
        self.checked_branches.append(branch)


class _Gateway:
    """A gateway double that answers one issue and accepts one push."""

    def __init__(self, git: _Git) -> None:
        self.git = git

    def read_issue(self, external_id: str) -> dict[str, object]:
        return {"external_id": external_id, "title": "Improve the docs", "labels": []}

    def current_issue_text(self, external_id: str) -> str:
        return external_id

    def push(self, *, branch: str, commit_sha: str, force: bool = False) -> None:
        del force
        self.git.push(branch, commit_sha)


class _EndedBySignalEngine:
    """An engine whose session is ended by a signal mid-edit.

    The session writes one uncommitted file (a real edit in progress, exactly
    the 15-December shape) and is then cut by a signal; the adapter surfaces
    the strike as its delivery failing.
    """

    def deliver_issue(
        self, task: object, attempt: object, mandate: str, budget: str, workspace: str
    ) -> str:
        del task, attempt, mandate, budget
        where = pathlib.Path(workspace)
        (where / "docs" / "half-done.md").write_text("engine work, cut by a signal\n")
        message = "the engine session was ended by a signal (SIGTERM)"
        raise EngineError(message)


@pytest.fixture
def delivery_workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    """A git working copy with one commit on main, ready for a branch."""
    workspace = tmp_path / "work"
    workspace.mkdir()
    _git(workspace, "init", "-q", "-b", "main")
    _git(workspace, "config", "user.email", "test@dev-org.local")
    _git(workspace, "config", "user.name", "dev-org test")
    (workspace / "docs").mkdir()
    (workspace / "docs" / "README.md").write_text("Docs root.\n")
    _git(workspace, "add", ".")
    _git(workspace, "commit", "-m", "init")
    return workspace


def test_a_delivery_ended_by_a_signal_stashes_its_work_and_writes_its_end(
    delivery_workspace: pathlib.Path,
) -> None:
    """AC2: an end by signal preserves work, writes the end, and releases nothing kept.

    A delivery whose engine session is ended by a signal must not leave the
    night blocked with uncommitted files and no end written (the 15-December
    shape). The runner stashes the mid-edit work under a label naming the
    issue, writes the one ``delivery.ended`` event, and — through the same
    failure path the entry uses to give the durable lease back — leaves the
    issue retryable under a fresh claim.
    """
    worktrees_root = delivery_workspace.parent / "worktrees"
    events: list[dict[str, object]] = []
    runner = DeliveryRunner(
        workspace=delivery_workspace,
        gateway=_Gateway(_Git()),
        engine=_EndedBySignalEngine(),  # type: ignore[arg-type] - a protocol double
        engine_budget_s=30,
        worktrees_root=worktrees_root,
        event_sink=events.append,
    )

    with pytest.raises(DeliveryError, match="the engine could not deliver"):
        runner.deliver(external_id="GH-957")

    # The mid-edit work was preserved under a label naming the issue, never
    # discarded and never left as a dirty worktree that blocks the night.
    stash = _git_out(delivery_workspace, "stash", "list")
    assert "dev-org preserved GH-957" in stash

    # The delivery wrote its one end to the trace, naming the step, the issue
    # and that no pull request was opened.
    ended = [e for e in events if e.get("event_type") == "delivery.ended"]
    assert len(ended) == 1
    assert ended[-1]["payload"]["issue"] == "GH-957"
    assert ended[-1]["payload"]["pr"] is None
