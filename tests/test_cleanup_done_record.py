"""Each clean-up writes one ``cleanup.done``: what it removed, and what it left alone (issue #5853).

DEL-R36 lets the loop's start-up clean-up remove a working copy or a branch
only when the record of what dev-org created proves it its own, and asks for
one ``cleanup.done`` per clean-up naming both what went and what stayed.
These tests run the loop's real start-up step against a throwaway repository,
with only the pull request list and the process list stood in.
"""

from __future__ import annotations

import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_org import loop_events, workspace_wiring
from dev_org.core import workspace
from dev_org.core.log import schema
from dev_org.loop_wiring import merge_pass
from dev_org.state import forms
from dev_org.state.created_things import LOCAL_BRANCH, WORKING_COPY, CreatedThings

if TYPE_CHECKING:
    import pathlib

GIT = shutil.which("git") or "git"
check_field_type = vars(schema)["_check_field_type"]
BRANCH = "devorg/7-tidy"
#: What the start-up step is called with: repair the leftovers, or only list them.
REPAIR = False
DRY_RUN = True


def _git(cwd: pathlib.Path, *args: str) -> str:
    done = subprocess.run([GIT, *args], cwd=cwd, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise AssertionError(done.stderr.strip())
    return done.stdout


@pytest.fixture
def events(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, object]]]:
    """Point dev-org's state at the test, and catch every event the start-up step writes."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.delenv("DEVORG_WORKTREES_ROOT", raising=False)
    caught: list[tuple[str, dict[str, object]]] = []

    def sink(kind: str, payload: dict[str, object]) -> None:
        caught.append((kind, payload))

    monkeypatch.setattr(loop_events, "loop_event_sink", lambda: sink)
    monkeypatch.setattr(workspace_wiring, "branch_has_pr", lambda _branch: False)
    monkeypatch.setattr(workspace_wiring, "engine_processes", list)
    monkeypatch.setattr(workspace, "worktree_live", lambda _path: False)
    return caught


def _repo(tmp_path: pathlib.Path) -> pathlib.Path:
    repo = tmp_path / "workspace"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "user.email", "t@example.invalid")
    (repo / "README.md").write_text("hello\n")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-q", "-m", "init")
    return repo


def _delivery_copy(repo: pathlib.Path, *, recorded: bool) -> pathlib.Path:
    """A delivery's working copy on its own branch, recorded first when ``recorded``."""
    copy = forms.work_dir() / "devorg" / "7-tidy"
    copy.parent.mkdir(parents=True, exist_ok=True)
    if recorded:
        created = CreatedThings(forms.state_dir())
        created.record(WORKING_COPY, "7", str(copy))
        created.record(LOCAL_BRANCH, "7", BRANCH)
    _git(repo, "worktree", "add", "-q", "-b", BRANCH, str(copy), "main")
    return copy


def _cleanups(caught: list[tuple[str, dict[str, object]]]) -> list[dict[str, object]]:
    return [payload for kind, payload in caught if kind == "cleanup.done"]


def _checked(payload: dict[str, object]) -> dict[str, object]:
    """The payload, after the log's own check of both lists has passed."""
    for name in ("removed", "left_alone"):
        check_field_type("cleanup.done", name, payload[name])
    return payload


def test_a_recorded_copy_and_branch_are_removed_in_one_cleanup_done(
    tmp_path: pathlib.Path, events: list[tuple[str, dict[str, object]]]
) -> None:
    """A copy and branch the record proves dev-org's are removed, and one record names them."""
    repo = _repo(tmp_path)
    copy = _delivery_copy(repo, recorded=True)
    hook = merge_pass.reconcile_hook(str(repo), None)
    hook(REPAIR)  # a branch still checked out in the copy is not listed yet
    hook(REPAIR)  # the copy is gone now, so the branch goes too
    first, second = (_checked(p) for p in _cleanups(events))
    assert first["removed"] == [{"kind": "worktree", "name": str(copy)}]
    assert first["left_alone"] == []
    assert second["removed"] == [{"kind": "local_branch", "name": BRANCH}]
    assert second["left_alone"] == []
    assert not copy.exists()


def test_a_copy_without_a_record_is_left_alone_as_no_record(
    tmp_path: pathlib.Path, events: list[tuple[str, dict[str, object]]]
) -> None:
    """A working copy dev-org has no record of making stays where it is, named with ``no_record``."""
    repo = _repo(tmp_path)
    copy = _delivery_copy(repo, recorded=False)
    merge_pass.reconcile_hook(str(repo), None)(REPAIR)
    (cleanup,) = _cleanups(events)
    assert _checked(cleanup)["removed"] == []
    assert cleanup["left_alone"] == [{"kind": "worktree", "name": str(copy), "reason": "no_record"}]
    assert copy.is_dir()


def test_a_branch_without_a_record_is_left_alone_as_no_record(
    tmp_path: pathlib.Path, events: list[tuple[str, dict[str, object]]]
) -> None:
    """A delivery branch dev-org has no record of making is kept, and named with ``no_record``."""
    repo = _repo(tmp_path)
    _git(repo, "branch", BRANCH)
    merge_pass.reconcile_hook(str(repo), None)(REPAIR)
    (cleanup,) = _cleanups(events)
    kept = {"kind": "local_branch", "name": BRANCH, "reason": "no_record"}
    assert _checked(cleanup)["left_alone"] == [kept]
    assert _git(repo, "branch", "--list", BRANCH).strip()


def test_a_cleanup_that_removes_nothing_still_writes_one_record(
    tmp_path: pathlib.Path, events: list[tuple[str, dict[str, object]]]
) -> None:
    """With nothing left over, the clean-up still writes one ``cleanup.done`` with empty lists."""
    repo = _repo(tmp_path)
    merge_pass.reconcile_hook(str(repo), None)(REPAIR)
    assert _cleanups(events) == [{"removed": [], "left_alone": [], "created_by": "@devorg"}]


def test_a_dry_run_writes_no_cleanup_done(
    tmp_path: pathlib.Path, events: list[tuple[str, dict[str, object]]]
) -> None:
    """A dry run only lists leftovers, so it claims no clean-up."""
    merge_pass.reconcile_hook(str(_repo(tmp_path)), None)(DRY_RUN)
    assert _cleanups(events) == []


def test_the_log_refuses_a_reason_on_a_removed_entry() -> None:
    """Only a kept thing carries a reason; a removed one names its kind and name alone."""
    check_field_type("cleanup.done", "left_alone", [{"kind": "worktree", "name": "w", "reason": "no_record"}])
    with pytest.raises(schema.InvalidRecordError, match="entries must name a kind and a name"):
        check_field_type("cleanup.done", "removed", [{"kind": "worktree", "name": "w", "reason": "x"}])
