"""Run a few of the suite's tests in a child pytest that owns its own world.

A child pytest loads the suite's ``conftest.py``, and with it the guard that
compares the operator's log before and after the run. Each parent test drops
``DEVORG_STATE_DIR``, so a child that inherits the parent's environment
compares the real operator's log under the home folder. On the delivery
machine the live loop appends to that log all the time, so the child ended in
"1 error" there and passed in CI, where nothing else runs (issue #1176).

The child here gets a state folder of its own, so its guard watches a log
nobody else writes, and the ``dev-org`` of this checkout rather than whichever
one the machine has on its PATH.
"""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import sys

from dev_org.state import forms

ROOT = pathlib.Path(__file__).parent.parent

#: The child's arguments that switch off the parallel workers and coverage. A
#: child that inherits the parent's ``--cov`` writes into the parent's coverage
#: file and crashes on it (issues #1727 and #2063).
NO_PLUGINS = ("-p", "no:xdist", "-p", "no:cov")

#: What the parent's run hands down that would bring the plugins back: CI's
#: options (``-n auto --cov``), and the worker and coverage settings.
PLUGIN_ENV_PREFIXES = ("PYTEST_ADDOPTS", "PYTEST_XDIST_", "COV_CORE_")


def without_plugins(env: dict[str, str]) -> dict[str, str]:
    """The environment with nothing that would start workers or coverage in the child."""
    return {k: v for k, v in env.items() if not k.startswith(PLUGIN_ENV_PREFIXES)}


def this_checkouts_command() -> str | None:
    """The `dev-org` installed next to the running Python, else the one on PATH."""
    beside = pathlib.Path(sys.executable).with_name("dev-org")
    if beside.is_file():
        return str(beside)
    return shutil.which("dev-org")


def isolated_env(tmp_path: pathlib.Path, base: dict[str, str] | None = None) -> dict[str, str]:
    """The parent's environment, with a state folder only the child uses."""
    env = dict(os.environ if base is None else base)
    own_state = tmp_path / "child-state"
    own_state.mkdir(exist_ok=True)
    env[forms.STATE_DIR_ENV] = str(own_state)
    return env


def child_pytest(
    env: dict[str, str], tmp_path: pathlib.Path, *arguments: str, timeout: float = 600
) -> subprocess.CompletedProcess[str]:
    """Run pytest on the suite in a child process with exactly this environment.

    The child keeps its temporary files under the parent test's ``tmp_path``,
    so it never numbers or sweeps folders in the temp root the parent run uses.
    """
    own_temp = tmp_path / "child-temp"
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-rs",
            "-p",
            "no:cacheprovider",
            f"--basetemp={own_temp}",
            *arguments,
        ],
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=env,
        check=False,
        timeout=timeout,
    )
