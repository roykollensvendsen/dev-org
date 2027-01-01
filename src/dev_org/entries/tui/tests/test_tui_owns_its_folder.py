"""The terminal view owns a folder with its code, tests and rules (ADR-DEV-036, issue #1027).

An agent given the view should need only that folder: an agent file, the
view's rules, and tests that run alone in seconds.
"""

from __future__ import annotations

import os
import resource
import subprocess
import sys
import time
from pathlib import Path

import pytest
from _nested_run import plain_env

ROOT = Path(__file__).resolve().parents[5]
TUI = ROOT / "src" / "dev_org" / "entries" / "tui"


def test_the_view_folder_holds_its_code_tests_and_recorded_screens():
    for name in ("command.py", "app.py", "model.py", "health.py"):
        assert (TUI / name).is_file(), name
    assert (TUI / "tests" / "test_top_snapshots.py").is_file()
    assert any((TUI / "tests" / "snapshots" / "top").glob("*.txt"))
    assert not (ROOT / "tests" / "snapshots" / "top").exists()
    assert not list((ROOT / "tests").glob("test_top_*.py"))


def test_the_agent_file_says_purpose_imports_and_how_to_test():
    text = (TUI / "AGENTS.md").read_text(encoding="utf-8")
    for heading in ("## What it is for", "## What it may use", "## How to run its tests"):
        assert heading in text, heading
    assert "uv run pytest src/dev_org/entries/tui" in text


def test_the_main_specification_points_to_the_views_rules_instead_of_repeating_them():
    view = (TUI / "SPEC.md").read_text(encoding="utf-8")
    shared = (ROOT / "spec" / "README.md").read_text(encoding="utf-8")
    rule = "Tab moves forward and Shift+Tab back"
    assert rule in view
    assert rule not in shared
    assert "../src/dev_org/entries/tui/SPEC.md" in shared


@pytest.mark.speed
@pytest.mark.skip(
    reason=(
        "the same run is timed, with a cap, by tests/test_tui_module_time.py; after the "
        "test move of 30.12 (PR #6032) each child run of the view's folder took most of "
        "a CI group's 30 minutes, and two of them in one group cancelled it"
    )
)
def test_the_views_own_tests_run_alone_in_under_a_minute():
    # One process took 47 s alone and 61 s beside the full suite (17
    # December); much of it is the screens waiting to settle, so four
    # processes share that wait and the run takes about 21 s alone.
    # Beside the full parallel suite the wall clock measures the machine's
    # load (75 s once, issue #272), so there the bound is on the processor
    # time the run used (about 47 s alone). Load still moves it, since the
    # screens poll while they settle: 124.5 s beside the suite on 17
    # December (issue #1351's branch), so the bound leaves room above that.
    # 185.3 s on 20 December at a load average of 34 (issue #2076's branch,
    # which does not touch the view), so the bound was 240 s. 282.7 s the
    # same day at a load average near 20 on 12 processors (issue #2191's
    # branch, which does not touch the view either), so the bound is 360 s.
    plugins = ["-p", "no:randomly", "-p", "no:cacheprovider"]
    if "PYTEST_XDIST_WORKER" in os.environ:
        # Beside the suite, a second copy of the view's key-timing tests
        # measures the doubled load, not the keys: one missed 0.2 s there on
        # issue #1030's branch. The suite runs those tests once on its own.
        # The big-trace read's processor-time bound missed the same way on
        # issue #1648's branch, though its own run passed. The quality tab's
        # tenth-of-a-second key tests missed the same way on issue #2273's
        # branch, which does not touch the view.
        plugins += [
            "-k",
            "not fifth_of_a_second and not tenth_of_a_second and not big_trace_is_ready_quickly",
        ]
    cpu_before = _children_cpu()
    started = time.monotonic()
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-n", "4", *plugins, str(TUI)],
        cwd=ROOT,
        env=plain_env(),
        capture_output=True,
        text=True,
        check=False,
        # Without a limit this child used up a CI group's 30 minutes after the
        # test move of 30.12 (PR #6032); a run past ten minutes fails here instead.
        timeout=600,
    )
    elapsed = time.monotonic() - started
    cpu = _children_cpu() - cpu_before
    assert done.returncode == 0, done.stdout[-2000:]
    assert " passed" in done.stdout
    assert cpu < 360, f"the view's tests used {cpu:.1f} s of processor time"
    if "PYTEST_XDIST_WORKER" not in os.environ:
        assert elapsed < 60, f"the view's tests took {elapsed:.1f} s"


def _children_cpu() -> float:
    used = resource.getrusage(resource.RUSAGE_CHILDREN)
    return used.ru_utime + used.ru_stime
