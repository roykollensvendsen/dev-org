"""The sandboxed suite run refuses a write into the operator's folders (issue #5280).

``scripts/sandboxed_suite.sh`` runs pytest under ``bwrap`` with the two
dev-org folders mounted read-only (DEL-R38), so a child that is not Python,
such as a shell script, fails loudly on a leaked write and names the path.
Every test here points ``HOME`` at a temporary folder, so the folders the
script protects are pretend ones and the operator's own are never touched.
"""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess

import pytest

ROOT = pathlib.Path(__file__).parent.parent
SCRIPT = ROOT / "scripts" / "sandboxed_suite.sh"


def _bwrap_works() -> bool:
    """Say whether this machine can make a bwrap sandbox at all.

    A CI runner may lack bwrap, or forbid the user namespace it needs.
    """
    if shutil.which("bwrap") is None:
        return False
    probe = subprocess.run(["bwrap", "--dev-bind", "/", "/", "true"], capture_output=True, check=False)
    return probe.returncode == 0


needs_bwrap = pytest.mark.skipif(not _bwrap_works(), reason="bwrap cannot make a sandbox here")


def _run(
    home: pathlib.Path, command: str, *args: str, path: str | None = None
) -> subprocess.CompletedProcess[str]:
    """Run the script with a pretend home and the given stand-in command.

    Bash is started by its name, so the run wrapper on ``PATH`` logs it (issue #5203).
    """
    env = {**os.environ, "HOME": str(home), "LC_ALL": "C", "SANDBOX_COMMAND": command}
    if path is not None:
        env["PATH"] = path
    return subprocess.run(
        ["bash", str(SCRIPT), *args], capture_output=True, text=True, env=env, timeout=60, check=False
    )


@needs_bwrap
def test_a_shell_write_into_the_operator_folder_is_refused_and_named(tmp_path: pathlib.Path) -> None:
    """A shell child's write into the pretend state folder fails and names the path."""
    leak = tmp_path / ".local" / "state" / "dev-org" / "leak.txt"
    result = _run(tmp_path, f"echo leaked > {leak}")
    assert result.returncode != 0
    assert "Read-only file system" in result.stderr
    assert str(leak) in result.stderr
    assert not leak.exists()


@needs_bwrap
def test_the_config_folder_is_read_only_too(tmp_path: pathlib.Path) -> None:
    """The pretend config folder is protected the same way."""
    leak = tmp_path / ".config" / "dev-org" / "leak.txt"
    result = _run(tmp_path, f"touch {leak}")
    assert result.returncode != 0
    assert not leak.exists()


@needs_bwrap
def test_the_working_copy_stays_writable_and_arguments_pass_on(tmp_path: pathlib.Path) -> None:
    """A write in the working copy succeeds, and extra arguments reach the command."""
    result = _run(tmp_path, 'f=$(mktemp -p .) && rm "$f" && printf "%s\\n" "$@"', "-k", "some test")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["-k", "some test"]


def test_a_missing_bwrap_is_said_and_exits_3(tmp_path: pathlib.Path) -> None:
    """Without bwrap on the path the script says so and exits 3."""
    bash = shutil.which("bash")
    assert bash is not None
    only_bash = tmp_path / "bin"
    only_bash.mkdir()
    (only_bash / "bash").symlink_to(bash)
    result = _run(tmp_path, "true", path=str(only_bash))
    assert result.returncode == 3
    assert "bwrap is not installed" in result.stderr
