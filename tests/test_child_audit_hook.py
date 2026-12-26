"""A Python child process of a test cannot write the operator's folders (DEL-R38, issue #4872)."""

from __future__ import annotations

import subprocess
import sys
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pytest


def test_a_child_write_to_the_real_config_folder_is_refused(request: pytest.FixtureRequest) -> None:
    """The child's write fails before the file exists, naming the file and the test."""
    target = Path("~/.config/dev-org").expanduser() / f"child-audit-{uuid.uuid4().hex}.txt"
    code = f"open({str(target)!r}, 'w').write('x')"
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)

    assert result.returncode != 0
    assert "PermissionError" in result.stderr
    assert str(target) in result.stderr
    assert request.node.nodeid in result.stderr
    assert not target.exists()


def test_a_child_write_to_its_own_temporary_folder_runs(tmp_path: Path) -> None:
    """A child that writes only inside the test's temporary folder runs as before."""
    target = tmp_path / "note.txt"
    code = f"open({str(target)!r}, 'w').write('x')"
    subprocess.run([sys.executable, "-c", code], check=True)

    assert target.read_text(encoding="utf-8") == "x"
