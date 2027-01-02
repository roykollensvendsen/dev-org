"""The record of what dev-org created, written by every delivery path (issue #5813, DEL-R36)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_delivery import (
    FakeBoard,
    FakeEngine,
    FakeGateway,
    FakeGit,
    _git,
    _worktree_repo,
)
from dev_org.foundation.state import forms
from dev_org.foundation.state.created_things import LOCAL_BRANCH, REMOTE_BRANCH, WORKING_COPY, CreatedThings
from dev_org.service.delivery.attempts.steps import _prepare_branch

if TYPE_CHECKING:
    import pathlib

    from dev_org.service.delivery.attempts.steps import SeamedLook


def _rows(state_dir: pathlib.Path) -> list[dict[str, str]]:
    """Every line of the record, oldest first; none when there is no record."""
    path = state_dir / "created.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class _WatchedRunner(DeliveryRunner):
    """A real delivery runner that notes the record as it stood when git made each thing."""

    seen: list[tuple[tuple[str, ...], list[dict[str, str]]]]

    def _git_at(self, cwd: pathlib.Path, *args: str) -> str:
        if args[:2] in (("worktree", "add"), ("checkout", "-b")):
            self.seen.append((args, _rows(forms.state_dir())))
        return super()._git_at(cwd, *args)


def _runner(workspace: pathlib.Path, root: pathlib.Path | None) -> _WatchedRunner:
    """A runner with a scripted engine; without a ``root`` it works in the shared checkout."""
    runner = _WatchedRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit()),
        engine=FakeEngine(),
        engine_budget_s=30,
        worktrees_root=root,
    )
    runner.seen = []
    return runner


def _row(kind: str, identifier: str) -> dict[str, str]:
    """One line of the record for the issue these tests deliver."""
    return {"kind": kind, "issue": "77", "identifier": identifier}


def test_a_record_from_before_the_move_is_still_read() -> None:
    """The file's name, place and line form are unchanged, so old proof still counts."""
    state_dir = forms.state_dir()
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "created.jsonl").write_text(
        '{"identifier": "devorg/11-cart", "issue": "11", "kind": "local-branch"}\n'
        "a line cut short\n"
        '{"identifier": "devorg/11-cart", "issue": "11", "kind": "remote-branch"}\n',
        encoding="utf-8",
    )
    created = CreatedThings(state_dir)

    assert created.owns(LOCAL_BRANCH, "11", "devorg/11-cart")
    assert created.owns(REMOTE_BRANCH, "11", "devorg/11-cart")
    assert not created.owns(LOCAL_BRANCH, "12", "devorg/11-cart")
    assert not created.owns(WORKING_COPY, "11", "devorg/11-cart")

    created.record(WORKING_COPY, "11", "/work/devorg/11-cart")
    assert created.owns(WORKING_COPY, "11", "/work/devorg/11-cart")
    assert created.owns(LOCAL_BRANCH, "11", "devorg/11-cart")


def test_the_record_is_written_before_git_makes_the_working_copy(tmp_path: pathlib.Path) -> None:
    """A whole delivery records its folder and its branch, with their issue, before git runs."""
    workspace, root = _worktree_repo(tmp_path)
    runner = _runner(workspace, root)

    branch = str(runner.deliver(external_id="GH-77")["branch"])

    expected = [_row(WORKING_COPY, str(root / branch)), _row(LOCAL_BRANCH, branch)]
    assert [(args[:2], rows) for args, rows in runner.seen] == [(("worktree", "add"), expected)]
    # The first push adds the remote branch to the record (GIT-R2, DEL-R36).
    assert _rows(forms.state_dir()) == [*expected, _row(REMOTE_BRANCH, branch)]


def test_a_reused_working_copy_is_not_recorded_again(tmp_path: pathlib.Path) -> None:
    """A later attempt that finds its working copy made creates nothing, so it records nothing."""
    workspace, root = _worktree_repo(tmp_path)
    _runner(workspace, root).deliver(external_id="GH-77")
    before = _rows(forms.state_dir())

    again = _runner(workspace, root)
    again.deliver(external_id="GH-77")

    assert again.seen == []
    assert _rows(forms.state_dir()) == before


def test_a_branch_that_was_there_before_is_not_claimed(tmp_path: pathlib.Path) -> None:
    """Only the working copy, and the remote branch it pushes first, are dev-org's own."""
    workspace, root = _worktree_repo(tmp_path)
    branch = "devorg/77-improve-the-docs"
    _git(workspace, "branch", branch)

    assert _runner(workspace, root).deliver(external_id="GH-77")["branch"] == branch

    assert _rows(forms.state_dir()) == [_row(WORKING_COPY, str(root / branch)), _row(REMOTE_BRANCH, branch)]


def test_a_delivery_in_the_shared_checkout_records_its_new_branch(tmp_path: pathlib.Path) -> None:
    """Without a working copy of its own, a delivery still records the branch it makes."""
    workspace, _ = _worktree_repo(tmp_path)
    runner = _runner(workspace, None)

    branch = str(runner.deliver(external_id="GH-77")["branch"])

    assert [rows for _, rows in runner.seen] == [[_row(LOCAL_BRANCH, branch)]]


def test_the_stand_in_path_claims_only_a_branch_it_makes(tmp_path: pathlib.Path) -> None:
    """A delivery played with stand-ins follows the same rule as a real one."""
    workspace, _ = _worktree_repo(tmp_path)
    created = CreatedThings(forms.state_dir())
    look = cast("SeamedLook", SimpleNamespace(created=created, seams=SimpleNamespace(identity=("d", "d@x"))))
    _git(workspace, "branch", "devorg/12-there-before")

    _prepare_branch("12", "devorg/12-there-before", workspace, look)
    assert _rows(forms.state_dir()) == []

    _prepare_branch("77", "devorg/77-new", workspace, look)
    assert _rows(forms.state_dir()) == [_row(LOCAL_BRANCH, "devorg/77-new")]
