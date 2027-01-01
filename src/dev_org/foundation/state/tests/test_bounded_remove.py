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

import pytest

from dev_org.foundation.state import forms

#: The three source files whose removals must all go through the bounded check.
_BOUNDED_FILES = (
    "src/dev_org/core/board/loop/keep.py",
    "src/dev_org/core/delivery/attempts/delivery_upkeep/scratch.py",
    "src/dev_org/core/delivery/attempts/delivery_upkeep/sweep.py",
)


@pytest.mark.parametrize(
    ("name", "boundary"),
    [
        # the keep purge's boundary is the state folder
        ("keep purge", pathlib.Path("state")),
        # the scratch sweep's boundary is its work folder
        ("scratch sweep", pathlib.Path("work") / "scratch"),
        # the attempt's temporary removal is bounded by its tmp/ base
        ("attempt tmp", pathlib.Path("tmp")),
    ],
)
def test_a_removal_outside_the_state_folder_is_left_in_place_and_named(
    tmp_path: pathlib.Path,
    recwarn: pytest.WarningsRecorder,
    name: str,
    boundary: pathlib.Path,
) -> None:
    """Every removal's boundary, and a folder outside it, is refused and named.

    The three removals each own one boundary: the state folder for the keep
    purge, the work folder for the scratch sweep, the ``tmp/`` base for the
    attempt's temporary folder. Handed that boundary itself, or a folder
    outside it, the bounded check leaves the folder and everything in it in
    place and a warning names the refused path.
    """
    del name
    boundary = tmp_path / boundary
    boundary.mkdir(parents=True)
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
    # A warning names the refused paths.
    names = " ".join(str(w.message) for w in recwarn)
    assert str(boundary) in names
    assert str(outside) in names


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
    repo = pathlib.Path(__file__).resolve().parents[5]
    offenders = [rel for rel in _BOUNDED_FILES if "shutil.rmtree" in (repo / rel).read_text(encoding="utf-8")]
    assert not offenders, (
        "a raw shutil.rmtree call bypasses the bounded check: "
        + ", ".join(offenders)
        + "; route the removal through forms.remove_folder_bounded instead"
    )
