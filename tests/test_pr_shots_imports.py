"""The picture step's own Python can import all of dev_org (issue #1844).

Main's pictures were missing on every pull request for the Quality tab
because the step's Python lacked the database driver that ``dev_org.state``
imports. This runs the step's own command in this checkout.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from dev_org.gateway import pr_shots

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(shutil.which("uv") is None, reason="uv is not installed")
def test_pr_shots_regenerate_main_with_state_imported() -> None:
    cmd = [*pr_shots.PYTHON, "-c", "import dev_org.state, dev_org.state.backup, dev_org.tui.shots"]
    done = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=300, check=False)
    assert done.returncode == 0, done.stderr
