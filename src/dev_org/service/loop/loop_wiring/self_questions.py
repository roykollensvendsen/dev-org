"""The daily session that questions the largest loss, built for the board loop (issue #4501).

The rules live in ``core/flow/self_questions.py``. This file reads the trace,
the board, the questions and the merged changes for it, files its lesson as
the other lessons are filed, and runs the session on a thread of its own, so
the loop never waits for it. The command hands in the session itself.
"""

from __future__ import annotations

import re
import subprocess
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow.losses_daily import read_records
from dev_org.core.observe.flow.flow.rate import read_flow_records
from dev_org.core.observe.flow.flow.self_questions import (
    EVENTS,
    Acts,
    Lesson,
    Loss,
    Reads,
    SelfQuestions,
    Session,
)
from dev_org.foundation.support.git_run import run_git
from dev_org.service.loop.loop_wiring.flow_lesson import file_lesson

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_org.model.board.board import BoardIssue

    Emit = Callable[[str, dict[str, object]], None]

#: The skill that holds the questions, in the checkout the loop runs in.
SKILL = Path("skills/dev-org-self-questions/SKILL.md")

#: The rule the filed lesson's records name, as the report counts them.
RULE = "self-questions"

#: How many merged changes the session is told of, the newest first.
CHANGES = 40

#: A shorter word of a cause says too little to find a change by.
_WORD = re.compile(r"[a-z]{6,}")


def merged_changes(root: Path, loss: Loss) -> list[str]:
    """The last month's changes on main whose message shares two words with the cause."""
    words = sorted(set(_WORD.findall(loss.cause)))
    code, log = run_git(root, ["log", "origin/main", "--since=30.days", "--format=%h %as %s%x1f%b%x1e"])
    if code != 0:
        return []
    needed = min(2, len(words))
    found: list[str] = []
    for entry in log.split("\x1e"):
        shared = sum(1 for word in words if word in entry.lower())
        if needed and shared >= needed:
            found.append(entry.partition("\x1f")[0].strip())
    return found[:CHANGES]


def utc_now() -> datetime:
    """The clock the watch reads its day from."""
    return datetime.now(UTC)


def in_background(job: Callable[[], None]) -> None:
    """Run the session beside the loop; a stopping loop does not wait for it."""
    threading.Thread(target=job, name="dev-org-self-questions", daemon=True).start()


def _open_issues(issues: Callable[[], Sequence[BoardIssue]]) -> Sequence[BoardIssue] | None:
    try:
        return issues()
    except RuntimeError, OSError, ValueError:  # a failed board read must not stop the loop
        return None


def _history(root: Path, loss: Loss) -> list[str]:
    try:
        return merged_changes(root, loss)
    except RuntimeError, OSError, subprocess.SubprocessError:  # the session can answer without it
        return []


def _skill_text(root: Path) -> str:
    try:
        return (root / SKILL).read_text(encoding="utf-8")
    except OSError:
        return ""


def self_questions_watch(
    trace: Path,
    issues: Callable[[], Sequence[BoardIssue]],
    board: Callable[[], object],
    emit: Emit,
    ask: Callable[[str], Session],
) -> SelfQuestions:
    """The flow watch's daily session on the largest cause in ``flow.losses`` no open issue covers.

    It must run after ``daily_losses_watch``, which writes the sum it reads.
    """
    root = Path.cwd()

    def file(lesson: Lesson, loss: Loss) -> str:
        decision = {"action": "file", "title": lesson.title, "body": lesson.body, "subject": loss.cause}
        return file_lesson(decision, board, emit, rule=RULE, labels=lesson.labels)

    reads = Reads(
        daily=lambda: read_flow_records(trace, EVENTS),
        stops=lambda: read_records(trace),
        issues=lambda: _open_issues(issues),
        skill=lambda: _skill_text(root),
        history=lambda loss: _history(root, loss),
    )
    return SelfQuestions(reads, Acts(ask, file, emit, in_background), utc_now)


__all__ = ["CHANGES", "RULE", "SKILL", "in_background", "merged_changes", "self_questions_watch", "utc_now"]
