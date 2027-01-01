"""A conflicting rebase is undone and ends FAILED conflict (DEL-R2, DEL-R25)."""

from __future__ import annotations

from dev_org.core.delivery.attempts.carry_over import LeftBehind, brief_section
from dev_org.model.results.conflict_end import MERGE_BLOCKED, end_on_conflict


class _Git:
    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, *args: str) -> str:
        self.calls.append(args)
        if args[:1] == ("diff",):
            return "src/a.py\nsrc/b.py\n"
        return ""


def test_conflict_is_undone_and_names_files_with_open_pr() -> None:
    git = _Git()
    notes: list[str] = []
    end = end_on_conflict(git, pr_open=True, write_note=notes.append)
    assert (end.outcome, end.reason) == ("FAILED", "conflict")
    assert end.files == ("src/a.py", "src/b.py")
    assert ("rebase", "--abort") in git.calls
    assert notes == [MERGE_BLOCKED]
    brief = brief_section(LeftBehind(conflicts=end.files))
    assert "src/a.py" in brief


def test_conflict_without_pr_writes_no_note() -> None:
    notes: list[str] = []
    end = end_on_conflict(_Git(), pr_open=False, write_note=notes.append)
    assert notes == []
    assert end.notes == ()
