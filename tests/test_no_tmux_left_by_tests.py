"""Tests end the tmux servers their commands start (issue #5412).

``dev-org attach`` starts a tmux server that outlives the test: 488 of them
were found on 28 December, holding 1.1 GB and their old temporary folders.
These tests run the suite's own tests in a nested pytest and look for a tmux
process that carries the nested run's token afterwards.
"""

from __future__ import annotations

import os
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import _tmux_leftovers
import pytest

ROOT = Path(__file__).parent.parent

pytestmark = pytest.mark.skipif(shutil.which("tmux") is None, reason="needs tmux")

#: The variable that marks every process a nested run starts.
_PROOF_VARIABLE = "DEVORG_TMUX_LEFT_PROOF"


def _tmux_with(token: str) -> list[int]:
    """The live tmux processes whose environment carries ``token``."""
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit() or not _tmux_leftovers.is_tmux(entry):
            continue
        if _tmux_leftovers.environ_of(entry).get(_PROOF_VARIABLE) == token:
            found.append(int(entry.name))
    return found


def _nested_pytest(*args: str, cwd: Path = ROOT) -> tuple[subprocess.CompletedProcess[str], list[int]]:
    """Run pytest under a fresh token; return its result and the tmux it left."""
    token = secrets.token_hex(8)
    env = {**os.environ, _PROOF_VARIABLE: token}
    env.pop("PYTEST_CURRENT_TEST", None)
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:randomly", "-p", "no:cacheprovider", *args]
    result = subprocess.run(
        command, cwd=cwd, env=env, capture_output=True, text=True, check=False, timeout=600
    )
    left = _tmux_with(token)
    for pid in left:
        _tmux_leftovers.end(pid, _tmux_leftovers.environ_of(Path("/proc") / str(pid)))
    return result, left


def test_attach_and_tmux_in_the_command_tests_leave_no_tmux_server() -> None:
    result, left = _nested_pytest(
        "tests/test_no_traceback.py",
        "tests/test_documented_commands.py",
        "-k",
        "attach or tmux",
    )
    assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-2000:]
    assert left == [], f"the command tests left tmux running: {left}"


_LEAKING_TEST = """
import os, subprocess, tempfile

def test_starts_a_tmux_server_and_leaves_it():
    folder = tempfile.mkdtemp(prefix="dt-", dir="/tmp")
    socket = os.path.join(folder, "s")
    subprocess.run(["tmux", "-S", socket, "new-session", "-d", "-s", "leak"], check=True)
"""

#: A conftest that loads the suite's own under another name and uses its tmux check.
_SUITE_GUARD = """
import importlib.util, sys
sys.path.insert(0, {tests!r})
spec = importlib.util.spec_from_file_location("suite_conftest", {tests!r} + "/conftest.py")
suite = importlib.util.module_from_spec(spec)
spec.loader.exec_module(suite)
no_tmux_server_is_left_running = suite.no_tmux_server_is_left_running
"""


def test_the_suite_fails_a_test_that_leaves_a_tmux_server_and_names_it(tmp_path: Path) -> None:
    (tmp_path / "test_leak.py").write_text(_LEAKING_TEST, encoding="utf-8")
    (tmp_path / "conftest.py").write_text(_SUITE_GUARD.format(tests=str(ROOT / "tests")), encoding="utf-8")
    result, left = _nested_pytest(str(tmp_path / "test_leak.py"), "--rootdir", str(tmp_path), cwd=tmp_path)
    assert left == [], f"the suite's guard did not end the server: {left}"
    assert result.returncode == 1, result.stdout[-3000:]
    assert "test_leak.py::test_starts_a_tmux_server_and_leaves_it left tmux running" in result.stdout


def test_a_server_the_test_started_is_found_and_ended(request: pytest.FixtureRequest) -> None:
    # A socket path must stay short, so the folder sits right under /tmp.
    folder = tempfile.mkdtemp(prefix="dt-", dir=Path("/") / "tmp")
    try:
        socket = str(Path(folder) / "s")
        subprocess.run(["tmux", "-S", socket, "new-session", "-d", "-s", "own"], check=True, timeout=10)
        ended = _tmux_leftovers.end_servers(request.node.nodeid)
        assert ended, "the server this test started was not found"
        assert _tmux_leftovers.servers_of(request.node.nodeid) == {}
    finally:
        shutil.rmtree(folder, ignore_errors=True)
