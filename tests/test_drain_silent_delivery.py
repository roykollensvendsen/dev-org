"""A silent delivery is ended, so a draining loop exits (issue #5159).

On 27.12 a draining loop kept its memory and its claim on issue #4967 for an
hour: the delivery's thread never returned, yet it wrote no event and had no
live child. These tests drive a drain whose last delivery went silent.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from tests.loop_lanes import wait_for_lanes
from tests.test_loop_restart_adopts import Recorded, issue

from dev_org.commands.silence_wiring import TraceSilence, has_live_process
from dev_org.core import attempt_claim
from dev_org.core.board_loop import BoardLoop, silent_lanes
from dev_org.core.board_loop.silent_lanes import STALLED_EVENT, SilenceWatch, is_silent
from dev_org.runtime import check_box


def _watch(quiet: float | None, ended: list[tuple[str, str]], claims: set[str]) -> SilenceWatch:
    def end_stalled(chosen: object, step: str) -> None:
        number = chosen.external_id  # type: ignore[attr-defined]
        claims.discard(number)
        ended.append((number, step))

    return SilenceWatch(
        quiet_for=lambda _issue: quiet,
        last_step=lambda _issue: "checks",
        end_stalled=end_stalled,
    )


def test_a_delivery_is_silent_only_when_quiet_past_the_limit_without_a_live_child() -> None:
    """AC1: fifteen quiet minutes with no child is silence; a live child or less time is not."""
    limit = silent_lanes.SILENCE_LIMIT_S
    assert limit == 15 * 60
    chosen = issue("4967")
    assert is_silent(_watch(limit, [], set()), chosen)
    assert not is_silent(_watch(limit - 1, [], set()), chosen)
    assert not is_silent(_watch(None, [], set()), chosen)  # a live engine, container or command


def test_a_draining_loop_whose_last_delivery_went_silent_exits_and_frees_the_claim(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC1/AC2: the stalled delivery is ended with its last step, its claim freed, and the loop exits."""
    monkeypatch.setattr(silent_lanes, "SILENCE_POLL_S", 0.01)
    record = Recorded()
    ended: list[tuple[str, str]] = []
    claims = {"4967"}
    stop: list[str | None] = [None]
    test_over = threading.Event()

    def deliver(_chosen: object) -> object:
        stop[0] = "dev-org interrupt"
        test_over.wait()  # the delivery's thread never returns while the loop runs
        return None

    loop = BoardLoop(
        fetch=lambda: [issue("4967")],
        deliver=deliver,
        on_event=record.on_event,
        stop_requested=lambda: stop[0],
        on_draining=lambda _issues, _lanes: None,
    )
    loop.silence_watch = _watch(float(silent_lanes.SILENCE_LIMIT_S), ended, claims)
    runner = threading.Thread(
        target=lambda: loop.run(max_cycles=None, interval_s=0.01, sleep=lambda _s: time.sleep(0.01)),
        daemon=True,
    )
    runner.start()
    try:
        runner.join(timeout=10)
        assert not runner.is_alive()
    finally:
        # A lane left blocked here hung a later test that waited for a lane of its name.
        test_over.set()
        wait_for_lanes()
    leftover = [t.name for t in threading.enumerate() if t.name == "dev-org-lane-a"]
    assert leftover == [], f"the silent delivery's lane thread outlived the test: {leftover}"
    assert ended == [("4967", "checks")]
    assert claims == set()
    assert [p["last_step"] for kind, p in record.events if kind == STALLED_EVENT] == ["checks"]


def test_a_check_out_of_time_ends_even_when_removing_its_box_hangs(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC3: issue #4967's checks ran out of time, then the box removal waited without a bound.

    The fake Podman both runs the check and removes the box by sleeping for
    good. Before the fix the removal had no time limit, so the delivery hung
    silently after its timed-out checks; now the timeout reaches the caller.
    """
    monkeypatch.setattr(check_box, "REMOVE_BOUND_S", 0.5)
    folder = tmp_path / "podman-bin"
    folder.mkdir()
    podman = folder / "podman"
    podman.write_text("#!/bin/sh\nexec sleep 600\n")
    podman.chmod(0o755)
    box = check_box.CheckBox(git_dir=tmp_path / "no-git", forbidden=(), command=str(podman))
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        box("true", cwd=tmp_path, env={"PATH": os.environ["PATH"]}, timeout=0.5)
    assert time.monotonic() - started < 10


def test_the_live_watch_reads_the_trace_the_workspace_and_releases_the_claim(tmp_path: pathlib.Path) -> None:
    """AC1 in the real flow: the loop's own watch reads silence from the trace and frees the claim."""
    trace = tmp_path / "follow.jsonl"
    old = (datetime.now(UTC) - timedelta(minutes=20)).isoformat()
    record = {"event_type": "session.usage", "external_id": "GH-4967", "occurred_at": old}
    trace.write_text(json.dumps(record) + "\n")
    claims = tmp_path / "claims"
    attempt_claim.take(claims, external_id="GH-4967", attempt_id="a1")
    workspace = tmp_path / "work" / "devorg" / "4967-a-test"
    workspace.mkdir(parents=True)
    watch = TraceSilence(trace=trace, work=tmp_path / "work", claims=claims).watch()
    chosen = issue("4967")
    assert is_silent(watch, chosen)
    assert watch.last_step(chosen) == "session.usage"
    watch.end_stalled(chosen, "session.usage")
    assert attempt_claim.read(claims, "GH-4967") is None


def _git(folder: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, check=True)
    return done.stdout.strip()


def test_ending_a_silent_delivery_keeps_its_unfinished_work_under_a_partial_tag(
    tmp_path: pathlib.Path,
) -> None:
    """AC1: the stalled workspace's work, uncommitted changes included, is kept under ``partial/``."""
    workspace = tmp_path / "work" / "devorg" / "4967-a-test"
    workspace.mkdir(parents=True)
    _git(workspace, "init", "-q")
    _git(
        workspace, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "start"
    )
    (workspace / "half.txt").write_text("first\n")
    _git(workspace, "add", "half.txt")
    claims = tmp_path / "claims"
    attempt_claim.take(claims, external_id="GH-4967", attempt_id="a1")
    watch = TraceSilence(trace=tmp_path / "none.jsonl", work=tmp_path / "work", claims=claims).watch()
    watch.end_stalled(issue("4967"), "checks")
    tags = _git(workspace, "tag", "--list", "partial/4967/*").splitlines()
    assert len(tags) == 1
    assert _git(workspace, "show", f"{tags[0]}:half.txt") == "first"
    assert attempt_claim.read(claims, "GH-4967") is None


def test_a_process_working_in_the_workspace_keeps_the_delivery_alive(tmp_path: pathlib.Path) -> None:
    """A live child in the issue's workspace means the delivery is not silent."""
    workspace = tmp_path / "work" / "devorg" / "4967-a-test"
    workspace.mkdir(parents=True)
    with subprocess.Popen(["sleep", "30"], cwd=workspace) as child:
        try:
            assert has_live_process([workspace])
        finally:
            child.kill()
    assert not has_live_process([tmp_path / "work" / "devorg" / "1-none"])


def test_the_drain_test_then_the_pause_test_pass_in_one_process() -> None:
    """Issue #5261: in this order, in one process, the drain test's lane once hung the pause test."""
    drain = test_a_draining_loop_whose_last_delivery_went_silent_exits_and_frees_the_claim.__name__
    order = [
        f"tests/test_drain_silent_delivery.py::{drain}",
        "tests/test_board_loop_fill_lanes.py::test_a_lane_freed_during_the_pause_ends_the_pause",
    ]
    options = ["-q", "-p", "no:cacheprovider", "-p", "no:randomly", "-p", "no:xdist"]
    done = subprocess.run(
        [sys.executable, "-m", "pytest", *options, *order],
        cwd=pathlib.Path(__file__).resolve().parent.parent,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stdout[-2000:]
    assert "2 passed" in done.stdout
