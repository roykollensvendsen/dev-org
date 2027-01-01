"""The running loop names an attempt left on a closed issue (issue #2682, epic #1605).

On 18 Dec issue #1600 showed as running for 514 minutes after it was closed.
The rule for that worked when a test handed it the running attempts, but the
loop's own merge pass never did. These tests go through the live entry, and
through the merge pass the loop builds, with a trace and a fake board.
"""

from __future__ import annotations

import json
import operator
import os
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.agents.protocol import attempt_mark
from dev_org.core.delivery.steps.delivery.errors import DeliveryError
from dev_org.core.delivery.steps.delivery.tests.test_delivery import _make_runner
from dev_org.core.delivery.workspace import processes
from dev_org.core.merge.gate import merge_pass as core_merge_pass
from dev_org.core.merge.steps.merge import front as merge_front
from dev_org.core.observe.watch import stall_memory
from dev_org.core.observe.watch.stall import watch as stall_watch
from dev_org.service import settings
from dev_org.service.loop.loop_wiring import merge_pass, stall_facts

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

NOW = datetime.now(UTC)
ATTEMPT = "a-t-GH-1600-1"
Event = tuple[str, dict[str, object]]


@pytest.fixture(autouse=True)
def _own_memory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("dev_org.core.observe.watch.stall_memory.STATE_PATH", tmp_path / "stalls.json")
    monkeypatch.setattr(core_merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness.json")


def _record(kind: str, issue: int, at: datetime, attempt: str = "") -> str:
    """One line of the loop's trace."""
    record = {"event_type": kind, "task_id": f"t-GH-{issue}", "occurred_at": at.isoformat()}
    return json.dumps(record | ({"attempt_id": attempt} if attempt else {})) + "\n"


def _started(issue: int, minutes_ago: int = 30) -> str:
    return _record("session.started", issue, NOW - timedelta(minutes=minutes_ago), f"a-t-GH-{issue}-1")


class Board:
    """The fake board: each issue's state, or a failure to answer."""

    def __init__(self, **_connection: object) -> None:
        self.states = {"1600": "closed", "1700": "open"}
        self.down = False

    def read_issue(self, external_id: str) -> dict[str, object]:
        if self.down:
            msg = "github api GET -> 502"
            raise RuntimeError(msg)
        return {"state": self.states[external_id]}


def _nothing(_snapshots: object) -> SimpleNamespace:
    return SimpleNamespace(reason="nothing to merge")


def _named(events: list[Event], name: str) -> list[dict[str, object]]:
    return [payload for event, payload in events if event == name]


def test_the_live_entry_names_an_attempt_on_a_closed_issue_once(tmp_path: Path) -> None:
    """Two passes 10 minutes apart give one stall with the rule, the issue and the attempt."""
    trace = tmp_path / "follow.jsonl"
    trace.write_text(_started(1600), encoding="utf-8")
    attempts, events = stall_facts.RunningAttempts(trace), []
    for now in (NOW, NOW + timedelta(minutes=10)):
        live = stall_watch.LiveFacts(stall_facts.running_lanes(attempts, Board(), now), now)
        stall_watch.watched_pass([], object(), _nothing, lambda e, p: events.append((e, p)), live)
    stalls = _named(events, "flow.stalled")
    assert len(stalls) == 1
    found = {key: stalls[0][key] for key in ("rule", "subject", "attempt", "age_seconds")}
    assert found == {
        "rule": "lane-on-closed-issue",
        "subject": "issue #1600",
        "attempt": ATTEMPT,
        "age_seconds": 600,
    }


class Loop:
    """The merge pass the loop builds, over a fake board, a real trace and a remembered clock."""

    def __init__(self, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.trace, self.memory = folder / "follow.jsonl", folder / "stalls.json"
        self.board, self.events = Board(), []
        self.lanes: list[object] = []
        key = folder / "app.pem"
        key.write_text("a fake key", encoding="utf-8")
        service = SimpleNamespace(run_once=_nothing, on_event=lambda e, p: self.events.append((e, p)))
        for name, value in {
            "GitHubAdapter": lambda **_: self.board,
            "MergeStateStore": lambda: None,
            "loop_merge_snapshots": lambda _adapter, _verdicts=None: [],
        }.items():
            monkeypatch.setattr(merge_pass, name, value)
        # The loop's pass builds its service through the merge door (issue #3832).
        monkeypatch.setattr(merge_front, "MergeService", lambda **_: service)
        monkeypatch.setattr(settings, "CONFIG_DIR", folder)
        monkeypatch.setattr(settings, "PEM_FILE", key)
        monkeypatch.setattr(settings, "read_key", lambda _name: "1")
        self._note_lanes(monkeypatch, stall_watch.watch_pass)
        self.run = merge_pass.loop_merge_pass(
            "o/r", gateway_type=lambda **_: SimpleNamespace(), delivery_running=lambda _issue: False
        )

    def _note_lanes(self, monkeypatch: pytest.MonkeyPatch, real: Callable[..., str]) -> None:
        def noting(*args: object) -> str:
            self.lanes.append(args[-1].lanes)
            return real(*args)

        monkeypatch.setattr(stall_watch, "watch_pass", noting)

    def ten_minutes_pass(self) -> None:
        """Move every remembered start 10 minutes back, as if that time had gone by."""
        memory = json.loads(self.memory.read_text(encoding="utf-8"))
        for entry in memory.values():
            entry["since"] = (datetime.fromisoformat(entry["since"]) - timedelta(minutes=10)).isoformat()
        self.memory.write_text(json.dumps(memory), encoding="utf-8")


@pytest.fixture
def loop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Loop:
    return Loop(tmp_path, monkeypatch)


@pytest.fixture
def working(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every attempt's engine still runs and cannot be ended, as when a kill fails (issue #3987)."""
    monkeypatch.setattr(merge_pass, "with_working", lambda lanes, _find: lanes)


@pytest.mark.usefixtures("working")
def test_the_loops_merge_pass_hands_over_each_running_attempt_with_its_issue_state(loop: Loop) -> None:
    """Both running attempts reach the watch with their states; only the closed issue stalls."""
    loop.trace.write_text(_started(1600) + _started(1700), encoding="utf-8")
    loop.run()
    loop.ten_minutes_pass()
    loop.run()
    for lanes in loop.lanes:
        assert [(lane["issue"], lane["attempt"], lane["issue_state"]) for lane in lanes] == [
            (1600, ATTEMPT, "closed"),
            (1700, "a-t-GH-1700-1", "open"),
        ]
    assert [p["subject"] for p in _named(loop.events, "flow.stalled")] == ["issue #1600"]


def _board_down(loop: Loop) -> None:
    loop.board.down = True


def _trace_gone(loop: Loop) -> None:
    loop.trace.unlink()


@pytest.mark.usefixtures("working")
@pytest.mark.parametrize("break_it", [_board_down, _trace_gone])
def test_an_unreadable_fact_keeps_the_pass_and_the_open_stall(
    loop: Loop, break_it: Callable[[Loop], None]
) -> None:
    """The pass gives its usual reason and the stall stays open, until a read shows the attempt ended."""
    loop.trace.write_text(_started(1600), encoding="utf-8")
    loop.run()
    loop.ten_minutes_pass()
    usual = loop.run()
    break_it(loop)
    assert loop.run() == usual == "nothing to merge"
    assert loop.lanes[-1] is None
    assert _named(loop.events, "flow.unstalled") == []
    assert [s["subject"] for s in stall_memory.open_stalls(NOW)] == ["issue #1600"]

    loop.board.down = False
    loop.trace.write_text(_started(1600) + _record("delivery.ended", 1600, NOW), encoding="utf-8")
    loop.run()
    assert [p["subject"] for p in _named(loop.events, "flow.unstalled")] == ["issue #1600"]


@pytest.mark.usefixtures("working")
def test_an_unreadable_pass_never_turns_a_young_break_into_a_stall(loop: Loop) -> None:
    """A break not yet past its limit keeps its start, but only a real read can call it a stall."""
    loop.trace.write_text(_started(1600), encoding="utf-8")
    loop.run()
    loop.ten_minutes_pass()
    loop.board.down = True
    loop.run()
    assert _named(loop.events, "flow.stalled") == []
    loop.board.down = False
    loop.run()
    assert len(_named(loop.events, "flow.stalled")) == 1


def test_the_reader_follows_a_growing_trace_and_leaves_out_ended_and_old_attempts(tmp_path: Path) -> None:
    """Only whole new lines are read; an ended attempt, a late record of it and a lost one stay out."""
    trace = tmp_path / "follow.jsonl"
    late = _record("session.usage", 1600, NOW, ATTEMPT)
    trace.write_text("not json\n" + _started(1600) + _started(1500, 60 * 48) + late[:20], encoding="utf-8")
    attempts = stall_facts.RunningAttempts(trace)
    assert [a.id for a in attempts.read(NOW)] == [ATTEMPT]

    with trace.open("a", encoding="utf-8") as handle:
        handle.write(late[20:] + _record("loop.delivered", 1600, NOW) + late)
    assert attempts.read(NOW) == []

    trace.write_text(_started(1700), encoding="utf-8")  # rotated: shorter than before
    assert [a.issue for a in attempts.read(NOW)] == [1700]


#: Issue #2760's trace excerpt: when each line happened before the stall was named, and the line.
CLOSED_ATTEMPT = "a-t-GH-2723-7d51efd2d807"
EXCERPT = [
    (1341, {"event_type": "session.started", "task_id": "t-GH-2723", "attempt_id": CLOSED_ATTEMPT}),
    (
        445,
        {
            "event_type": "ci.handback_dropped",
            "task_id": "",
            "source": "dev-org-loop",
            "payload": {
                "pr": "2747",
                "issue": "2723",
                "reason": "PR #2747 is closed or merged, so issue #2723 no longer waits for it",
            },
        },
    ),
]


@pytest.fixture
def engine() -> Iterator[subprocess.Popen[bytes]]:
    """A stand-in engine that carries the mark of the excerpt's attempt."""
    sleep = shutil.which("sleep") or "sleep"
    with subprocess.Popen([sleep, "60"], env=os.environ | attempt_mark(CLOSED_ATTEMPT)) as process:
        yield process
        process.kill()


def test_issue_2723_trace_ends_the_attempt_before_it_stalls(
    loop: Loop, engine: subprocess.Popen[bytes]
) -> None:
    """The first pass after the close ends the engine, so ten minutes later nothing has stalled."""
    now = datetime.now(UTC)
    lines = [
        json.dumps(line | {"occurred_at": (now - timedelta(seconds=ago)).isoformat()})
        for ago, line in EXCERPT
    ]
    loop.trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    loop.board.states["2723"] = "open"
    loop.run()
    assert engine.poll() is None  # an open issue's attempt is left to its work

    loop.board.states["2723"] = "closed"
    loop.run()
    assert engine.wait(timeout=10) != 0
    # the delivery writes its end once its engine is gone, as it does for any engine that died
    with loop.trace.open("a", encoding="utf-8") as handle:
        handle.write(_record("delivery.ended", 2723, now, CLOSED_ATTEMPT))
    loop.ten_minutes_pass()
    loop.run()
    assert _named(loop.events, "flow.stalled") == []
    assert stall_memory.open_stalls(now) == []


#: Issue #3004's trace excerpt: the stall that named issue #2953.
STALLED_2953 = json.loads(
    """{"event_type": "flow.stalled", "task_id": "", "source": "dev-org-merge",
    "occurred_at": "2026-12-22T17:02:41.085145+00:00", "payload": {"rule": "lane-on-closed-issue",
    "subject": "issue #2953", "age_seconds": 602, "reason": "armed auto-merge for PR #3003: risk low,
    required reviews satisfied, no blocking review finding", "attempt": "a-t-GH-2953-4e628e6c15e9",
    "attempt_age_seconds": 986}}""",
    strict=False,
)


def _wait_for_check(attempt: str) -> list[int]:
    """The processes of the attempt's check, once it has started."""
    deadline = time.monotonic() + 30
    while not (found := processes.attempt_processes(attempt)) and time.monotonic() < deadline:
        time.sleep(0.05)
    return found


def test_issue_2953_trace_ends_the_checks_before_the_attempt_stalls(loop: Loop, tmp_path: Path) -> None:
    """The engine was done and the local checks ran for 596 seconds: the first pass after the close ends them.

    The delivery's own check step runs a real check here. Once ended, the
    delivery stops too: no second check starts and no engine gets a turn.
    """
    stall = STALLED_2953["payload"]
    attempt, now = stall["attempt"], datetime.now(UTC)
    started = now - timedelta(seconds=stall["attempt_age_seconds"] - stall["age_seconds"])
    loop.trace.write_text(_record("session.started", 2953, started, attempt), encoding="utf-8")
    loop.board.states["2953"] = "open"
    workspace, second = tmp_path / "repo", tmp_path / "second-check"
    workspace.mkdir()
    runner, _git = _make_runner(workspace, verify_commands=("sleep 60", f"touch {second}"))
    vars(runner).update(_active_worktree=workspace, gateway=loop.board)
    verify = operator.methodcaller("_verify", branch="b", external_id="2953", attempt_id=attempt)
    with ThreadPoolExecutor(1) as pool:
        checks = pool.submit(verify, runner)
        assert _wait_for_check(attempt)
        loop.run()
        assert not checks.done()  # an open issue's checks are left to finish

        loop.board.states["2953"] = "closed"
        loop.run()
        with pytest.raises(DeliveryError, match="the issue is closed"):
            checks.result(timeout=30)
    assert not second.exists()

    with loop.trace.open("a", encoding="utf-8") as handle:
        handle.write(_record("delivery.ended", 2953, now, attempt))
    loop.ten_minutes_pass()
    loop.run()
    assert _named(loop.events, "flow.stalled") == []
    assert stall_memory.open_stalls(now) == []


@pytest.mark.parametrize("down", [False, True])
def test_a_red_check_on_an_issue_not_known_as_done_is_still_reported(tmp_path: Path, down: bool) -> None:  # noqa: FBT001
    """An open issue, or a board that cannot be read, leaves the failed check to the usual hand-back."""
    board = Board()
    board.down = down
    runner, _git = _make_runner(tmp_path, verify_commands=("false",))
    vars(runner).update(_active_worktree=tmp_path, gateway=board)
    result = operator.methodcaller("_verify", branch="b", external_id="1700", attempt_id="a-t-GH-1700-1")(
        runner
    )
    assert [item["passed"] for item in result["results"]] == [False]
