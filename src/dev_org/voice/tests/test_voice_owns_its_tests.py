"""The voice module keeps its own tests in its folder (MOD-R1, issue #5784).

A delivery on the voice module should read and change only that folder, so the
tests that belong to it and to no other module sit here, the suite still
collects them, and the module's guide says how to run them alone.
"""

from __future__ import annotations

import pathlib
import subprocess
import sys
import tomllib

from dev_org.commands.tests_owners import report

ROOT = pathlib.Path(__file__).resolve().parents[4]
HERE = pathlib.Path(__file__).resolve().parent
VOICE = "dev_org.voice"

#: The tests the eleven moved files held in ``tests/`` at commit 3dc06b367,
#: before the move; the folder holds them all, and this file's three as well.
MOVED_TESTS = 171


def test_no_voice_only_test_is_left_in_the_shared_folder() -> None:
    """The owners listing finds no file in ``tests/`` that only the voice module owns."""
    files = report(ROOT)["files"]
    left = [entry["path"] for entry in files if entry["owner"] == VOICE and not entry["shared"]]
    assert left == []
    assert len(list(HERE.glob("test_voice_*.py"))) >= 11


def test_the_suite_collects_the_voice_folder() -> None:
    """The suite's test paths name the folder, and it collects every moved test."""
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "src/dev_org/voice/tests" in config["tool"]["pytest"]["ini_options"]["testpaths"]
    run = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", str(HERE)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    collected = [line for line in run.stdout.splitlines() if "::" in line]
    assert len(collected) == MOVED_TESTS + 3, run.stdout[-2000:]


def test_the_guide_says_where_the_tests_are_and_how_to_run_them() -> None:
    """The module's guide names its test folder and the command that runs only those tests."""
    text = (HERE.parent / "AGENTS.md").read_text(encoding="utf-8")
    assert "`tests/`" in text
    assert "uv run pytest src/dev_org/voice" in text
