"""The terminal view owns a folder with its code, tests and rules (ADR-DEV-036, issue #1027).

An agent given the view should need only that folder: an agent file, the
view's rules, and tests that run alone in seconds.
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TUI = ROOT / "src" / "dev_org" / "tui"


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
    assert "uv run pytest src/dev_org/tui" in text


def test_the_main_specification_points_to_the_views_rules_instead_of_repeating_them():
    view = (TUI / "SPEC.md").read_text(encoding="utf-8")
    shared = (ROOT / "spec" / "README.md").read_text(encoding="utf-8")
    rule = "Tab moves forward and Shift+Tab back"
    assert rule in view
    assert rule not in shared
    assert "../src/dev_org/tui/SPEC.md" in shared


def test_the_views_own_tests_run_alone_in_under_a_minute():
    # One process took 47 s alone and 61 s beside the full suite (17
    # December); much of it is the screens waiting to settle, so four
    # processes share that wait and the run takes about 21 s alone.
    plugins = ["-p", "no:randomly", "-p", "no:cacheprovider"]
    started = time.monotonic()
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-n", "4", *plugins, str(TUI)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    elapsed = time.monotonic() - started
    assert done.returncode == 0, done.stdout[-2000:]
    assert " passed" in done.stdout
    assert elapsed < 60, f"the view's tests took {elapsed:.1f} s"
