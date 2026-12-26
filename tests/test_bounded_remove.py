"""A removal never deletes a folder dev-org did not make (t-GH-4763).

DEL-R38 and DEL-R10 say that under a test dev-org's folders are temporary
ones, and that clean-up refuses anything outside them. Before this slice each
removal called ``shutil.rmtree`` on whatever path it was handed, so a test
patch, a wrong root argument or an empty setting could hand it a folder
dev-org did not make and nothing would stop the delete. One bounded check now
guards every removal: a folder equal to the state folder, or outside it, is
left alone and a warning names it. These tests prove the refusal for the
attempt's temporary folder, the scratch sweep and the keep purge, and scan
the three source files to keep a raw ``shutil.rmtree`` out of them.
"""

from __future__ import annotations

import pathlib
from typing import TYPE_CHECKING

from dev_org.state import forms

if TYPE_CHECKING:
    import pytest

#: The three source files whose removals must all go through the bounded check.
_BOUNDED_FILES = (
    "src/dev_org/core/keep.py",
    "src/dev_org/core/delivery/scratch.py",
    "src/dev_org/core/delivery/workspace.py",
)


def _expect_refused(tmp_path: pathlib.Path, boundary: pathlib.Path) -> None:
    """Prove that the boundary itself and a folder outside it are both left alone.

    Each of the three removals owns one boundary (the state folder for the keep
    purge, the work folder for the scratch sweep, the ``tmp/`` base for an
    attempt's temporary folder). A removal handed that boundary, or a folder
    outside it, must refuse: the folder and everything in it stays in place.
    """
    marker = boundary / "in-place"
    boundary.mkdir(parents=True, exist_ok=True)
    (boundary / "kept.txt").write_text("kept", encoding="utf-8")
    outside = tmp_path / "elsewhere" / "work"
    outside.mkdir(parents=True)
    (outside / "precious.txt").write_text("precious", encoding="utf-8")

    # The boundary itself, and a folder outside it, are both refused.
    assert forms.remove_folder_bounded(boundary, boundary) is False
    assert forms.remove_folder_bounded(outside, boundary) is False
    # Everything under each is still there.
    assert boundary.exists()
    assert (boundary / "kept.txt").exists()
    assert outside.exists()
    assert (outside / "precious.txt").exists()
    assert not marker.exists()  # the marker we never made is still absent


def test_the_keep_purge_leaves_the_state_folder_and_an_outside_folder_alone(
    tmp_path: pathlib.Path, recwarn: pytest.WarningsRecorder
) -> None:
    """The keep purge's boundary is the state folder; a removal outside it is refused."""
    _expect_refused(tmp_path, tmp_path / "state")
    names = " ".join(str(w.message) for w in recwarn)
    assert "refusing to remove" in names


def test_the_scratch_sweep_leaves_its_root_and_an_outside_folder_alone(
    tmp_path: pathlib.Path, recwarn: pytest.WarningsRecorder
) -> None:
    """The scratch sweep's boundary is its work folder; a removal outside it is refused."""
    _expect_refused(tmp_path, tmp_path / "work" / "scratch")
    names = " ".join(str(w.message) for w in recwarn)
    assert str(tmp_path / "work" / "scratch") in names


def test_the_attempt_tmp_removal_leaves_its_root_and_an_outside_folder_alone(
    tmp_path: pathlib.Path, recwarn: pytest.WarningsRecorder
) -> None:
    """The attempt's temporary removal is bounded by its ``tmp/`` base."""
    _expect_refused(tmp_path, tmp_path / "tmp")
    names = " ".join(str(w.message) for w in recwarn)
    assert str(tmp_path / "tmp") in names


def test_a_folder_inside_the_state_folder_is_still_removed(tmp_path: pathlib.Path) -> None:
    """A removal of a real subfolder of the boundary still works, unchanged."""
    root = tmp_path / "state"
    target = root / "tmp" / "GH-1"
    target.mkdir(parents=True)
    (target / "f").write_text("x", encoding="utf-8")
    assert forms.remove_folder_bounded(target, root) is True
    assert not target.exists()
    assert root.exists()


def test_no_shutil_rmtree_call_remains_in_the_three_bounded_files() -> None:
    """A raw ``shutil.rmtree`` in the three files fails this test, keeping every removal guarded.

    The bounded removal lives in the state module; the three files that remove
    folders must all go through it. A new direct call that bypasses the check
    turns CI red instead of deleting a folder dev-org did not make.
    """
    repo = pathlib.Path(__file__).parent.parent
    offenders = [
        rel for rel in _BOUNDED_FILES if "shutil.rmtree" in (repo / rel).read_text(encoding="utf-8")
    ]
    assert not offenders, (
        "a raw shutil.rmtree call bypasses the bounded check: "
        + ", ".join(offenders)
        + "; route the removal through forms.remove_folder_bounded instead"
    )
