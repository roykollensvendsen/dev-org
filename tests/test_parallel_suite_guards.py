"""The #642 operator guards stay active inside every xdist worker process (t-GH-653).

The suite runs in parallel (`-n auto`) and in a shuffled order. xdist runs
each test in its own worker *process*, and ``pytest-randomly`` reorders the
tests, so a guard that only fired in the main process or only in one fixed
order would let a worker touch the operator's live state and go gray. This
file pins that ``the_operators_loop_is_left_alone`` — the audit hook that
refuses a write to an operator folder — is active inside a worker.

The proof spawns a child pytest under xdist (`-n 2`) that imports the same
``tests/conftest.py`` (so the audit hook registers in that worker process),
points the operator folders at a throwaway stand-in, and tries to write the
``loop-stop`` marker. The child asserts the write was refused and recorded:
we ask the child to fail loudly if the guard was *not* active. A green child
run therefore *is* the proof — it only passes because the worker refused the
write. No touch ever reaches the real operator folders: the stand-in is a
throwaway path and the guard raises before any write lands.
"""

from __future__ import annotations

import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).parent.parent

#: The child test the proof drives: it tries to write the ``loop-stop``
#: marker into a stand-in operator folder inside an xdist worker. It passes
#: only when the guard (registered from ``tests/conftest.py`` in that worker)
#: refuses and records the write; it fails loudly when the guard is absent.
_PROBE = """
import os
import pathlib
import sys

sys.path.insert(0, "__TESTS_DIR__")
import conftest

# The operator's log file name, imported the same way conftest reads it, so
# the probe can reach the log guard's shared store file too.
from dev_org.core.log import STORE_FILENAME


def test_operator_loop_guard_is_active_in_this_worker(tmp_path, monkeypatch):
    stand_in = tmp_path / "operator-state"
    stand_in.mkdir()
    monkeypatch.setattr(conftest, "OPERATOR_FOLDERS", (os.path.realpath(stand_in),))
    marker = stand_in / "loop-stop"
    try:
        marker.write_text("", encoding="utf-8")
    except PermissionError:
        assert conftest.OPERATOR_WRITES, "the guard refused but recorded nothing"
        conftest.OPERATOR_WRITES.clear()
        return
    raise AssertionError(
        "the guard was not active in this worker: the operator-folder write was not refused"
    )


def test_operator_log_guard_is_active_in_this_worker(tmp_path, monkeypatch):
    # The log guard (`the_operators_log_is_left_alone`) also compares the
    # operator's store and kept file byte for byte. Prove the write that only
    # a live delivery of the operator makes is refused inside a worker: point
    # the operator "log dir" at a stand-in and try to append an event.
    stand_in = tmp_path / "operator-log"
    stand_in.mkdir()
    monkeypatch.setattr(conftest, "OPERATOR_FOLDERS", (os.path.realpath(stand_in),))
    store = stand_in / STORE_FILENAME
    try:
        store.write_text("{'event_type':'delivery.started'}\\n", encoding="utf-8")
    except PermissionError:
        # The write was refused by the audit hook in this worker: the guard
        # that keeps the operator's log intact is live here too.
        assert conftest.OPERATOR_WRITES, "the log guard refused but recorded nothing"
        conftest.OPERATOR_WRITES.clear()
        return
    raise AssertionError("the log guard was not active: an operator-log append was not refused")
"""


def _write_probe_in(tmp_dir: pathlib.Path) -> pathlib.Path:
    tmp_dir.mkdir(exist_ok=True)
    probe = tmp_dir / "probe_guard.py"
    probe.write_text(
        _PROBE.replace("__TESTS_DIR__", str(ROOT / "tests")), encoding="utf-8"
    )
    return probe


def test_the_operator_loop_guard_is_active_inside_an_xdist_worker(tmp_path: pathlib.Path) -> None:
    """A worker that touches an operator folder is failed by the guard in that worker."""
    probe = _write_probe_in(tmp_path / "probe")
    r = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-n", "2", str(probe)],
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=False,
        timeout=180,
    )
    report = r.stdout + r.stderr
    assert r.returncode == 0, f"the guard proof run failed:\n{report}"
    assert "2 passed" in report, f"the worker never ran the guard probes:\n{report}"
