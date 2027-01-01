"""A full module guide gets a trim issue, not a stuck issue (issue #3845).

The ready check refuses an issue whose criteria name a guide already at the
line limit (:mod:`dev_org.model.board.board_files`). On 24 December two ready
issues waited every round on full guides, and the loop only logged it. Now
the idle groom step files one issue per full guide asking to free two lines,
naming the issues that wait on it, and files no second one while that is
open: the open issue's title starts with :func:`trim_mark`.

The core decides which guides and what the issue says; filing it is the
board the caller hands in (ADR-DEV-012).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from dev_org.model.board.board import slice_reasons
from dev_org.model.board.board_files import EXPERT_LIMIT, full_expert_reasons
from dev_org.model.names.labels import TYPE_DELIVERY_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_org.model.board.board import BoardIssue

    Emit = Callable[[str, dict[str, object]], None]

#: How many lines a trim frees: room for a change that swaps two lines for one.
TRIM_LINES = 2
#: The labels a trim issue is filed with; the operator still marks it ready.
TRIM_LABELS = (TYPE_DELIVERY_LABEL, "prio:2")


class TrimBoard(Protocol):
    """The part of the board a trim needs: find an open issue by title, and file one."""

    def open_issue_titled(self, mark: str) -> str | None:
        """The number of the open issue whose title starts with ``mark``, if any."""
        ...

    def file_main_issue(self, *, title: str, body: str, labels: Sequence[str]) -> str:
        """File an issue; return its number."""
        ...


def trim_mark(guide: str) -> str:
    """The title of a guide's trim issue, which also finds an open one."""
    return f"Free two lines in {guide}"


def _full_guides(issue: BoardIssue, board: Sequence[BoardIssue]) -> list[str]:
    """The full guides an issue waits on, when they are its only reasons to wait."""
    full = full_expert_reasons(issue.expert_lines)
    reasons = slice_reasons(issue, board)
    if not full or set(reasons) != set(full):
        return []
    return [path for path, lines in issue.expert_lines.items() if lines >= EXPERT_LIMIT]


def guides_to_trim(issues: Sequence[BoardIssue]) -> dict[str, list[str]]:
    """Each full guide that alone keeps a ready issue waiting, with the issues it keeps."""
    waiting: dict[str, list[str]] = {}
    for issue in issues:
        for guide in _full_guides(issue, issues):
            waiting.setdefault(guide, []).append(issue.external_id)
    return waiting


def trim_body(guide: str, waiters: Sequence[str]) -> str:
    """The trim issue's text; its criteria never name the guide, so it is not refused itself."""
    named = ", ".join(f"issue #{number}" for number in waiters)
    return (
        f"## Why\n\nThe module guide `{guide}` holds {EXPERT_LIMIT} lines, the limit, "
        f"so the ready check refuses {named}, which names it. Freeing {TRIM_LINES} lines "
        "lets the waiting issue start.\n\n"
        "## Acceptance criteria\n\n"
        f"- [ ] 1. The guide under Expected files holds at most {EXPERT_LIMIT - TRIM_LINES} lines, "
        "and the detail it drops lives in a design note it points to.\n\n"
        f"## Expected files\n\n- {guide}\n\n## Depends on\n\n- nothing\n"
    )


def file_guide_trims(issues: Sequence[BoardIssue], board: TrimBoard, emit: Emit) -> list[str]:
    """File one trim issue per full guide that has none open; return the numbers filed."""
    filed: list[str] = []
    for guide, waiters in guides_to_trim(issues).items():
        named: dict[str, object] = {"guide": guide, "waiting": list(waiters)}
        open_one = board.open_issue_titled(trim_mark(guide))
        if open_one is not None:
            emit("backlog.trim_open", {**named, "issue": open_one})
            continue
        number = board.file_main_issue(
            title=trim_mark(guide), body=trim_body(guide, waiters), labels=TRIM_LABELS
        )
        emit("backlog.trim_filed", {**named, "issue": number})
        filed.append(number)
    return filed
