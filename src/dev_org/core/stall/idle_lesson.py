"""Turn an idle spell no relief rule explains into one lesson issue (issue #3645, epic #3611).

The idle watch names a spell with ``flow.idle`` once lanes stood free past the
limit while ready issues waited. When no relief rule acts on the kind of item
the spell waits on (a pull request, or a reason that names no issue), nothing
would lift it, so this files one ``prio:1`` lesson naming the blocker, the
waiting issues, the free lanes and a trace excerpt. A later spell with the same
blocker kind comments on the open lesson instead; the lesson is found on the
board by its title, so a loop restart never files a second one. Filing is
best-effort: a failure records ``flow.lesson_failed`` and never stops the loop.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from dev_org.core.labels import NEEDS_HUMAN_LABEL, TYPE_DELIVERY_LABEL
from dev_org.core.stall.idle import blocker_kind, unexplained
from dev_org.core.stall.lesson import FAILURES, LABEL, LessonBoard, excerpt, fenced, record_safely

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

_LOG = logging.getLogger(__name__)


def title(kind: str) -> str:
    """The lesson's title for one blocker kind; the board is searched for exactly this text."""
    return f"Lesson: lanes stood idle on a {kind} blocker no relief rule covers"


def _facts(spell: Mapping[str, object]) -> str:
    """The spell's facts as a list: blocker, waiting issues, free lanes, how long."""
    issues = spell.get("waiting")
    waiting = ", ".join(f"#{issue}" for issue in issues) if isinstance(issues, list) else ""
    return (
        f"- Blocker: {spell.get('blocker')}\n- Waiting issues: {waiting or '(none)'}\n"
        f"- Free lanes: {spell.get('free_lanes')}\n- Idle for: {spell.get('idle_s')} seconds\n"
    )


def issue_body(spell: Mapping[str, object], lines: list[str]) -> str:
    """The lesson issue's body: why, the spell's facts, the excerpt, and the criterion."""
    kind = blocker_kind(str(spell.get("blocker") or ""))
    return (
        "## Why\n\n"
        f"Lanes stood idle while ready issues waited on {spell.get('blocker')}, "
        f"a `{kind}` blocker that no relief rule acts on, so nothing would lift the spell.\n\n"
        f"{_facts(spell)}\n## Trace excerpt\n\n{fenced(lines)}\n\n"
        "## Acceptance criteria\n\n"
        f"- [ ] 1. A relief rule acts on a `{kind}` blocker, and a test replays the excerpt above.\n\n"
        "## Expected files\n\n"
        "Unknown: the operator names the files of the new relief rule.\n\n"
        "## Depends on\n\n- nothing\n"
    )


def comment_body(spell: Mapping[str, object], lines: list[str]) -> str:
    """A later spell with the same blocker kind, as a comment on the open lesson."""
    return f"Lanes stood idle again on {spell.get('blocker')}.\n\n{_facts(spell)}\n{fenced(lines)}\n"


def _open_lesson(board: LessonBoard, kind: str) -> str:
    """The number of the open lesson for this blocker kind, or empty."""
    wanted = title(kind)
    for issue in board.open_issues_labelled(LABEL):
        if str(issue.get("title") or "") == wanted:
            return str(issue.get("number") or "")
    return ""


def file_one(spell: Mapping[str, object], board: LessonBoard, path: Path | None = None) -> tuple[str, str]:
    """File or comment the lesson for one spell; answer what was done and the issue number."""
    kind = blocker_kind(str(spell.get("blocker") or ""))
    lines = excerpt(str(spell.get("blocker") or ""), path)
    number = _open_lesson(board, kind)
    if number:
        board.add_issue_comment(number, comment_body(spell, lines))
        return "commented", number
    labels = (LABEL, NEEDS_HUMAN_LABEL, TYPE_DELIVERY_LABEL)
    body = issue_body(spell, lines)
    number = board.create_issue(title=title(kind), body=body, labels=labels, milestone=None)
    return "filed", number


def file_idle_lesson(
    spell: Mapping[str, object],
    board: Callable[[], object],
    record: Callable[[str, dict[str, object]], None],
    path: Path | None = None,
) -> None:
    """File the lesson for a named spell no rule explains; a failure records ``flow.lesson_failed``.

    ``board`` opens the board only when a lesson is due, so a spell a rule
    covers never touches it.
    """
    if not unexplained(spell):
        return
    facts: dict[str, object] = {"rule": "idle-unexplained", "subject": spell.get("blocker")}
    try:
        opened = board()
        if not isinstance(opened, LessonBoard):
            msg = "the board offers no lesson filing"
            raise TypeError(msg)
        action, number = file_one(spell, opened, path)
    except FAILURES as error:
        _LOG.warning("idle lesson not filed: %s", error)
        record_safely(record, "flow.lesson_failed", {**facts, "error": str(error)})
        return
    record_safely(record, f"flow.lesson_{action}", {**facts, "issue": f"issue #{number}"})


__all__ = ["comment_body", "file_idle_lesson", "file_one", "issue_body", "title"]
