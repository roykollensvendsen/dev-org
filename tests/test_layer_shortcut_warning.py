"""The warning about a layer pair that gains a shortcut, on two small repositories (issue #3431)."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from types import ModuleType

    import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # A dataclass looks its module up by name, so the script is known before it runs.
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


_load("check_shortcuts")
check_layer_shortcuts = _load("check_layer_shortcuts")

#: A command that goes through the front door, and one that reaches past it into the core.
ON_MAIN = "from dev_org import service\nfrom dev_org.core import merge\n"
COMMAND = Path("src") / "dev_org" / "commands" / "ship.py"
#: Who commits in the throwaway repository, with no hook of the developer's own.
GIT_SETTINGS = ("-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.hooksPath=/dev/null")


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *GIT_SETTINGS, *args], check=True, capture_output=True)


def _branch(tmp_path: Path, text: str) -> Path:
    """A repository whose ``main`` holds ``ON_MAIN`` and whose checked-out branch holds ``text``."""
    repo = tmp_path / "repo"
    (repo / COMMAND).parent.mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    (repo / COMMAND).write_text(ON_MAIN)
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "main")
    _git(repo, "checkout", "-q", "-b", "work")
    (repo / COMMAND).write_text(text)
    _git(repo, "commit", "-q", "-a", "--allow-empty", "-m", "work")
    return repo


def _warned(repo: Path, capsys: pytest.CaptureFixture[str]) -> list[str]:
    assert check_layer_shortcuts.main(["--base", "main", "--root", str(repo)]) == 0
    return capsys.readouterr().out.splitlines()


def test_a_new_interface_to_adapter_import_gets_one_line_naming_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _branch(tmp_path, "# moved down\n" + ON_MAIN + "from dev_org.gateway.github import client\n")
    assert _warned(repo, capsys) == [f"commands -> gateway: 0 -> 1 shortcut(s); new: {COMMAND.as_posix()}:4"]


def test_a_branch_that_adds_no_shortcut_prints_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _branch(tmp_path, "# moved down\n" + ON_MAIN + "from dev_org import service as again\n")
    assert _warned(repo, capsys) == []


def test_the_core_reaching_into_an_adapter_counts_as_its_own_pair() -> None:
    profile = check_layer_shortcuts.quality_profile.CLEAN
    found = check_layer_shortcuts.file_shortcuts(
        "src/dev_org/core/merge/step.py", "from dev_org.agents import acp\n", profile
    )
    assert found == [("src/dev_org/core/merge/step.py", 1, ("core", "agents"))]
