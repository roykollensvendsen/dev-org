"""Wire the fix-forward mend of a red main to GitHub (issue #4176).

The core decides when a mend is due; this module chooses how one starts
(ADR-DEV-012). A mend starts as a ready delivery issue on the board, and the
open pull requests and the open watch and mend issues are read from the same
adapter, so one red main gets one mend issue (issue #4429).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from dev_org.core.merge.main_watch.main_mend import MainMend
from dev_org.core.merge.main_watch.main_watch import ISSUE_LABELS, TITLE_MARK

if TYPE_CHECKING:
    from collections.abc import Sequence


class MendBoard(Protocol):
    """What the mend needs from the board host: file an issue, list the open PRs."""

    def file_main_issue(self, *, title: str, body: str, labels: Sequence[str]) -> str:
        """File an issue; return its number."""
        ...

    def list_open_prs(self) -> list[dict[str, object]]:
        """The open pull requests, each with its title and body."""
        ...

    def open_issues_labelled(self, label: str) -> list[dict[str, object]]:
        """The open issues that carry one label, each with its number and title."""
        ...


#: The title mark of a mend issue; it differs from the watch's own mark, so the two never mix.
MEND_MARK = "Mend red main"

#: The labels of the lesson filed once a mend has landed (issue #4423): a ready lesson delivery.
LESSON_LABELS = ("lesson", "type:delivery", "engine:claude-code", "ready")


#: Where a mend starts when no failing test names a Python file, such as a bare workflow name.
_NO_TEST_FILE = "tests/"


def mend_files(tests: Sequence[str]) -> list[str]:
    """The file of each failing ``path::name`` test, once each, in order.

    The loop skips a slice with no expected files (BOARD-R4), so a mend
    always lists at least the tests folder (issue #4412).
    """
    files = dict.fromkeys(test.split("::", 1)[0] for test in tests)
    return [path for path in files if path.endswith(".py")] or [_NO_TEST_FILE]


def mend_issue_body(brief: str, tests: Sequence[str]) -> str:
    """The mend issue's body: the brief, one criterion per failing test, and the tests' files."""
    criteria = [f"- [ ] {n}. `{test}` passes on main." for n, test in enumerate(tests, start=1)]
    return "\n".join(
        [
            "## Why",
            "",
            brief,
            "",
            "## Acceptance criteria",
            "",
            *criteria,
            "",
            "## Expected files",
            "",
            *[f"- {path}" for path in mend_files(tests)],
            "",
            "## Depends on",
            "",
            "- nothing",
        ]
    )


def open_pr_texts(adapter: MendBoard) -> list[str]:
    """Each open pull request's title and body, as one text."""
    return [f"{pr.get('title') or ''}\n{pr.get('body') or ''}" for pr in adapter.list_open_prs()]


def red_main_issues(adapter: MendBoard) -> list[tuple[str, str]]:
    """The open watch and mend issues as ``(number, title)``; both carry the watch's priority label."""
    return [
        (str(issue.get("number")), str(issue.get("title") or ""))
        for issue in adapter.open_issues_labelled(ISSUE_LABELS[0])
        if str(issue.get("title") or "").startswith((TITLE_MARK, MEND_MARK))
    ]


def main_mend(adapter: MendBoard) -> MainMend:
    """The mend the running loop's main watch uses, starting its delivery as a board issue."""

    def start(brief: str, tests: Sequence[str]) -> str:
        return str(
            adapter.file_main_issue(
                title=f"{MEND_MARK}: {tests[0]}", body=mend_issue_body(brief, tests), labels=ISSUE_LABELS
            )
        )

    def file_lesson(title: str, body: str) -> str:
        return str(adapter.file_main_issue(title=title, body=body, labels=LESSON_LABELS))

    return MainMend(
        start,
        lambda: open_pr_texts(adapter),
        file_lesson=file_lesson,
        open_issues=lambda: red_main_issues(adapter),
    )
