"""The check box names a tool its checks need before any check starts (issue #3230)."""

from __future__ import annotations

import operator
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.machines.runtime.check_box import CheckBox
from dev_org.adapters.machines.runtime.tools import ToolMissingError, first_tool
from dev_org.core.board.loop.board_loop.policy import (
    DETERMINISTIC_FAILURE_REASONS,
    TRANSIENT_FAILURE_REASONS,
    failure_engine,
    failure_reason,
)
from dev_org.core.delivery.steps.delivery.tests.test_delivery import _make_runner
from dev_org.model.contracts.delivery_error import ENVIRONMENT_FAULT, MissingToolError

if TYPE_CHECKING:
    import pathlib

_FAKE_PODMAN = '#!/bin/sh\necho "podman $*"\n'


def _program(folder: pathlib.Path, name: str, text: str = "#!/bin/sh\n") -> pathlib.Path:
    """An executable file in ``folder``."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(text)
    path.chmod(0o755)
    return path


def _box(tmp_path: pathlib.Path) -> CheckBox:
    """A box whose container program only prints what it was asked to run."""
    podman = _program(tmp_path / "podman-bin", "podman", _FAKE_PODMAN)
    return CheckBox(git_dir=tmp_path / "no-git", forbidden=(tmp_path / "keys",), command=str(podman))


def test_a_missing_tool_stops_the_box_naming_the_tool_and_the_path(tmp_path: pathlib.Path) -> None:
    """With cargo off the path the box makes no container and names cargo and where it looked."""
    no_cargo = tmp_path / "bin"
    no_cargo.mkdir()
    tree = tmp_path / "tree"
    tree.mkdir()

    with pytest.raises(ToolMissingError) as stopped:
        _box(tmp_path)("cargo test", cwd=tree, env={"PATH": str(no_cargo)}, timeout=10)

    assert (stopped.value.filename, stopped.value.filename2) == ("cargo", str(no_cargo))
    assert "cargo" in str(stopped.value)
    assert str(no_cargo) in str(stopped.value)


def test_a_delivery_without_cargo_ends_as_an_environment_fault_the_loop_parks(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real check step raises a delivery error the loop parks, never retries, nor blames on an engine."""
    no_cargo = tmp_path / "bin"
    no_cargo.mkdir()
    monkeypatch.setenv("PATH", str(no_cargo))
    workspace = tmp_path / "repo"
    workspace.mkdir()
    tree = tmp_path / "tree"
    tree.mkdir()
    runner, _git = _make_runner(workspace, verify_commands=("cargo test",))
    vars(runner).update(_active_worktree=tree, check_runner=_box(tmp_path))

    with pytest.raises(MissingToolError) as stopped:
        operator.methodcaller("_verify", branch="devorg/3230-x")(runner)

    assert "cargo" in str(stopped.value)
    assert str(no_cargo) in str(stopped.value)
    assert failure_reason(stopped.value) == ENVIRONMENT_FAULT
    assert ENVIRONMENT_FAULT in DETERMINISTIC_FAILURE_REASONS
    assert ENVIRONMENT_FAULT not in TRANSIENT_FAILURE_REASONS
    assert failure_engine(stopped.value) is None


def test_a_python_projects_check_runs_in_the_box_as_before(tmp_path: pathlib.Path) -> None:
    """With uv on the path the usual check reaches the container unchanged."""
    tools = tmp_path / "bin"
    _program(tools, "uv")
    tree = tmp_path / "tree"
    tree.mkdir()
    command = "uv run --all-extras dev-org check"

    done = _box(tmp_path)(command, cwd=tree, env={"PATH": str(tools)}, timeout=10)

    assert done.returncode == 0, done.stderr
    assert done.stdout.rstrip().endswith(f"check {command}")


@pytest.mark.parametrize(
    ("command", "tool"),
    [("cargo test", "cargo"), ("RUST_LOG=1 cargo test", "cargo"), ("cd x && make", None), ("", None)],
)
def test_the_tool_a_check_starts_is_its_first_program(command: str, tool: str | None) -> None:
    """Variables set for the command are skipped, and a word the shell runs itself needs no program."""
    assert first_tool(command) == tool
