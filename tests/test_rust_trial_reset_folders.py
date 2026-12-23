"""The Rust trial reset lists and removes only the trial's attempt folders (issue #3288)."""

from __future__ import annotations

import dataclasses
import pathlib
import sys
from typing import TYPE_CHECKING

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))

import rust_trial_reset as reset

if TYPE_CHECKING:
    from collections.abc import Sequence


def _no_github(argv: Sequence[str]) -> str:
    if list(argv[:3]) == ["gh", "issue", "create"]:
        return "https://github.com/x/y/issues/1\n"
    return ""


def _clone(folder: pathlib.Path, url: str) -> pathlib.Path:
    (folder / ".git").mkdir(parents=True)
    (folder / ".git" / "config").write_text(
        f'[core]\n\tbare = false\n[remote "origin"]\n\tfetch = +refs/heads/*\n\turl = {url}\n',
        encoding="utf-8",
    )
    return folder


def _worktree(folder: pathlib.Path, clone: pathlib.Path) -> pathlib.Path:
    gitdir = clone / ".git" / "worktrees" / folder.name
    gitdir.mkdir(parents=True)
    (gitdir / "commondir").write_text("../..\n", encoding="utf-8")
    folder.mkdir(parents=True)
    (folder / ".git").write_text(f"gitdir: {gitdir}\n", encoding="utf-8")
    return folder


def _work(tmp_path: pathlib.Path) -> tuple[pathlib.Path, list[pathlib.Path], list[pathlib.Path]]:
    work = tmp_path / "work"
    trial_clone = _clone(tmp_path / "repos" / "trial", f"git@github.com:{reset.TRIAL_REPO}.git")
    own_clone = _clone(tmp_path / "repos" / "devorg", "https://github.com/roykollensvendsen/dev-org.git")
    trial = [
        _worktree(work / "rust-trial" / "1-count-the-words", trial_clone),
        _clone(
            work / "rust-trial" / "2-count-lines", "https://github.com/roykollensvendsen/devorg-rust-trial"
        ),
    ]
    other = [
        _worktree(work / "devorg" / "3288-the-rust-trial-reset", own_clone),
        _clone(work / "other" / "5-x", "https://github.com/someone/devorg-rust-trial-fork.git"),
    ]
    (work / "scratch" / "notes").mkdir(parents=True)
    return work, trial, [*other, work / "scratch" / "notes"]


def test_the_default_run_lists_the_trial_folders_as_step_4_and_removes_nothing(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    work, trial, other = _work(tmp_path)
    assert reset.main([], run=_no_github, work=work) == 0
    out = capsys.readouterr().out
    step = out.split("4. Remove the trial's attempt folders", 1)[1]
    listed = [line.removeprefix("   - ") for line in step.splitlines()[1:] if line.startswith("   - ")]
    assert listed == [str(f) for f in trial]
    assert all(f.exists() for f in [*trial, *other])


def test_apply_removes_only_the_trial_folders_and_leaves_dev_orgs_own(tmp_path: pathlib.Path) -> None:
    work, trial, other = _work(tmp_path)
    assert reset.main(["--apply"], run=_no_github, work=work) == 0
    assert not any(f.exists() for f in trial)
    assert all(f.exists() for f in other)


def test_a_folder_outside_the_work_folder_is_refused_before_anything_changes(tmp_path: pathlib.Path) -> None:
    work, _, other = _work(tmp_path)
    outside = _clone(
        tmp_path / "elsewhere" / "a" / "b", "https://github.com/roykollensvendsen/devorg-rust-trial"
    )
    plan = reset.build_plan(reset.TRIAL_REPO, [], _no_github, work)
    calls: list[Sequence[str]] = []

    def record(argv: Sequence[str]) -> str:
        calls.append(argv)
        return ""

    bad = dataclasses.replace(plan, folders=[outside, other[0]])
    with pytest.raises(reset.ResetRefusedError):
        reset.apply(bad, record)
    assert calls == []
    assert outside.exists()


def test_the_note_no_longer_leaves_step_4_to_be_done_by_hand() -> None:
    text = reset.NOTE.read_text(encoding="utf-8")
    section = text.split("## Resetting the trial", 1)[1].split("\n## ", 1)[0]
    assert "by hand" not in section
    assert "steps 2, 3 and 4" in section
