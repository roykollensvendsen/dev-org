"""Tests for scripts/carry_across_move.py: an old branch comes across the folder move (issue #6679)."""

from __future__ import annotations

import importlib
import pathlib
import subprocess
import sys

from dev_org.core.generation.build.runner import ProgramRun
from dev_org.service.loop.loop_wiring import folder_carry

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))
carry_module = importlib.import_module("carry_across_move")

TABLE = '[renames]\n"__init__" = "__init__"\ntrace = "foundation.state.trace"\nuser = "core.user"\n'
OLD_IMPORT = "from dev_org.trace import read_trace\n"
BRANCH_IMPORT = "from dev_org.trace import iter_trace, read_trace\n"
NEW_IMPORT = "from dev_org.foundation.state.trace import read_trace\n"
CARRIED_IMPORT = "from dev_org.foundation.state.trace import iter_trace, read_trace\n"
TRACE = "def read_trace():\n    return []\n\n\ndef iter_trace():\n    return iter([])\n"


def git(repo: pathlib.Path, *args: str) -> str:
    """Run git in ``repo`` and return its trimmed output."""
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()


def write(repo: pathlib.Path, files: dict[str, str]) -> None:
    """Write each file below ``repo``."""
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text)


def commit(repo: pathlib.Path, message: str) -> str:
    """Commit everything in ``repo``; the new commit."""
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--no-verify", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def old_layout(repo: pathlib.Path) -> str:
    """A repository with two modules in the old layout and the move's rename table; its commit."""
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "test@example.com")
    git(repo, "config", "user.name", "test")
    write(
        repo,
        {
            "pyproject.toml": "[project]\nname = 'dev-org'\n",
            "src/dev_org/__init__.py": "",
            "src/dev_org/core/__init__.py": "",
            "src/dev_org/core/quality/renames.toml": TABLE,
            "src/dev_org/trace.py": TRACE,
            "src/dev_org/user.py": OLD_IMPORT + "\n\ndef use():\n    return read_trace()\n",
        },
    )
    return commit(repo, "the old layout")


def the_move(repo: pathlib.Path) -> str:
    """Move both modules into layer folders and rewrite the import, as the scripted move did."""
    src = repo / "src" / "dev_org"
    (src / "foundation" / "state").mkdir(parents=True)
    git(repo, "mv", "src/dev_org/trace.py", "src/dev_org/foundation/state/trace.py")
    git(repo, "mv", "src/dev_org/user.py", "src/dev_org/core/user.py")
    write(repo, {"src/dev_org/foundation/__init__.py": "", "src/dev_org/foundation/state/__init__.py": ""})
    user = src / "core" / "user.py"
    user.write_text(user.read_text().replace(OLD_IMPORT, NEW_IMPORT))
    return commit(repo, "the move")


def scene(repo: pathlib.Path) -> tuple[str, object]:
    """An old branch that edits the moved import line, and main moved on past the move."""
    before = old_layout(repo)
    git(repo, "checkout", "-q", "-b", "old-branch")
    user = repo / "src" / "dev_org" / "user.py"
    user.write_text(user.read_text().replace(OLD_IMPORT, BRANCH_IMPORT))
    commit(repo, "use iter_trace too")
    git(repo, "checkout", "-q", "main")
    after = the_move(repo)
    write(repo, {"README.md": "main moved on\n"})
    commit(repo, "main moved on")
    return before, carry_module.Move(before=before, after=after)


def merges_cleanly(repo: pathlib.Path, theirs: str) -> bool:
    """Whether ``theirs`` merges into main with no conflict."""
    done = subprocess.run(
        ["git", "merge-tree", "--write-tree", "main", theirs], cwd=repo, capture_output=True, check=False
    )
    return done.returncode == 0


def test_a_carried_branch_merges_with_its_import_under_the_new_name(tmp_path: pathlib.Path) -> None:
    _before, move = scene(tmp_path)
    assert not merges_cleanly(tmp_path, "old-branch")
    result = carry_module.carry(tmp_path, "old-branch", "main", move)
    assert result.clean, result.conflicts
    assert merges_cleanly(tmp_path, result.head)
    assert CARRIED_IMPORT in git(tmp_path, "show", f"{result.head}:src/dev_org/core/user.py")
    assert git(tmp_path, "show", f"{result.head}:README.md") == "main moved on"


def test_a_branch_that_holds_the_move_needs_no_carry(tmp_path: pathlib.Path) -> None:
    _before, move = scene(tmp_path)
    assert carry_module.needs_carry(tmp_path, "old-branch", move)
    assert not carry_module.needs_carry(tmp_path, "main", move)


def test_a_real_conflict_is_named(tmp_path: pathlib.Path) -> None:
    _before, move = scene(tmp_path)
    user = tmp_path / "src" / "dev_org" / "core" / "user.py"
    user.write_text(
        user.read_text().replace(NEW_IMPORT, "from dev_org.foundation.state.trace import TRACE\n")
    )
    commit(tmp_path, "a rival edit of the same line")
    result = carry_module.carry(tmp_path, "old-branch", "main", move)
    assert not result.clean
    assert result.conflicts == ["src/dev_org/core/user.py"]


def test_the_conflict_step_carries_first_and_records_its_own_event(
    tmp_path: pathlib.Path, monkeypatch: object
) -> None:
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "carry_across_move.py").write_text("")
    answers = {"git": "", sys.executable: "carried cleanly: abc123\n"}
    monkeypatch.setattr(  # type: ignore[attr-defined]
        folder_carry, "run_program", lambda args, **_: ProgramRun(0, answers[args[0]], "", {}, [])
    )
    events: list[tuple[str, dict[str, object]]] = []
    handed: list[str] = []
    step = folder_carry.carrying_first(
        lambda pr: handed.append(pr) or "its engine", _Branches, tmp_path, lambda *e: events.append(e)
    )
    assert step("6673") == "the folder move carry"
    assert handed == []
    assert events == [("merge.folder_move_carried", {"pr": "6673", "branch": "old-branch", "head": "abc123"})]


def test_a_pr_whose_branch_github_does_not_name_goes_straight_on(tmp_path: pathlib.Path) -> None:
    handed: list[str] = []
    step = folder_carry.carrying_first(lambda pr: handed.append(pr) or "its engine", object, tmp_path, print)
    assert step("6673") == "its engine"
    assert handed == ["6673"]


class _Branches:
    """GitHub that names the head branch of each pull request."""

    @staticmethod
    def pr_head(*, pr: str) -> dict[str, object]:
        return {"head": "abc", "branch": "old-branch", "body": pr}
