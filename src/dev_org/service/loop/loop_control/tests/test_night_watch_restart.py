"""The night watch asks the loop's own restart judgement before it restarts (DEL-R58, issue #6787).

Each round runs the watch's own ``loop_code_advanced``, cut from
``scripts/night-watch.sh``, over a throwaway rig checkout. The judgement runs
for real; only the interrupt, the start and the kill are stubbed.
"""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess

from dev_org.service.loop.loop_control.restart_range import restart_need_between

ROOT = pathlib.Path(__file__).resolve().parents[6]
WATCH = ROOT / "scripts" / "night-watch.sh"

_FUNCTIONS = (
    "write_loop_code_state",
    "names_live_pid",
    "loop_handed_off",
    "restart_need_line",
    "code_advance_restart_needed",
    "loop_code_advanced",
)

_STUBS = r"""
log() { echo "$*" >>"$LOG"; }
now_s() { echo 1000000; }
merged_pull_requests_ask_restart() { false; }
loop_restart_overdue() { false; }
kill_loop_processes() { echo kill >>"$CALLS"; }
start_loop() { echo start >>"$CALLS"; }
start_loop_without_stepping_on_live_delivery() { start_loop; }
loop_code_advanced || true
"""

# A ``uv`` that records the watch's interrupt and runs every other call for real.
_FAKE_UV = """#!/bin/sh
case "$*" in *interrupt*) echo interrupt >>"$CALLS"; exit 0 ;; esac
exec "$REAL_UV" "$@"
"""


class _Rig:
    """A rig checkout, the loop-code state the watch keeps, its log and its calls."""

    def __init__(self, tmp: pathlib.Path) -> None:
        self.tmp = tmp
        self.home = tmp / "rig"
        self.home.mkdir()
        self.git("init", "-q")
        (tmp / "bin").mkdir()
        uv = tmp / "bin" / "uv"
        uv.write_text(_FAKE_UV)
        uv.chmod(0o755)
        self.log = tmp / "watch.log"
        self.calls = tmp / "calls"
        self.log.touch()
        self.calls.touch()
        self.started = self.merge("README.md")
        (tmp / "loop-code-state").write_text(f"started={self.started}\n")

    def git(self, *words: str) -> str:
        done = subprocess.run(
            ["git", "-C", str(self.home), "-c", "user.name=t", "-c", "user.email=t@t", *words],
            check=True,
            capture_output=True,
            text=True,
        )
        return done.stdout.strip()

    def merge(self, path: str) -> str:
        """Land one commit that changes ``path``; its commit id."""
        target = self.home / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(path)
        self.git("add", path)
        self.git("commit", "-qm", f"change {path}")
        return self.git("rev-parse", "HEAD")

    def round(self) -> None:
        """Run one round of the watch's code-advance check."""
        cut = [f"eval \"$(sed -n '/^{name}() {{/,/^}}/p' {WATCH})\"" for name in _FUNCTIONS]
        env = {
            **os.environ,
            "PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}",
            "REAL_UV": shutil.which("uv") or "uv",
            "CALLS": str(self.calls),
            "DEV_ORG_HOME": str(self.home),
            "RESTART_NEED_ROOT": str(ROOT),
            "LOOP_CODE_STATE": str(self.tmp / "loop-code-state"),
            "LOOP_DRAINING": str(self.tmp / "none"),
            "LOOP_PICKER": str(self.tmp / "picker"),
            "LOG": str(self.log),
            "BLOCKED_FILE": str(self.tmp / "BLOCKED"),
            "RESTART_MIN_PERIOD": "1800",
        }
        script = "set -u\n" + "\n".join(cut) + _STUBS
        done = subprocess.run(
            ["bash", "-c", script], cwd=ROOT, env=env, capture_output=True, text=True, check=False
        )
        assert done.returncode == 0, done.stderr

    def made(self) -> list[str]:
        return self.calls.read_text().splitlines()

    def lines(self, text: str) -> list[str]:
        return [line for line in self.log.read_text().splitlines() if text in line]


def test_the_watch_keeps_the_loop_for_a_docs_only_merge(tmp_path: pathlib.Path) -> None:
    """AC1: the watch answers as the loop's own judgement does, and asks no restart."""
    rig = _Rig(tmp_path)
    head = rig.merge("docs/guide.md")

    rig.round()

    loop_says = restart_need_between(rig.home, rig.started, head)
    assert not loop_says.restart
    assert rig.made() == []
    assert rig.lines("loop keeps running:")[0].endswith(f"loop keeps running: {loop_says.reason}")


def test_the_watch_restarts_for_a_source_change(tmp_path: pathlib.Path) -> None:
    """AC2: a change to the program's source still asks the loop to stop at its boundary."""
    rig = _Rig(tmp_path)
    rig.merge("src/dev_org/app.py")

    rig.round()

    assert rig.made() == ["interrupt"]
    assert rig.lines("src/dev_org/app.py changed, which the running loop uses; graceful restart")
    assert rig.lines("loop keeps running") == []


def test_a_kept_loop_writes_one_line_with_the_reason(tmp_path: pathlib.Path) -> None:
    """AC3: rounds over the same head log the kept loop once, naming what changed."""
    rig = _Rig(tmp_path)
    head = rig.merge("tests/test_x.py")

    rig.round()
    rig.round()

    kept = rig.lines("keeps running")
    assert kept == [f"code advanced ({rig.started} -> {head}); loop keeps running: only tests/ changed"]
