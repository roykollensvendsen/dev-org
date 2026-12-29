"""The loop pauses on checks that fail alike for every issue, until start finds main green (issue #5601).

Three different issues in a row failing the same local check pause the loop
with one record naming the check, the test and the issues. The issues keep
their attempts. ``dev-org start`` runs the check on main and lifts the pause
only when it passes (DEL-R64, DEL-R9).
"""

from __future__ import annotations

import argparse
import subprocess
from typing import TYPE_CHECKING

from tests.loop_lanes import wait_for_lanes

from dev_org import loop_control
from dev_org.core import attempt_count
from dev_org.core.board import BoardIssue
from dev_org.core.board_loop import CHECKS_BROKEN_AFTER, BoardLoop
from dev_org.loop_control import checks_pause
from dev_org.loop_control.checks_pause import ChecksPauseFile

if TYPE_CHECKING:
    import pathlib

    import pytest

CHECK = "uv run pytest"
TESTS = ["tests/test_a.py::test_one"]
Events = list[tuple[str, dict[str, object]]]


def _issue(number: str, *, has_open_pr: bool = False) -> BoardIssue:
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
    )
    labels = frozenset({"ready", "type:delivery", "prio:2"})
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=labels,
        has_open_pr=has_open_pr,
        has_branch=False,
        body=body,
    )


def _paused_loop(
    tmp_path: pathlib.Path, events: Events, started: list[str]
) -> tuple[BoardLoop, ChecksPauseFile]:
    """A loop whose every delivery fails the same check, keeping its pause in ``tmp_path``."""
    delivered: set[str] = set()

    def deliver(chosen: BoardIssue) -> object:
        started.append(chosen.external_id)
        attempt_count.record_end(tmp_path, f"GH-{chosen.external_id}", failed=True)
        delivered.add(chosen.external_id)
        return {"pr": f"9{chosen.external_id}", "draft": True, "failed_check": CHECK, "failing_tests": TESTS}

    def forgive(issue: str) -> None:
        attempt_count.forgive_one(tmp_path, f"GH-{issue}")

    loop = BoardLoop(
        fetch=lambda: [_issue(str(n), has_open_pr=str(n) in delivered) for n in range(1, 9)],
        deliver=deliver,
        on_event=lambda kind, payload: events.append((kind, payload)),
        clock=lambda: 0.0,
        forgive_attempt=forgive,
    )
    pause = ChecksPauseFile(tmp_path / "checkout", state_dir=tmp_path / "state")
    loop.store_checks_pause, loop.checks_pause_lifted = pause.store, pause.lifted
    loop.run(max_cycles=12, sleep=wait_for_lanes, interval_s=60)
    return loop, pause


def _of(events: Events, kind: str) -> list[dict[str, object]]:
    return [payload for event, payload in events if event == kind]


def test_the_pause_starts_no_attempt_and_names_check_test_and_issues(tmp_path: pathlib.Path) -> None:
    """Three issues fail alike: one record names all three, and no fourth attempt starts."""
    events: Events = []
    started: list[str] = []
    _loop, pause = _paused_loop(tmp_path, events, started)

    paused = _of(events, "loop.paused")
    assert len(started) == CHECKS_BROKEN_AFTER == 3
    assert len(paused) == 1
    assert paused[0]["reason"] == "checks_broken"
    assert paused[0]["check"] == CHECK
    assert paused[0]["tests"] == TESTS
    assert paused[0]["issues"] == ["1", "2", "3"]
    stored = pause.read()
    assert stored is not None
    assert stored["issues"] == ["1", "2", "3"]


def test_the_issues_that_failed_this_way_keep_their_attempts(tmp_path: pathlib.Path) -> None:
    """None of the three issues comes near ``stopped``: each has its attempt back."""
    events: Events = []
    _paused_loop(tmp_path, events, [])

    assert [attempt_count.failed_since_success(tmp_path, f"GH-{n}") for n in "123"] == [0, 0, 0]
    assert not _of(events, "loop.parked")


def _runner(*, main_passes: bool) -> tuple[checks_pause.Runner, list[list[str]]]:
    calls: list[list[str]] = []

    def run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(list(argv))
        failed = argv[0] != "git" and not main_passes
        return subprocess.CompletedProcess(argv, 1 if failed else 0, "", "")

    return run, calls


def test_start_lifts_the_pause_only_when_the_check_passes_on_main(tmp_path: pathlib.Path) -> None:
    """A red check on main keeps the loop paused; a green one lets the next look start work again."""
    events: Events = []
    started: list[str] = []
    loop, pause = _paused_loop(tmp_path, events, started)

    red, red_calls = _runner(main_passes=False)
    assert checks_pause.lift_after_main_checks(pause, red) == f"{CHECK} still fails on main"
    assert ["uv", "run", "pytest"] in red_calls
    assert not pause.lifted()
    loop.run(max_cycles=2, sleep=wait_for_lanes, interval_s=60)
    assert len(started) == 3

    green, _ = _runner(main_passes=True)
    assert checks_pause.lift_after_main_checks(pause, green) is None
    assert pause.lifted()
    loop.run(max_cycles=1, sleep=wait_for_lanes, interval_s=60)
    assert _of(events, "loop.resumed")[0]["by"] == "dev-org start"
    assert len(started) > 3


def test_dev_org_start_refuses_while_the_check_still_fails_on_main(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``dev-org start`` itself runs the check on main and exits 1 while it fails."""
    pause = ChecksPauseFile(tmp_path, state_dir=tmp_path)
    pause.store({"reason": "checks_broken", "check": CHECK, "issues": ["1", "2", "3"]})
    red, _ = _runner(main_passes=False)
    monkeypatch.setattr(checks_pause, "ChecksPauseFile", lambda: pause)
    monkeypatch.setattr(subprocess, "run", red)
    monkeypatch.setattr(loop_control, "_refused_start", lambda _state: False)

    assert loop_control.start_loop(argparse.Namespace()) == 1
    assert "stays paused on broken checks" in capsys.readouterr().out
    assert not pause.lifted()
