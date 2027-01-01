"""The night watch asks the loop to restart at most once per period (issue #1618).

On 18 Dec the watch asked for restarts at 15.42, 15.43 and 15.53. Two writes
of its state file, the one after a fresh loop starts and the one after a
documentation-only advance, forgot when the last request was made, so the
next code advance restarted the loop at once.
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys

from dev_org.core.board.loop import loop_handover
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.model.board.board import BoardIssue

ROOT = pathlib.Path(__file__).resolve().parents[7]
T0 = 1_000_000

_ROUND = r"""
set -u
eval "$(sed -n '/^write_loop_code_state() {/,/^}/p' scripts/night-watch.sh)"
eval "$(sed -n '/^loop_code_advanced() {/,/^}/p' scripts/night-watch.sh)"
eval "$(sed -n '/^start_loop() {/,/^}/p' scripts/night-watch.sh)"
log() { echo "$*"; }
now_s() { echo "$NOW"; }
code_advance_restart_needed() { [ "$DOCS_ONLY" != yes ]; }
loop_handed_off() { true; }
loop_restart_overdue() { false; }
loop_code_advanced || true
"""

_FAKE_UV = """#!/bin/sh
echo "$NOW $*" >>"$CALLS"
"""


class _Rig:
    """A rig checkout, a state file and a fake ``uv`` that records each call."""

    def __init__(self, tmp_path: pathlib.Path) -> None:
        self.home = tmp_path / "rig"
        self.home.mkdir()
        self._git("init", "-q")
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        uv = self.bin / "uv"
        uv.write_text(_FAKE_UV)
        uv.chmod(0o755)
        self.calls = tmp_path / "calls"
        self.calls.touch()
        self.state = tmp_path / "loop-code-state"
        self.n = 0
        self.advance()
        self.round(0)  # the first round records the code the loop started with

    def _git(self, *args: str) -> None:
        subprocess.run(
            ["git", "-C", str(self.home), "-c", "user.name=t", "-c", "user.email=t@t", *args],
            check=True,
            capture_output=True,
        )

    def advance(self) -> None:
        """Land a new commit on the rig, as a merge to main would."""
        self.n += 1
        (self.home / "f").write_text(str(self.n))
        self._git("add", "f")
        self._git("commit", "-qm", f"c{self.n}")

    def round(self, at: int, *, docs_only: bool = False) -> None:
        """Run one watch round ``at`` seconds after the start."""
        env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.home.parent),
            "NOW": str(T0 + at),
            "CALLS": str(self.calls),
            "DEV_ORG_HOME": str(self.home),
            "LOOP_CODE_STATE": str(self.state),
            "LOG": str(self.home.parent / "watch.log"),
            "BLOCKED_FILE": str(self.home.parent / "BLOCKED"),
            "RESTART_MIN_PERIOD": "1800",
            "DOCS_ONLY": "yes" if docs_only else "no",
        }
        done = subprocess.run(
            ["bash", "-c", _ROUND], cwd=ROOT, env=env, capture_output=True, text=True, check=False
        )
        assert done.returncode == 0, done.stderr

    def advance_and_settle(self, at: int, *, docs_only: bool = False) -> None:
        """A code advance at ``at``, then the next round where a fresh loop takes over."""
        self.advance()
        self.round(at, docs_only=docs_only)
        self.round(at + 30)

    def requests(self) -> list[int]:
        """The moments, in seconds after the start, the watch asked the loop to stop."""
        return [
            int(line.split()[0]) - T0
            for line in self.calls.read_text().splitlines()
            if line.endswith("interrupt")
        ]


def test_three_code_advances_restart_only_at_the_first_and_the_third(tmp_path: pathlib.Path) -> None:
    """Advances 1, 10 and 40 minutes in ask for a restart at 1 and 40 minutes only."""
    rig = _Rig(tmp_path)

    rig.advance_and_settle(60)
    rig.advance_and_settle(600)
    rig.advance_and_settle(2400)

    assert rig.requests() == [60, 2400]


def test_a_documentation_only_advance_does_not_reset_the_period(tmp_path: pathlib.Path) -> None:
    """The write that lets the loop keep running still remembers the last request."""
    rig = _Rig(tmp_path)

    rig.advance_and_settle(60)
    rig.advance_and_settle(300, docs_only=True)
    rig.advance_and_settle(600)

    assert rig.requests() == [60]
    assert "asked_at=1000060" in rig.state.read_text()


def _ready(number: str) -> BoardIssue:
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=frozenset({"ready", "type:delivery", "prio:2"}),
        body=(
            "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
            f"## Expected files\n\n- src/x{number}.py\n\n## Depends on\n\n- nothing\n"
        ),
    )


def test_a_restarted_loop_picks_work_in_its_first_cycle(tmp_path: pathlib.Path) -> None:
    """Beside the draining loop, the fresh loop takes the picking lease and picks the free issue at once."""
    draining = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        assert loop_handover.claim(tmp_path, pid=draining.pid) is None
        loop_handover.release(tmp_path, pid=draining.pid)  # the restart marker made it give the lease up
        assert loop_handover.claim(tmp_path, pid=os.getpid()) is None
        picked: list[str] = []
        events: list[str] = []
        fresh = BoardLoop(
            fetch=lambda: [_ready("1"), _ready("2")],
            deliver=lambda issue: picked.append(issue.external_id),
            on_event=lambda kind, _payload: events.append(kind),
            stop_requested=loop_handover.guarded_stop(lambda: None, tmp_path, pid=os.getpid()),
            held_issues=lambda: {"1": "devorg-t-GH-1"},  # the draining loop still finishes issue 1
            max_concurrent=2,
        )

        started = fresh.run(max_cycles=1, interval_s=0, sleep=lambda _s: None)
    finally:
        draining.kill()
        draining.wait()

    assert started == 1
    assert picked == ["2"]
    assert "loop.stopping" not in events
