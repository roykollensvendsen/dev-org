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

from dev_org.foundation.state import forms

ROOT = pathlib.Path(__file__).parent.parent

#: What a parent run hands down that would start workers or coverage in a child.
PLUGIN_ENV_PREFIXES = ("PYTEST_ADDOPTS", "PYTEST_XDIST_", "COV_CORE_")


def this_checkouts_command() -> str | None:
    """The `dev-org` installed next to the running Python, else the one on PATH."""
    beside = pathlib.Path(sys.executable).with_name("dev-org")
    if beside.is_file():
        return str(beside)
    return shutil.which("dev-org")


def isolated_env(tmp_path: pathlib.Path, base: dict[str, str] | None = None) -> dict[str, str]:
    """The parent's environment, with a state and a config folder only the child uses.

    The child's folder guard watches both folders the settings name. With only
    the state moved, it still watched the operator's real config folder, where
    the live night watch writes its heartbeat, and blamed the test (issue #6951).
    """
    env = dict(os.environ if base is None else base)
    for setting, name in ((forms.STATE_DIR_ENV, "child-state"), (forms.CONFIG_DIR_ENV, "child-config")):
        own = tmp_path / name
        own.mkdir(exist_ok=True)
        env[setting] = str(own)
    return env


def plain_env(base: dict[str, str] | None = None) -> dict[str, str]:
    """An environment for a child pytest, without the parent's worker and coverage options.

    CI hands its own pytest options down (``-n auto --cov``). A child that
    took them would write and combine coverage files in the same folder as
    the parent run's workers, and on 20 December main went red when one
    read another's half-written file (INTERNALERROR in coverage's sqlite).
    A test that starts pytest itself passes this as the child's ``env``.
    """
    source = os.environ if base is None else base
    return {k: v for k, v in source.items() if not k.startswith(PLUGIN_ENV_PREFIXES)}


def child_pytest(
    env: dict[str, str], tmp_path: pathlib.Path, *arguments: str, timeout: float = 600
) -> subprocess.CompletedProcess[str]:
    """Run pytest on the suite in a child process with exactly this environment.

    The child keeps its temporary files under the parent test's ``tmp_path``,
    so it never numbers or sweeps folders in the temp root the parent run uses.
    """
    own_temp = tmp_path / "child-temp"
    child_env = plain_env(env)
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
        env=child_env,
        check=False,
        timeout=timeout,
    )
