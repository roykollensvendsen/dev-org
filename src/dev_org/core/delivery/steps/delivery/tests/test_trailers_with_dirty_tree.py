"""The delivery trailers are written even when the work tree is dirty (issue #1680).

``git filter-branch`` refuses to rewrite while tracked files hold changes
nobody committed. The delivery sets those changes aside, writes the trailers,
puts the changes back exactly as they were, and names the files in the trace.
"""

from __future__ import annotations

import subprocess
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

from dev_org.core.delivery.steps.delivery import VERIFY_BUDGET_S, DeliveryRunner
from dev_org.core.delivery.steps.delivery.dirty_rewrite import KEPT_REF_PREFIX
from dev_org.core.delivery.steps.delivery.tests.test_delivery import (
    FakeBoard,
    FakeEngine,
    FakeGateway,
    FakeGit,
)

if TYPE_CHECKING:
    import pathlib

    from dev_org.foundation.state.models import Attempt

BRANCH = "devorg/77-dirty-tree"


def _git(where: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


class _TrailerRunner(DeliveryRunner):
    """A runner that writes the trailers for issue #77 outside a whole delivery."""

    def write_trailers(self, branch: str, events: list[dict[str, object]]) -> None:
        self.event_sink = events.append
        self._attempt = cast("Attempt", SimpleNamespace(id="att-1", task_id="t-GH-77"))
        self._issue_number = "77"
        self._retrail(branch)


def _runner(where: pathlib.Path) -> _TrailerRunner:
    gateway = FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit())
    return _TrailerRunner(
        workspace=where,
        gateway=gateway,
        engine=FakeEngine(commit=True),
        engine_budget_s=30,
        verify_commands=(),
        verify_budget_s=VERIFY_BUDGET_S,
    )


@pytest.fixture
def workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    """A git working copy with one commit on main."""
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@dev-org.local")
    _git(tmp_path, "config", "user.name", "dev-org test")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "README.md").write_text("Docs root.\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "init")
    return tmp_path


def _branch_with_two_commits_and_dirt(where: pathlib.Path) -> None:
    _git(where, "checkout", "-b", BRANCH)
    for name in ("one.md", "two.md"):
        (where / "docs" / name).write_text(f"{name}\n")
        _git(where, "add", f"docs/{name}")
        _git(where, "commit", "-m", f"docs: add {name}")
    # Uncommitted work an engine left behind: one unstaged, one staged, one untracked.
    (where / "docs" / "README.md").write_text("Docs root, edited but not committed.\n")
    (where / "docs" / "one.md").write_text("one.md, staged but not committed.\n")
    _git(where, "add", "docs/one.md")
    (where / "notes.txt").write_text("untracked\n")


def test_trailers_are_written_and_uncommitted_work_is_kept(workspace: pathlib.Path) -> None:
    runner = _runner(workspace)
    events: list[dict[str, object]] = []
    _branch_with_two_commits_and_dirt(workspace)

    runner.write_trailers(BRANCH, events)

    for sha in _git(workspace, "log", "--format=%H", f"main..{BRANCH}").split():
        message = _git(workspace, "log", "-1", "--format=%B", sha)
        assert "Issue: #77" in message
        assert "Attempt: att-1" in message
        assert f"Session: {runner.session_id}" in message
    assert len(_git(workspace, "log", "--format=%H", f"main..{BRANCH}").split()) == 2
    # The uncommitted changes are back as they were: unstaged, staged, untracked.
    assert (workspace / "docs" / "README.md").read_text() == "Docs root, edited but not committed.\n"
    assert (workspace / "docs" / "one.md").read_text() == "one.md, staged but not committed.\n"
    assert (workspace / "notes.txt").read_text() == "untracked\n"
    status = _git(workspace, "status", "--porcelain").splitlines()
    assert " M docs/README.md" in status
    assert "M  docs/one.md" in status
    assert "?? notes.txt" in status
    # Nothing is left behind under the safety ref once the work is back.
    assert not _git(workspace, "for-each-ref", KEPT_REF_PREFIX).strip()

    kept = [event for event in events if event["event_type"] == "delivery.uncommitted_kept"]
    assert len(kept) == 1
    payload = kept[0]["payload"]
    assert isinstance(payload, dict)
    assert payload["files"] == ["docs/README.md", "docs/one.md"]
    assert payload["restored"] is True
    assert payload["branch"] == BRANCH


def test_a_clean_tree_writes_no_kept_event(workspace: pathlib.Path) -> None:
    runner = _runner(workspace)
    events: list[dict[str, object]] = []
    _git(workspace, "checkout", "-b", BRANCH)
    (workspace / "docs" / "one.md").write_text("one\n")
    _git(workspace, "add", "docs/one.md")
    _git(workspace, "commit", "-m", "docs: add one")

    runner.write_trailers(BRANCH, events)

    assert "Issue: #77" in _git(workspace, "log", "-1", "--format=%B")
    assert not [event for event in events if event["event_type"] == "delivery.uncommitted_kept"]


def test_a_commit_with_only_some_trailers_gets_all_five_once(workspace: pathlib.Path) -> None:
    """An engine that cannot know its attempt or session leaves those out; dev-org adds them."""
    runner = _runner(workspace)
    _git(workspace, "checkout", "-b", BRANCH)
    written = "docs: Add one\n\nThe reason.\n\nIssue: #77\nEngine: claude-code\nModel: some-model\n"
    (workspace / "docs" / "one.md").write_text("one\n")
    _git(workspace, "add", "docs/one.md")
    _git(workspace, "commit", "-m", written)

    runner.write_trailers(BRANCH, [])

    text, _, trailers = _git(workspace, "log", "-1", "--format=%B").strip().rpartition("\n\n")
    assert text == "docs: Add one\n\nThe reason."
    lines = trailers.splitlines()
    assert [line.partition(":")[0] for line in lines] == ["Issue", "Attempt", "Engine", "Model", "Session"]
    assert lines[1] == "Attempt: att-1"
    assert lines[4] == f"Session: {runner.session_id}"
