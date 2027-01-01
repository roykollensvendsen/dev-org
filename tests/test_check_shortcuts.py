"""The warning about new shortcuts past the core's front doors, on a small repository (issue #3423)."""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_shortcuts.py"
SPEC = importlib.util.spec_from_file_location("check_shortcuts", SCRIPT)
assert SPEC is not None
assert SPEC.loader is not None
check_shortcuts = importlib.util.module_from_spec(SPEC)
# A dataclass looks its module up by name, so the script is known before it runs.
sys.modules["check_shortcuts"] = check_shortcuts
SPEC.loader.exec_module(check_shortcuts)

#: A command that goes through the front door, and one that reaches past it into the core.
ON_MAIN = "from dev_org.service.loop import service\nfrom dev_org.core.merge.steps import merge\n"
COMMAND = Path("src") / "dev_org" / "entries" / "commands" / "ship.py"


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
    assert check_shortcuts.main(["--base", "main", "--root", str(repo)]) == 0
    return capsys.readouterr().out.splitlines()


def test_a_branch_that_adds_a_shortcut_gets_one_line_naming_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _branch(
        tmp_path, "# moved down\n" + ON_MAIN + "from dev_org.adapters.gateway.github import client\n"
    )
    assert _warned(repo, capsys) == [
        (
            f"{COMMAND.as_posix()}:4: new shortcut to dev_org.adapters.gateway.github;"
            " reach it through the service layer, the core's front door, instead"
        )
    ]


def test_a_branch_that_removes_a_shortcut_gets_no_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _branch(tmp_path, "from dev_org.service.loop import service\n")
    assert _warned(repo, capsys) == []


def test_an_unchanged_branch_gets_no_warning(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _branch(tmp_path, ON_MAIN)
    assert _warned(repo, capsys) == []


def test_a_relative_import_inside_a_function_is_also_a_shortcut() -> None:
    text = "def run():\n    from ...core import merge\n    from ...service.loop import service\n    from . import other\n"
    found = check_shortcuts.file_shortcuts(COMMAND.as_posix(), text, check_shortcuts.quality_profile.CLEAN)
    assert [(s.line, s.target) for s in found] == [(2, "dev_org.core")]


def test_a_test_file_or_a_core_file_is_no_interface_source() -> None:
    clean = check_shortcuts.quality_profile.CLEAN
    assert check_shortcuts.is_interface_source(COMMAND.as_posix(), clean)
    assert not check_shortcuts.is_interface_source("src/dev_org/entries/commands/test_ship.py", clean)
    assert not check_shortcuts.is_interface_source("src/dev_org/core/merge/steps/merge/step.py", clean)


def test_a_comparison_that_cannot_be_made_still_exits_zero(tmp_path: Path) -> None:
    assert check_shortcuts.main(["--base", "main", "--root", str(tmp_path)]) == 0


def test_the_pull_request_body_job_runs_the_warning_with_the_history_it_needs() -> None:
    workflow = (SCRIPT.parents[1] / ".github" / "workflows" / "checks.yml").read_text()
    match = re.search(r"^  pr-body:\n(.*?)(?=^  [a-z][a-z-]*:\n|\Z)", workflow, re.MULTILINE | re.DOTALL)
    assert match, "no pr-body job in checks.yml"
    job = match.group(1)
    assert 'python scripts/check_shortcuts.py --base "origin/$BASE_REF"' in job
    assert "fetch-depth: 0" in job
    # Output goes straight to the log: nothing swallows or redirects it.
    assert 'check_shortcuts.py --base "origin/$BASE_REF" >' not in job
