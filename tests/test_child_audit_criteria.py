"""Pin the three acceptance criteria of the child-process audit hook (issue #4872).

The suite's conftest puts ``tests/_child_audit/`` on ``PYTHONPATH``, so every
Python child process a test starts imports its ``sitecustomize.py`` and refuses
a write to the operator's real dev-org folders. These proofs exercise each
acceptance criterion: the refusal of a real write, the pass of a write to a
test's own temporary folder, and the reach of the hook through ``PYTHONPATH``
inside a parallel worker process.
"""

from __future__ import annotations

import subprocess
import sys
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pytest

_TESTS_DIR = Path(__file__).resolve().parent

_WORKER_TESTS = """
import subprocess
import sys


def test_minds_its_own():
    assert True


def test_a_child_writes_the_state_folder():
    code = "open({target!r}, 'w').write('stop')"
    subprocess.run([sys.executable, '-c', code], check=True)
"""


def test_a_child_write_to_the_real_config_folder_is_refused(
    request: pytest.FixtureRequest,
) -> None:
    """The child's write to the operator's real config folder fails before the file exists."""
    target = Path("~/.config/dev-org").expanduser() / f"child-audit-{uuid.uuid4().hex}.txt"
    code = f"open({str(target)!r}, 'w').write('x')"
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)

    assert result.returncode != 0
    assert "PermissionError" in result.stderr
    assert str(target) in result.stderr
    assert request.node.nodeid in result.stderr
    assert not target.exists()


def test_a_child_write_inside_its_own_temporary_folder_runs(tmp_path: Path) -> None:
    """A child that writes only inside the test's temporary folder runs as before."""
    target = tmp_path / "note.txt"
    code = f"open({str(target)!r}, 'w').write('x')"
    subprocess.run([sys.executable, "-c", code], check=True)

    assert target.read_text(encoding="utf-8") == "x"


def test_the_child_hook_reaches_a_parallel_worker_process(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A child in a worker refuses the write, reached through PYTHONPATH (criterion 3)."""
    home = pytester.path.parent / f"{pytester.path.name}-operator"
    state = home / ".local" / "state" / "dev-org"
    (state / "log").mkdir(parents=True)
    (home / ".config" / "dev-org").mkdir(parents=True)
    target = state / "loop-stop"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PYTHONPATH", str(_TESTS_DIR))
    for name in ("XDG_STATE_HOME", "XDG_CONFIG_HOME", "DEVORG_STATE_DIR", "DEVORG_CONFIG_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("DEVORG_LOG_DIR", raising=False)
    pytester.makeconftest((_TESTS_DIR / "conftest.py").read_text(encoding="utf-8"))
    pytester.makepyfile(test_nested=_WORKER_TESTS.format(target=str(target)))
    result = pytester.runpytest_subprocess("-n", "2", "-p", "no:cacheprovider")
    output = result.stdout.str()

    assert result.ret != 0
    assert "test_a_child_writes_the_state_folder" in output
    assert "may not change the operator's dev-org folders" in output
    assert not target.exists()
