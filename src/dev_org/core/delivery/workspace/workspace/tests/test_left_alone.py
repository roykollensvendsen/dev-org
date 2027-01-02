"""The start-up clean-up names each thing it left alone once, with its reason (issue #6874, BOX-R1, DEL-R36).

The sweep runs on made-up git helpers in a temporary state folder: a working
copy the record names is removed, one it does not name is kept as
``no record``. The memory of what was told decides what the next look names.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.delivery.workspace.workspace.housekeeping import OwnedSweep
from dev_org.core.delivery.workspace.workspace.left_alone import LeftAloneMemory
from dev_org.foundation.state.created_things import LOCAL_BRANCH, WORKING_COPY, CreatedThings

if TYPE_CHECKING:
    import pathlib

OURS = "/w/devorg/1-ours"
THEIRS = "/w/devorg/2-theirs"


def _sweep(state: pathlib.Path, moved: list[str]) -> OwnedSweep:
    """A sweep over one recorded and one unrecorded working copy, nothing live."""
    return OwnedSweep(
        list_worktrees=lambda: [(OURS, "devorg/1-ours"), (THEIRS, "devorg/2-theirs")],
        live=lambda _path: False,
        move_aside=moved.append,
        open_pr=lambda _branch: False,
        delete_branch=lambda _branch: True,
        created=CreatedThings(state),
        memory=LeftAloneMemory(state),
    )


def _look(state: pathlib.Path, moved: list[str]) -> OwnedSweep:
    """One start-up look: every worktree, then every branch, as the loop runs them."""
    sweep = _sweep(state, moved)
    for path, _branch in sweep.worktrees():
        sweep.remove(path)
    for branch in ("devorg/1-ours", "devorg/2-theirs"):
        sweep.discard(branch)
    return sweep


def test_an_unrecorded_copy_is_kept_and_named_with_no_record(tmp_path: pathlib.Path) -> None:
    """The copy without a record stays, and the account names its path and ``no record``."""
    moved: list[str] = []
    told = _look(tmp_path, moved).news()
    assert THEIRS not in moved
    assert {"kind": "worktree", "name": THEIRS, "reason": "no record"} in told.left_alone


def test_a_recorded_copy_is_removed_and_not_named_left_alone(tmp_path: pathlib.Path) -> None:
    """A copy whose record proves it dev-org's is moved aside, and no left-alone entry names it."""
    CreatedThings(tmp_path).record(WORKING_COPY, "1", OURS)
    CreatedThings(tmp_path).record(LOCAL_BRANCH, "1", "devorg/1-ours")
    moved: list[str] = []
    told = _look(tmp_path, moved).news()
    assert moved == [OURS]
    assert {"kind": "local_branch", "name": "devorg/1-ours"} in told.removed
    assert all(entry["name"] not in {OURS, "devorg/1-ours"} for entry in told.left_alone)


def test_the_next_look_names_the_same_thing_no_second_time(tmp_path: pathlib.Path) -> None:
    """A second look that keeps the same copy for the same reason names nothing new."""
    _look(tmp_path, []).news()
    assert _look(tmp_path, []).news().left_alone == []


def test_a_changed_reason_is_named_again(tmp_path: pathlib.Path) -> None:
    """The memory tells a thing again once its reason is not the one told last."""
    memory = LeftAloneMemory(tmp_path)
    kept = {"kind": "worktree", "name": THEIRS, "reason": "no record"}
    assert memory.news([kept]) == [kept]
    changed = {**kept, "reason": "in use"}
    assert memory.news([changed]) == [changed]


def test_a_thing_that_went_and_came_back_is_named_again(tmp_path: pathlib.Path) -> None:
    """A thing missing at one look is news again when a later look finds it."""
    memory = LeftAloneMemory(tmp_path)
    kept = {"kind": "worktree", "name": THEIRS, "reason": "no record"}
    memory.news([kept])
    memory.news([])
    assert memory.news([kept]) == [kept]


def test_an_unreadable_memory_tells_everything(tmp_path: pathlib.Path) -> None:
    """A memory file that is not JSON is treated as empty, so nothing goes unsaid."""
    memory = LeftAloneMemory(tmp_path)
    memory.path.write_text("not json", encoding="utf-8")
    kept = {"kind": "worktree", "name": THEIRS, "reason": "no record"}
    assert memory.news([kept]) == [kept]
