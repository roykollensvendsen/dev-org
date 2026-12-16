"""A loop restart never cuts off a delivery mid-work (issue #1016).

On 15 December at 19.46 the night watch read only the newest session marker in
the trace. Another lane's delivery had just ended, so the watch took the
session of issue #957 for finished and restarted the loop over it.
"""

from __future__ import annotations

import json
import pathlib
import signal
import subprocess
from typing import TYPE_CHECKING

import pytest
from tests.test_delivery import FakeBoard, FakeEngine, FakeGateway, FakeGit

from dev_org.core.delivery import DeliveryError, DeliveryRunner, live_engine_session_from_trace

if TYPE_CHECKING:
    from collections.abc import Iterator


def _trace(path: pathlib.Path, *events: tuple[str, str, str]) -> pathlib.Path:
    lines = [
        json.dumps({"event_type": kind, "task_id": task, "attempt_id": f"a-{task}", "occurred_at": at})
        for kind, task, at in events
    ]
    path.write_text("\n".join(lines) + "\n")
    return path


def test_another_lane_ending_does_not_hide_a_live_session(tmp_path: pathlib.Path) -> None:
    """The newest marker closes lane B, yet lane A's session still holds the restart."""
    trace = _trace(
        tmp_path / "follow.jsonl",
        ("session.started", "t-GH-957", "2026-12-15T18:43:00+00:00"),
        ("session.started", "t-GH-958", "2026-12-15T18:44:00+00:00"),
        ("delivery.finished", "t-GH-958", "2026-12-15T18:46:00+00:00"),
    )

    live = live_engine_session_from_trace(trace)

    assert live is not None
    assert live["task_id"] == "t-GH-957"


def test_no_session_is_live_once_every_lane_has_ended(tmp_path: pathlib.Path) -> None:
    """When each task's newest marker closes it, the restart may go ahead."""
    trace = _trace(
        tmp_path / "follow.jsonl",
        ("session.started", "t-GH-957", "2026-12-15T18:43:00+00:00"),
        ("session.started", "t-GH-958", "2026-12-15T18:44:00+00:00"),
        ("delivery.finished", "t-GH-958", "2026-12-15T18:46:00+00:00"),
        ("session.ended", "t-GH-957", "2026-12-15T18:50:00+00:00"),
    )

    assert live_engine_session_from_trace(trace) is None


_WATCH_PROBE = r"""
set -u
eval "$(sed -n '/^loop_restart_overdue() {/,/^}/p' scripts/night-watch.sh)"
log() { echo "$*"; }
now_s() { echo 100000; }
live_trace_session() { echo "$LIVE_SESSION"; }
live_delivery_running() { [ "$LIVE_PROCESS" = yes ]; }
if loop_restart_overdue; then echo RESTART; else echo WAIT; fi
"""


@pytest.mark.parametrize(
    ("session", "process", "verdict"),
    [("t-GH-957", "no", "WAIT"), ("", "yes", "WAIT"), ("t-GH-957", "yes", "WAIT"), ("", "no", "RESTART")],
)
def test_the_restart_waits_while_the_session_or_the_delivery_process_lives(
    tmp_path: pathlib.Path, session: str, process: str, verdict: str
) -> None:
    """Past the wait bound, the watch still waits while either the session or the process lives."""
    state = tmp_path / "loop-code-state"
    state.write_text("started=old\nasked_at=1\nrequested=new\n")
    env = {
        "PATH": "/usr/bin:/bin",
        "LOOP_CODE_STATE": str(state),
        "RESTART_WAIT_BOUND_S": "10",
        "LIVE_SESSION": session,
        "LIVE_PROCESS": process,
    }
    done = subprocess.run(["bash", "-c", _WATCH_PROBE], capture_output=True, text=True, env=env, check=False)

    assert done.stdout.strip().splitlines()[-1] == verdict, done.stderr


class _SignalledEngine(FakeEngine):
    """An engine that writes work, then is ended by a signal before committing."""

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Leave an uncommitted file behind and receive SIGTERM."""
        del task, attempt, mandate, budget
        (pathlib.Path(workspace) / "docs" / "half-done.md").write_text("work in progress\n")
        signal.raise_signal(signal.SIGTERM)
        return "never-reached"


@pytest.fixture
def terminate_raises() -> Iterator[None]:
    """SIGTERM ends the process the way Python's default exit would, as an exception."""

    def end(_signum: int, _frame: object) -> None:
        raise SystemExit(143)

    previous = signal.signal(signal.SIGTERM, end)
    yield
    signal.signal(signal.SIGTERM, previous)


@pytest.mark.usefixtures("terminate_raises")
def test_a_delivery_ended_by_a_signal_keeps_its_work_and_ends_in_the_trace(tmp_path: pathlib.Path) -> None:
    """A cut-off attempt stashes its work under its label, ends in the trace, and frees its claim."""
    workspace = tmp_path / "repo"
    workspace.mkdir()
    for args in (
        ["init", "-b", "main"],
        ["config", "user.email", "test@dev-org.local"],
        ["config", "user.name", "dev-org test"],
    ):
        subprocess.run(["git", *args], cwd=workspace, check=True, capture_output=True)
    (workspace / "docs").mkdir()
    (workspace / "docs" / "README.md").write_text("Docs root.\n")
    subprocess.run(["git", "add", "."], cwd=workspace, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=workspace, check=True, capture_output=True)
    events: list[dict[str, object]] = []
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit()),
        engine=_SignalledEngine(),
        engine_budget_s=30,
        event_sink=events.append,
        worktrees_root=tmp_path / "trees",
    )

    with pytest.raises(DeliveryError, match="without a completed PR"):
        runner.deliver(external_id="GH-957")

    ended = [e for e in events if e["event_type"] == "delivery.ended"]
    assert len(ended) == 1
    stashes = subprocess.run(
        ["git", "stash", "list", "--format=%gs"], cwd=workspace, capture_output=True, text=True, check=True
    ).stdout
    assert "GH-957" in stashes
    assert not list((tmp_path / "trees").glob("**/half-done.md"))
    # The delivery's own end closes its session, so the watch sees no live claim
    # even when the loop dies before it can journal ``loop.failed``.
    opened = {"event_type": "loop.picked", "task_id": "t-GH-957", "occurred_at": "2026-12-15T18:43:00+00:00"}
    closing = {**ended[0], "occurred_at": "2026-12-15T18:46:00+00:00"}
    trace = tmp_path / "follow.jsonl"
    trace.write_text(f"{json.dumps(opened)}\n{json.dumps(closing, default=str)}\n")
    assert live_engine_session_from_trace(trace) is None
