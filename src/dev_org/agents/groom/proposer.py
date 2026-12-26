"""An engine-backed proposer for the idle lane's groom step (issue #1243).

The core's :func:`~dev_org.core.backlog_groom.groom_idle_lane` decides which
issue an idle lane prepares and what it lacks; it writes nothing itself. This
adapter is the ``propose`` callable it is handed: it asks an engine for the
text, and writes it as a comment on the issue.

- A ``split`` need gets a ``devorg:split`` comment whose JSON block is the
  engine's proposal, read and rendered by the split steps the caller hands
  in (issue #2161), the same code ``dev-org approve`` reads it with, so an
  unreadable proposal is never posted. A part of one criterion is joined
  with a neighbour, and a proposal ``approve`` would still refuse is not
  posted (issue #2097).
- A ``groom`` need gets the engine's proposed sections, closed by the
  ``devorg:groom`` marker.
- A split need whose issue was released as partial (issue #1274) names the
  saved work's tag in every slice's ``## Why``, read from the release comment.

An issue that already carries the matching proposal is passed over (False),
so the walk moves to the next issue. A split note that proposes no parts is
not a proposal, so it never blocks a new one (issue #1325). The engine is a plain ``ask`` callable
(prompt in, text out), and the board offers only reading and writing
comments; the caller chooses both (ADR-DEV-012).
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from typing import TYPE_CHECKING, Protocol

from dev_org.agents.groom.rules import SKILL_PATH, with_rules
from dev_org.core.backlog_groom import GROOM_MARKER, check_issue_text, split_limit_faults
from dev_org.core.released_split import saved_tag

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from dev_org.core.backlog_groom import GroomNeed

#: How long one engine answer may take before the lane gives up on it.
ASK_TIMEOUT_S = 600
#: How much of an unreadable answer the failure quotes (issue #3534).
ANSWER_QUOTE = 200

_JSON_BLOCK = re.compile(r"```json\n(.*?)```", re.DOTALL)

SPLIT_BRIEF = """You prepare a GitHub issue that is too large for one delivery.
Propose how to split it into smaller slices. Answer with one ```json block only,
an object with "issue" (the number), "reason" (one sentence) and "parts": a list
of objects with "part" (1, 2, ...), "criteria" (the criterion numbers it takes),
"title", "depends_on_parts" and "expected_files". Every criterion goes to exactly
one part.

{limits}

Issue #{number}: {title}

{body}
"""

#: What the split brief says when the issue breaks no size limit (issue #4495).
NO_LIMIT_BROKEN = (
    "The issue breaks no size limit. If it is one piece of work, answer with one part "
    "that takes every criterion, and the issue stays whole."
)

GROOM_BRIEF = """You prepare a GitHub issue that cannot be picked because it lacks
these sections: {sections}. Write only the missing sections, each under its own
"## <name>" heading, in plain English, from what the issue already says. Do not
repeat the rest of the issue.

Issue #{number}: {title}

{body}
"""


class CommentBoard(Protocol):
    """The part of the board the proposer needs: an issue's comments."""

    def issue_comments(self, external_id: str) -> list[str]:
        """The issue's comment bodies, oldest first."""
        ...

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment on the issue."""
        ...


class SplitSteps(Protocol):
    """What a split is and how it reads, handed in by the caller (issue #2161).

    The core owns these rules; the caller that builds the proposer passes
    them in, so this adapter never imports the split core (ADR-DEV-012).
    """

    def comment(self, data: dict[str, object], *, issue: int | None, body: str, tag: str) -> str:
        """The ``devorg:split`` comment for the engine's parsed proposal; ValueError when unfit."""
        ...

    def proposes_parts(self, comments: Sequence[str]) -> bool:
        """Whether the issue's newest split comment proposes at least one part."""
        ...


class GroomProposer:
    """Write an engine's split or groom proposal on an issue, once."""

    def __init__(
        self, board: CommentBoard, ask: Callable[[str], str], *, split: SplitSteps, skill: Path = SKILL_PATH
    ) -> None:
        """Bind the proposer to the board, the engine, the split steps, and the skill whose rules it follows.

        ``skill`` is read on every proposal, so an edit to the skill in the
        checkout reaches the engine without a code change (issue #1315).
        """
        self.board = board
        self.ask = ask
        self.split = split
        self.skill = skill

    def _ask(self, brief: str) -> str:
        """Ask the engine, with the skill's grooming rules ahead of the brief."""
        return self.ask(with_rules(brief, self.skill))

    def __call__(self, need: GroomNeed) -> bool:
        """Write the proposal; False when the issue already carries one."""
        issue = need.issue
        comments = self.board.issue_comments(issue.external_id)
        if need.kind == "split":
            already = self.split.proposes_parts(comments)
        else:
            already = any(GROOM_MARKER in comment for comment in comments)
        if already and not need.renew:
            return False
        number = issue.external_id.removeprefix("GH-")
        if need.kind == "split":
            brief = SPLIT_BRIEF.format(
                number=number, title=issue.title, body=issue.body, limits=limits_line(issue.body)
            )
            answer = self._ask(brief)
            data = split_data(answer)
            body = self.split.comment(data, issue=int(number), body=issue.body, tag=saved_tag(comments))
        else:
            sections = ", ".join(need.sections)
            answer = self._ask(
                GROOM_BRIEF.format(number=number, title=issue.title, body=issue.body, sections=sections)
            )
            body = groom_comment(answer, need.sections)
            check_issue_text(issue.title, f"{issue.body}\n\n{answer}")
        self.board.add_issue_comment(issue.external_id, body)
        return True


def limits_line(body: str) -> str:
    """The brief's line on size: each limit the issue breaks and its count, so one part is not enough."""
    faults = split_limit_faults(body)
    if not faults:
        return NO_LIMIT_BROKEN
    return "One part is not enough, for the issue breaks these limits: " + "; ".join(faults) + "."


def split_comment(answer: str, split: SplitSteps, *, tag: str = "") -> str:
    """The ``devorg:split`` comment for an engine's answer; ValueError when unreadable.

    ``tag`` names a released partial's saved work, added to every slice's why.
    """
    return split.comment(split_data(answer), issue=None, body="", tag=tag)


def split_data(answer: str) -> dict[str, object]:
    """The JSON object of the engine's split answer; ValueError when it is not JSON.

    Anything but an object reads as a proposal without parts, which the
    split steps refuse. The error quotes the answer's first 200 characters,
    so ``backlog.groom_failed`` shows what the engine said (issue #3534).
    """
    match = _JSON_BLOCK.search(answer)
    text = match.group(1) if match else answer
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        msg = f"the engine's split proposal is not JSON: {error}; the answer began: {answer[:ANSWER_QUOTE]!r}"
        raise ValueError(msg) from error
    return data if isinstance(data, dict) else {}


def groom_comment(answer: str, sections: tuple[str, ...]) -> str:
    """The ``devorg:groom`` comment proposing the missing sections."""
    text = answer.strip()
    if not text:
        msg = "the engine proposed no text"
        raise ValueError(msg)
    named = ", ".join(f"`## {section}`" for section in sections)
    return f"An idle lane proposes the missing {named} for this issue.\n\n{text}\n\n{GROOM_MARKER}\n"


def claude_print(prompt: str) -> str:
    """Ask Claude Code in print mode; RuntimeError when it is missing or fails."""
    if shutil.which("claude") is None:
        msg = "claude is not installed"
        raise RuntimeError(msg)
    try:
        result = subprocess.run(
            ["/usr/bin/env", "claude", "-p"],
            input=prompt,
            capture_output=True,
            text=True,
            timeout=ASK_TIMEOUT_S,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        msg = f"claude -p gave no answer within {ASK_TIMEOUT_S} seconds"
        raise RuntimeError(msg) from error
    if result.returncode != 0:
        msg = f"claude -p exited {result.returncode}: {result.stderr.strip()[:300]}"
        raise RuntimeError(msg)
    return result.stdout


__all__ = [
    "ANSWER_QUOTE",
    "ASK_TIMEOUT_S",
    "GROOM_BRIEF",
    "NO_LIMIT_BROKEN",
    "SPLIT_BRIEF",
    "CommentBoard",
    "GroomProposer",
    "SplitSteps",
    "claude_print",
    "groom_comment",
    "limits_line",
    "split_comment",
    "split_data",
]
