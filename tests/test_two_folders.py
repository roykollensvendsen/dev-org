"""t-GH-698: dev-org keeps its own files in two folders only (DEL-R28).

dev-org's own files must lie in ``~/.config/dev-org/`` (what the operator gave
it) and ``~/.local/state/dev-org/`` (what it made), never in a third place.
The one file that used to break the rule is the per-delivery worktrees root,
which defaulted to ``~/.local/share/dev-org/worktrees``. These tests prove
the default now sits under the state folder, that the old place is still named
by ``doctor`` for an operator to move (never deleted), and that an attempt's
throwaway home keeps its worktrees under the attempt.
"""

from __future__ import annotations

from pathlib import Path

from dev_org.core.delivery.steps import delivery
from dev_org.entries.commands.doctor import checks as doctor
from dev_org.foundation.state import forms


def test_default_worktrees_root_lies_under_the_state_folder(monkeypatch) -> None:
    """DEL-R28: the delivery worktrees default under the state folder, not .local/share."""
    monkeypatch.delenv("DEVORG_WORKTREES_ROOT", raising=False)
    monkeypatch.delenv("DEVORG_STATE_DIR", raising=False)
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    root = delivery.default_worktrees_root()
    # The working-copy folder of DEL-R28 sits under the state folder.
    assert root == forms.work_dir()
    _assert_under(root, forms.state_dir())
    # The old third place is never used by default.
    assert root != forms.legacy_worktrees_dir()


def _assert_under(child: Path, parent: Path) -> None:
    """Assert ``child`` lies under ``parent``, with a readable failure."""
    try:
        child.relative_to(parent)
    except ValueError as error:
        msg = f"{child} does not lie under the state folder {parent}"
        raise AssertionError(msg) from error


def test_default_worktrees_root_still_honours_the_operator_root(monkeypatch, tmp_path) -> None:
    """ADR-DEV-020: DEVORG_WORKTREES_ROOT still names the disk, outright."""
    chosen = tmp_path / "on-a-big-disk" / "worktrees"
    monkeypatch.setenv("DEVORG_WORKTREES_ROOT", str(chosen))
    assert delivery.default_worktrees_root() == chosen


def test_legacy_worktrees_dir_names_the_old_place() -> None:
    """The old third folder is a fixed, known place (the legacy root)."""
    legacy = forms.legacy_worktrees_dir()
    assert ".local" in legacy.parts
    assert legacy.name == "worktrees"
    assert legacy.parent.name == "dev-org"
    # The old place is under the home's share folder — the thing the task moves away from.
    assert ".share" not in forms.work_dir().parts


def test_doctor_names_old_place_worktrees_as_a_note_not_missing(monkeypatch, tmp_path) -> None:
    """AC2: copies left in the old place are found and named in doctor, never deleted.

    The leftovers row becomes a ``note`` that names the old folder and its
    working copies for the operator to move; it must never be ``MISSING`` (a
    copy may be a delivery in flight) and no file is removed.
    """
    legacy = tmp_path / "old" / "worktrees"
    (legacy / "devorg-t-GH-13-fix").mkdir(parents=True)
    (legacy / "devorg/220-move-the-decimal").mkdir(parents=True)
    # Point the old-place lookup away from the real machine, and keep the git
    # probe quiet: no git on PATH means the branch list stays empty, so the
    # leftover row rests on the old-place finding alone.
    monkeypatch.setattr(forms, "legacy_worktrees_dir", lambda: legacy)
    monkeypatch.setattr(doctor.shutil, "which", lambda name: None if name == "git" else "gh")

    row = doctor._check_leftovers()  # noqa: SLF001 - the seam under test
    assert row.name == "leftovers"
    assert row.state == "note"
    assert "2 delivery working copies" in row.found
    # doctor writes a folder under the home folder as ``~/...``; a delivery's
    # temporary folder lies under the home folder, so accept that spelling.
    home = str(Path.home())
    shown = "~" + str(legacy)[len(home) :] if str(legacy).startswith(home + "/") else str(legacy)
    assert shown in row.found
    # Both the old-place worktrees are still on disk, untouched.
    assert (legacy / "devorg-t-GH-13-fix").is_dir()
    assert (legacy / "devorg/220-move-the-decimal").is_dir()


def test_doctor_leftovers_stays_ok_when_the_old_place_is_empty(monkeypatch, tmp_path) -> None:
    """An empty or absent old place changes nothing: the row reads ok."""
    monkeypatch.setattr(forms, "legacy_worktrees_dir", lambda: tmp_path / "no-such-old-place")
    monkeypatch.setattr(doctor.shutil, "which", lambda name: None if name == "git" else "gh")
    assert doctor._check_leftovers() == doctor.Row(  # noqa: SLF001 - the seam under test
        "leftovers", "ok", "nothing dev-org made is left without a delivery"
    )


def test_attempt_sandbox_keeps_worktrees_under_the_attempt(tmp_path) -> None:
    """An attempt runs with its own worktrees root, never the operator's (#647).

    :func:`forms.attempt_sandbox` names a throwaway worktrees root inside the
    attempt's workspace, so with that override a delivery's worktrees land in
    the attempt and are removed with it, while the default still points at the
    operator's state folder.
    """
    workspace = tmp_path / "workspace"
    env = forms.attempt_sandbox(workspace)
    sandbox_root = Path(env[forms.WORKTREES_ROOT_ENV])
    # The sandboxed root lies inside the attempt's workspace state.
    _assert_under(sandbox_root, workspace)
    # And specifically under the sandbox's own state, not the operator's.
    assert sandbox_root.is_relative_to(workspace / forms.SANDBOX_DIRNAME)
