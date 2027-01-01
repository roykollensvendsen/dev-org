"""The picture step's own Python can import all of dev_org (issue #1844).

Main's pictures were missing on every pull request for the Quality tab
because the step's Python lacked the database driver that ``dev_org.foundation.state``
imports. This runs the step's own command in this checkout.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from dev_org.adapters.gateway import pr_shots
from dev_org.adapters.gateway.pr_shots import text as pr_shots_text

ROOT = Path(__file__).resolve().parents[5]


@pytest.mark.skipif(shutil.which("uv") is None, reason="uv is not installed")
def test_pr_shots_regenerate_main_with_state_imported() -> None:
    cmd = [
        *pr_shots.PYTHON,
        "-c",
        "import dev_org.foundation.state, dev_org.foundation.state.backup, dev_org.entries.tui.shots",
    ]
    done = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=300, check=False)
    assert done.returncode == 0, done.stderr


def test_pr_shots_install_every_optional_package(tmp_path: Path) -> None:
    ran: list[list[str]] = []
    pr_shots.take(tmp_path, tmp_path, lambda cmd, _cwd: ran.append(list(cmd)))
    assert ran[0][:3] == ["uv", "run", "--all-extras"]


def test_a_failed_picture_comment_names_the_missing_piece_first() -> None:
    reason = (
        "RuntimeError: the regenerating command failed: Traceback (most recent call last):\n"
        '  File "src/dev_org/foundation/state/backup.py", line 31, in <module>\n'
        "    import psycopg\n"
        "ModuleNotFoundError: No module named 'psycopg'"
    )
    body = pr_shots_text.missing_body("a" * 40, reason)
    lines = [line for line in body.splitlines() if line]
    assert lines[1] == "**Missing:** ModuleNotFoundError: No module named 'psycopg'"
    assert body.index("**Missing:**") < body.index("Traceback")


def test_a_one_line_failure_is_named_as_it_is() -> None:
    assert pr_shots_text.missing_piece("OSError: no space left") == "OSError: no space left"
    assert pr_shots_text.missing_piece("") == "an unknown failure"
