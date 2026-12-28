"""The night watch restarts the loop only when merged code needs it (DEL-R58, issue #5422).

Each round below runs the watch's own ``loop_code_advanced`` on a throwaway
rig, with dev-org's real restart decision (``restart_need``) answering. Only
the parts that would touch a real loop are stubbed: the interrupt, the start,
the kill and the check for a running attempt.
"""

from __future__ import annotations

import os
import pathlib
import subprocess

ROOT = pathlib.Path(__file__).parent.parent
T0 = 1_000_000

_FUNCTIONS = (
    "write_loop_code_state",
    "names_live_pid",
    "loop_handed_off",
    "restart_need_line",
    "code_advance_restart_needed",
    "loop_code_advanced",
    "loop_restart_overdue",
)

_STUBS = r"""
log() { echo "$*" >>"$LOG"; }
now_s() { echo "$NOW"; }
merged_pull_requests_ask_restart() { false; }
live_trace_session() { [ "$LIVE" = yes ] && echo devorg-t-GH-1; }
live_delivery_running() { false; }
kill_loop_processes() { echo "$NOW kill" >>"$CALLS"; }
start_loop() {
    echo "$NOW start" >>"$CALLS"
    write_loop_code_state "started=$(git -C "$DEV_ORG_HOME" rev-parse HEAD)"
}
start_loop_without_stepping_on_live_delivery() { start_loop; }
loop_code_advanced || true
"""

# A ``uv`` that records the watch's interrupt and runs every other call for real.
_FAKE_UV = """#!/bin/sh
case "$*" in *interrupt*) echo "$NOW interrupt" >>"$CALLS"; exit 0 ;; esac
exec "$REAL_UV" "$@"
"""


def _round_script() -> str:
    lines = [f"eval \"$(sed -n '/^{name}() {{/,/^}}/p' scripts/night-watch.sh)\"" for name in _FUNCTIONS]
    return "set -u\n" + "\n".join(lines) + _STUBS


class _Rig:
    """A rig checkout the watch looks at, its state file and the calls it made."""

    def __init__(self, tmp_path: pathlib.Path) -> None:
        self.tmp = tmp_path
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
        self.log = tmp_path / "watch.log"
        self.log.touch()
        self.state = tmp_path / "loop-code-state"
        self.n = 0
        self.merge("README.md")
        self.round(0)  # the first round records the code the loop started with

    def _git(self, *args: str) -> None:
        subprocess.run(
            ["git", "-C", str(self.home), "-c", "user.name=t", "-c", "user.email=t@t", *args],
            check=True,
            capture_output=True,
        )

    def merge(self, path: str) -> None:
        """Land one commit on the rig's main that changes ``path``."""
        self.n += 1
        target = self.home / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(str(self.n))
        self._git("add", path)
        self._git("commit", "-qm", f"change {self.n}")

    def round(self, at: int, *, live: bool = False, handed_off: bool = False) -> None:
        """Run one watch round ``at`` seconds in; ``live`` when an attempt still runs."""
        env = {
            **os.environ,
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "REAL_UV": _real_uv(),
            "NOW": str(T0 + at),
            "CALLS": str(self.calls),
            "LIVE": "yes" if live else "no",
            "DEV_ORG_HOME": str(self.home),
            "RESTART_NEED_ROOT": str(ROOT),
            "LOOP_CODE_STATE": str(self.state),
            "LOOP_DRAINING": str(self.tmp / ("draining" if handed_off else "none")),
            "LOOP_PICKER": str(self.tmp / "picker"),
            "LOG": str(self.log),
            "BLOCKED_FILE": str(self.tmp / "BLOCKED"),
            "RESTART_MIN_PERIOD": "1800",
            "RESTART_WAIT_BOUND_S": "1200",
        }
        done = subprocess.run(
            ["bash", "-c", _round_script()], cwd=ROOT, env=env, capture_output=True, text=True, check=False
        )
        assert done.returncode == 0, done.stderr

    def calls_made(self, what: str) -> list[int]:
        """The moments, in seconds after the start, the watch did ``what``."""
        rows = [line.split() for line in self.calls.read_text().splitlines()]
        return [int(row[0]) - T0 for row in rows if row[1] == what]

    def log_lines(self, text: str) -> list[str]:
        return [line for line in self.log.read_text().splitlines() if text in line]


def _real_uv() -> str:
    done = subprocess.run(["bash", "-c", "command -v uv"], capture_output=True, text=True, check=True)
    return done.stdout.strip()


def test_a_docs_only_merge_leaves_the_loop_running_with_one_line_per_head(tmp_path: pathlib.Path) -> None:
    """AC1: no restart, and the reason is logged once for each new main head."""
    rig = _Rig(tmp_path)

    rig.merge("docs/guide.md")
    rig.round(60)
    rig.round(120)  # the same head again: nothing new to say
    rig.merge("tests/test_x.py")
    rig.round(180)

    assert rig.calls_made("interrupt") == []
    kept = rig.log_lines("loop keeps running:")
    assert len(kept) == 2
    assert kept[0].endswith("loop keeps running: only docs/ changed")
    assert kept[1].endswith("loop keeps running: only docs/ and tests/ changed")


def test_a_source_merge_restarts_only_after_the_running_attempt_ends(tmp_path: pathlib.Path) -> None:
    """AC2: a source change asks the loop to stop, and nothing is cut while an attempt runs."""
    rig = _Rig(tmp_path)

    rig.merge("src/dev_org/app.py")
    rig.round(60)
    rig.round(60 + 1500, live=True)  # past the wait bound, but an attempt is live

    assert rig.calls_made("interrupt") == [60]
    assert rig.log_lines("src/dev_org/app.py changed, which the running loop uses")
    assert rig.calls_made("kill") == []
    assert rig.calls_made("start") == []

    rig.round(60 + 1560)  # the attempt has ended and the loop never stopped

    assert rig.calls_made("kill") == [1620]
    assert rig.calls_made("start") == [1620]


def test_close_source_merges_restart_at_most_once_in_thirty_minutes(tmp_path: pathlib.Path) -> None:
    """AC3: merges 1, 10 and 40 minutes in ask for a restart at 1 and 40 minutes only."""
    rig = _Rig(tmp_path)
    (tmp_path / "draining").write_text(f'{{"pid": {os.getpid()}}}')

    for at in (60, 600, 2400):
        rig.merge(f"src/dev_org/m{at}.py")
        rig.round(at)
        rig.round(at + 30, handed_off=True)  # the old loop hands off; a fresh one starts

    assert rig.calls_made("interrupt") == [60, 2400]
