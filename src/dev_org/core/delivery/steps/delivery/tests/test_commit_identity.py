"""Every commit a delivery makes carries dev-org's identity (GIT-R9, issue #6276).

A commit made under the operator's git settings would say the operator wrote
work they never saw, and GIT-R10 reads who made a change from exactly that.
These tests run the runner's own ``deliver`` with the scripted engine in a
throwaway repository, under a throwaway home folder whose global git settings
name another person, and read the author and committer of every commit the
pushed branch adds over main. Only the board is a stand-in.
"""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING, Any, cast

import pytest
from tests.test_scenario_uncommitted import ISSUE, LEFTOVER, _case, _hold_solution

from dev_org.adapters.agents.scripted_engine import ScriptedEngine
from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_draft_closes_after_three import _Gateway
from dev_org.model.results.delivery_identity import delivery_identity

if TYPE_CHECKING:
    import pathlib

#: The person the throwaway global git settings name; no delivery commit may carry it.
OTHER = ("Someone Else", "someone.else@example.invalid")

#: The identity variables a caller's shell could set, which would bypass every config file.
_IDENTITY_VARIABLES = ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL")

#: The title the engine's own commit takes, so it passes the message table (GIT-R3).
_TITLE = "feat: Tell whether a number is even, which nothing could tell before"


class _Board(_Gateway):
    """The gateway double, reading the practice issue with the body a test chooses."""

    def __init__(self, *, engine_commits: bool) -> None:
        """Serve the practice issue, without its ``Scripted:`` line when the engine commits."""
        super().__init__()
        body = _case().body
        self.body = body.replace("Scripted: uncommitted\n", "") if engine_commits else body

    def read_issue(self, external_id: str) -> dict[str, object]:
        """The practice issue's title and chosen body."""
        return super().read_issue(external_id) | {"title": _TITLE, "body": self.body}


@pytest.fixture
def other_home(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    """A throwaway home folder whose global git settings name another person (AC3)."""
    home = tmp_path / "home"
    home.mkdir()
    config = home / ".gitconfig"
    config.write_text(f"[user]\n\tname = {OTHER[0]}\n\temail = {OTHER[1]}\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in _IDENTITY_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    return home


def _git(where: pathlib.Path, *args: str) -> str:
    """Run git in ``where`` under the test's environment; its output, or a failed test."""
    done = subprocess.run(
        ["git", *args], cwd=where, env=dict(os.environ), capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def _project(tmp_path: pathlib.Path) -> pathlib.Path:
    """A copy with one commit on main, a bare origin, the stored change, and no identity of its own."""
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "--quiet", "--bare", "-b", "main", str(origin))
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "--quiet", "-b", "main")
    (work / "README.md").write_text("Start.\n")
    _git(work, "add", "README.md")
    _git(work, "commit", "--quiet", "-m", "init")
    _git(work, "remote", "add", "origin", str(origin))
    _git(work, "push", "--quiet", "-u", "origin", "main")
    _hold_solution(work)
    return work


def _deliver(tmp_path: pathlib.Path, *, engine_commits: bool) -> str:
    """Run one scripted delivery of the practice issue; the pushed branch's name."""
    runner = DeliveryRunner(
        workspace=_project(tmp_path),
        gateway=cast("Any", _Board(engine_commits=engine_commits)),
        engine=cast("Any", ScriptedEngine()),
        engine_budget_s=60,
        verify_commands=("true",),
        worktrees_root=tmp_path / "trees",
        scratch_root=tmp_path / "scratch",
    )
    runner.claims_root = tmp_path / "claims"
    return str(runner.deliver(external_id=ISSUE)["branch"])


def _branch_commits(tmp_path: pathlib.Path, branch: str) -> list[tuple[str, ...]]:
    """Subject, author and committer of each commit the pushed branch adds over main."""
    out = _git(tmp_path / "origin.git", "log", "--format=%s%x09%an%x09%ae%x09%cn%x09%ce", f"main..{branch}")
    return [tuple(line.split("\t")) for line in out.splitlines()]


def _strangers(commits: list[tuple[str, ...]]) -> list[tuple[str, ...]]:
    """The commits whose author or committer is not dev-org's identity."""
    ours = delivery_identity()
    return [commit for commit in commits if (commit[1], commit[2]) != ours or (commit[3], commit[4]) != ours]


def test_a_scripted_delivery_commits_as_dev_org_not_the_global_user(
    tmp_path: pathlib.Path, other_home: pathlib.Path
) -> None:
    """AC1: the engine's commit and every later one carry dev-org as author and committer."""
    del other_home
    commits = _branch_commits(tmp_path, _deliver(tmp_path, engine_commits=True))

    assert commits, "the delivery pushed no commit of its own"
    assert _strangers(commits) == [], f"GIT-R9: commits not made as dev-org: {commits}"


def test_the_leftover_commit_for_the_engine_carries_dev_org(
    tmp_path: pathlib.Path, other_home: pathlib.Path
) -> None:
    """AC2: the commit dev-org makes of the engine's leftover work (GIT-R8) carries the same identity."""
    del other_home
    commits = _branch_commits(tmp_path, _deliver(tmp_path, engine_commits=False))

    assert any(commit[0].startswith(LEFTOVER) for commit in commits), commits
    assert _strangers(commits) == [], f"GIT-R9: commits not made as dev-org: {commits}"


def test_the_test_never_reads_the_operators_git_settings(
    tmp_path: pathlib.Path, other_home: pathlib.Path
) -> None:
    """AC3: git reads its global settings from the throwaway home, and the system file not at all."""
    origin = _git(tmp_path, "config", "--global", "--show-origin", "user.name")

    assert origin == f"file:{other_home / '.gitconfig'}\t{OTHER[0]}"
    assert os.environ["HOME"] == str(other_home)
    assert os.environ["GIT_CONFIG_NOSYSTEM"] == "1"
