"""Each clean-up records what it removed and what it left alone (issue #5832, DEL-R36).

The loop's start-up clean-up runs against a throwaway git repository with no
remote, in a temporary state folder. One working copy is made the way a
delivery makes it, which records it first (issue #5813); the other is made by
hand and has no record, so the clean-up must keep it.
"""

from __future__ import annotations

import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_org.core.delivery.workspace import workspace
from dev_org.core.delivery.workspace.workspace import housekeeping, worktrees
from dev_org.foundation.state import forms
from dev_org.service.hosts import workspace_wiring
from dev_org.service.journal.sinks import records
from dev_org.service.loop import loop_control
from dev_org.service.loop.loop_wiring import merge_pass

if TYPE_CHECKING:
    import pathlib

GIT = shutil.which("git") or "git"


def _git(cwd: pathlib.Path, *args: str) -> str:
    done = subprocess.run([GIT, *args], cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout


@pytest.fixture
def repo(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    shared = tmp_path / "shared"
    shared.mkdir()
    _git(shared, "init", "-q", "-b", "main")
    _git(shared, "config", "user.name", "t")
    _git(shared, "config", "user.email", "t@example.invalid")
    (shared / "README.md").write_text("hello\n")
    _git(shared, "add", "README.md")
    _git(shared, "commit", "-q", "-m", "init")
    return shared


def _make_ours(shared: pathlib.Path) -> pathlib.Path:
    """A working copy made the way a delivery makes one, which records it first."""
    checkout = worktrees.Checkout(shared, _git, lambda _event: None)
    root = forms.work_dir()
    setup = worktrees.WorktreeSetup(
        root, lambda _branch: None, lambda _tree: None, lambda: root.parent / "claims"
    )
    worktrees.ensure_worktree(checkout, setup, "devorg/1-ours")
    return root / "devorg/1-ours"


def _run_cleanup(shared: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict]]:
    """Run the loop's real start-up clean-up on the throwaway clone; return what it wrote."""
    written: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        merge_pass.loop_events, "loop_event_sink", lambda: lambda kind, body: written.append((kind, body))
    )
    monkeypatch.setattr(loop_control, "STOP_MARKER", shared.parent / "no-stop-marker")
    monkeypatch.setattr(workspace_wiring, "branch_has_pr", lambda _branch: False)  # no remote to ask
    monkeypatch.setattr(workspace_wiring, "engine_processes", list)
    # The clean-up acts on the throwaway clone inside the test's own state folder.
    monkeypatch.setattr(workspace, "remove_worktree", housekeeping.remove_worktree)
    monkeypatch.setattr(workspace, "discard_branch", housekeeping.discard_branch)
    merge_pass.reconcile_hook(str(shared), None)(dry_run=False)
    return written


def test_a_cleanup_names_what_it_removed_and_what_it_left_alone(repo, monkeypatch):
    """One cleanup.done names the removed working copy and branch, and keeps the unrecorded copy."""
    ours = _make_ours(repo)
    theirs = forms.work_dir() / "devorg/2-theirs"
    _git(repo, "worktree", "add", "-q", "-b", "devorg/2-theirs", str(theirs))

    written = _run_cleanup(repo, monkeypatch)

    done = [body for kind, body in written if kind == "cleanup.done"]
    assert len(done) == 1
    assert {"kind": "worktree", "name": str(ours)} in done[0]["removed"]
    assert {"kind": "local_branch", "name": "devorg/1-ours"} in done[0]["removed"]
    assert {"kind": "worktree", "name": str(theirs), "reason": "no record"} in done[0]["left_alone"]
    assert {
        "kind": "local_branch",
        "name": "devorg/2-theirs",
        "reason": "its working copy was kept",
    } in done[0]["left_alone"]
    assert not ours.exists()
    assert theirs.is_dir()
    assert "devorg/2-theirs" in _git(repo, "branch", "--list")
    logged = records.log_record_for({"event_type": "cleanup.done", "payload": done[0]})
    assert logged is not None
    lines = logged.details
    assert lines[1].startswith("left alone: ")
    assert f"left alone: {theirs} (no record)" in lines


def _left_alone_lines(written: list[tuple[str, dict]]) -> list[str]:
    """The ``left alone:`` lines of the one ``cleanup.done`` a start-up wrote."""
    done = [body for kind, body in written if kind == "cleanup.done"]
    assert len(done) == 1
    logged = records.log_record_for({"event_type": "cleanup.done", "payload": done[0]})
    assert logged is not None
    return [line for line in logged.details if line.startswith("left alone: ")]


def test_an_unrecorded_copy_gets_one_line_of_its_own(repo, monkeypatch):
    """The copy without a record stays, and one line names its path and ``no record`` (issue #6874)."""
    ours = _make_ours(repo)
    theirs = forms.work_dir() / "devorg/2-theirs"
    _git(repo, "worktree", "add", "-q", "-b", "devorg/2-theirs", str(theirs))

    lines = _left_alone_lines(_run_cleanup(repo, monkeypatch))

    assert theirs.is_dir()
    assert [line for line in lines if str(theirs) in line] == [f"left alone: {theirs} (no record)"]
    assert all(str(ours) not in line for line in lines)


def test_the_next_start_names_a_kept_copy_no_second_time(repo, monkeypatch):
    """A second start-up keeping the same copy for the same reason writes no line for it (issue #6874)."""
    theirs = forms.work_dir() / "devorg/2-theirs"
    _git(repo, "worktree", "add", "-q", "-b", "devorg/2-theirs", str(theirs))

    first = _left_alone_lines(_run_cleanup(repo, monkeypatch))
    second = _left_alone_lines(_run_cleanup(repo, monkeypatch))

    assert any(str(theirs) in line for line in first)
    assert second == ["left alone: nothing"]
    assert theirs.is_dir()
