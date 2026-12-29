"""The tests that need a real engine run on a schedule on main (issue #5565).

GEN-R52 keeps the ordinary checks free of real engines and asks for a
scheduled run of the ``real_engine`` tests on main. These tests read that
workflow, so a later edit cannot quietly drop the schedule, let it run off
main or for a pull request, or select other tests. They also run its key
check, which must end green and name the secret when no key is set.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "real-engines.yml"
ENGINE_KEY_NAME = "CLAUDE_CODE_OAUTH_TOKEN"


def _text() -> str:
    return WORKFLOW.read_text()


def _triggers() -> str:
    """The workflow's ``on:`` block, without its comments."""
    match = re.search(r"^on:\n(.*?)(?=^\S)", _text(), re.MULTILINE | re.DOTALL)
    assert match, "real-engines.yml has no `on:` block"
    return re.sub(r"\s*#.*", "", match.group(1))


def _steps() -> list[str]:
    """Each step of the one job, as its own block of text."""
    steps = _text().partition("\n    steps:\n")[2]
    return re.split(r"^      - ", steps, flags=re.MULTILINE)[1:]


def _key_check_script() -> str:
    """The shell lines of the first step, the one that looks for the key."""
    script = _steps()[0].partition("run: |\n")[2]
    return "\n".join(line.removeprefix("          ") for line in script.splitlines())


def test_it_runs_by_the_clock_or_by_hand_and_never_for_a_pull_request() -> None:
    """A weekly time and a start by hand are its only triggers."""
    assert re.search(r'^    - cron: "\d+ \d+ \* \* [0-6]"$', _triggers(), re.MULTILINE)
    started_by = re.findall(r"^  ([a-z_]+):", _triggers(), re.MULTILINE)
    assert sorted(started_by) == ["schedule", "workflow_dispatch"]


def test_it_runs_on_main_only() -> None:
    """A start by hand on another branch skips the one job."""
    jobs = _text().partition("\njobs:\n")[2]
    assert re.findall(r"^  ([a-z-]+):$", jobs, re.MULTILINE) == ["real-engines"]
    assert "    if: github.ref == 'refs/heads/main'\n" in jobs


def test_it_runs_only_the_real_engine_tests_with_the_opt_in_set() -> None:
    """The one pytest step selects the marker and sets the opt-in of conftest."""
    runs = [step for step in _steps() if "pytest" in step]
    assert len(runs) == 1
    assert re.search(r"^        run: uv run pytest .*-m real_engine tests$", runs[0], re.MULTILINE)
    assert '          DEVORG_REAL_ENGINES: "1"\n' in runs[0]


def test_every_step_after_the_key_check_waits_for_the_key() -> None:
    """Without the key nothing is checked out, installed or started."""
    later = _steps()[1:]
    assert later
    for step in later:
        assert "if: steps.key.outputs.set == 'true'" in step, step


def test_a_red_run_is_reported_on_the_board_after_the_tests() -> None:
    """The step after the tests runs the red-run script on their report, even when they failed."""
    last = _steps()[-1]
    assert "uv run python scripts/red_run_issue.py --junit .devorg/real-engines.xml" in last
    assert "&& !cancelled()" in last
    assert "--junitxml=.devorg/real-engines.xml" in _steps()[-2]
    assert "  issues: write\n" in _text().partition("\njobs:\n")[0]


@pytest.mark.skipif(shutil.which("bash") is None, reason="the key check is a bash script")
def test_a_missing_key_ends_green_with_one_line_naming_the_secret(tmp_path: Path) -> None:
    """The key check, run with an empty key, exits 0 and says which secret is missing."""
    output = tmp_path / "output"
    env = {"PATH": os.environ["PATH"], "ENGINE_KEY": "", "GITHUB_OUTPUT": str(output)}
    result = subprocess.run(
        ["bash", "-e", "-c", _key_check_script()],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert len(lines) == 1
    assert ENGINE_KEY_NAME in lines[0]
    assert output.read_text() == "set=false\n"
    assert f"ENGINE_KEY: ${{{{ secrets.{ENGINE_KEY_NAME} }}}}" in _steps()[0]
