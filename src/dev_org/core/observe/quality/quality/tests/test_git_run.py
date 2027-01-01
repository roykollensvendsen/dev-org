"""One shared way to run a plain git command, with no GitHub adapter (issue #3382)."""

from __future__ import annotations

import ast
import pathlib
import shutil
import subprocess

import pytest

from dev_org.core.observe.quality.quality.profile import CLEAN
from dev_org.foundation.support import git_run

#: The two loop commands that need git and no GitHub adapter.
COMMANDS = pathlib.Path(__file__).resolve().parents[7] / "src" / "dev_org" / "entries" / "commands"
GIT_ONLY = ("work/workspace_round.py", "work/shared_failure_wiring.py")


def _imported(source: str) -> set[str]:
    """Every dotted name ``source`` imports, nested and ``from x import y`` ones included."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def _gateway_imports(source: str) -> list[str]:
    return sorted(name for name in _imported(source) if f"{name}.".startswith("dev_org.adapters.gateway."))


def test_the_two_loop_commands_import_no_github_adapter() -> None:
    # Both forms a command could use are caught, so an empty answer below means something.
    assert _gateway_imports("from dev_org.adapters.gateway import github_dir") == [
        "dev_org.adapters.gateway.github_dir"
    ]
    assert _gateway_imports("import dev_org.adapters.gateway.github_dir") == [
        "dev_org.adapters.gateway.github_dir"
    ]
    assert _gateway_imports("from dev_org.adapters import gateway") == ["dev_org.adapters.gateway"]
    for name in GIT_ONLY:
        source = (COMMANDS / name).read_text(encoding="utf-8")
        assert "dev_org.foundation.support.git_run.run_git" in _imported(source), name
        assert _gateway_imports(source) == [], name


def test_git_answers_with_its_exit_code_and_output(tmp_path: pathlib.Path) -> None:
    assert git_run.run_git(tmp_path, ["init", "-q", "-b", "main"]) == (0, "")
    assert git_run.run_git(tmp_path, ("symbolic-ref", "HEAD")) == (0, "refs/heads/main\n")


def test_a_failed_git_command_is_returned_and_not_raised(tmp_path: pathlib.Path) -> None:
    code, output = git_run.run_git(tmp_path / "missing", ["status"])
    assert code != 0
    assert output == ""


def test_a_git_command_is_stopped_after_120_seconds(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def hang(command: list[str], *, timeout: float, **_: object) -> None:
        raise subprocess.TimeoutExpired(command, timeout)

    monkeypatch.setattr(subprocess, "run", hang)
    with pytest.raises(RuntimeError, match=r"ran past its time limit of 120 s$") as stopped:
        git_run.run_git(tmp_path, ["status"])
    assert isinstance(stopped.value.__cause__, subprocess.TimeoutExpired)
    assert git_run.GIT_TIMEOUT_SECONDS == 120


def test_a_missing_git_is_named(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    with pytest.raises(RuntimeError, match=r"^git is not installed$"):
        git_run.run_git(tmp_path, ["status"])


def test_the_git_runner_is_placed_in_the_support_layer() -> None:
    assert CLEAN.members["foundation.support.git_run"] == "support"
