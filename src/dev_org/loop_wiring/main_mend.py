"""Wire the fix-forward mend of a red main to GitHub (issue #4176).

The core decides when a mend is due; this module chooses how one starts
(ADR-DEV-012). A mend starts as a ready delivery issue on the board, and the
open pull requests are read from the same adapter.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from dev_org.core.main_mend import MainMend
from dev_org.core.main_watch import ISSUE_LABELS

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


#: The title mark of a mend issue; it differs from the watch's own mark, so the two never mix.
MEND_MARK = "Mend red main"

#: The labels of the lesson filed once a mend has landed (issue #4423): a ready lesson delivery.
LESSON_LABELS = ("lesson", "type:delivery", "engine:claude-code", "ready")


def mend_issue_body(brief: str, tests: Sequence[str]) -> str:
    """The mend issue's body: the brief, then one criterion per failing test."""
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
            "## Depends on",
            "",
            "- nothing",
        ]
    )


def open_pr_texts(adapter: MendBoard) -> list[str]:
    """Each open pull request's title and body, as one text."""
    return [f"{pr.get('title') or ''}\n{pr.get('body') or ''}" for pr in adapter.list_open_prs()]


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

    return MainMend(start, lambda: open_pr_texts(adapter), file_lesson=file_lesson)
