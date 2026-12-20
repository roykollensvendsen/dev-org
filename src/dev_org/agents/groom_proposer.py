"""An engine-backed proposer for the idle lane's groom step (issue #1243).

The core's :func:`~dev_org.core.backlog_groom.groom_idle_lane` decides which
issue an idle lane prepares and what it lacks; it writes nothing itself. This
adapter is the ``propose`` callable it is handed: it asks an engine for the
text, and writes it as a comment on the issue.

- A ``split`` need gets a ``devorg:split`` comment whose JSON block is the
  engine's proposal, read and rendered by the same code ``dev-org approve``
  reads it with, so an unreadable proposal is never posted. A part of one
  criterion is joined with a neighbour, and a proposal ``approve`` would
  still refuse is not posted (issue #2097).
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
from dataclasses import replace
from typing import TYPE_CHECKING, Protocol

from dev_org.agents.groom_rules import SKILL_PATH, with_rules
from dev_org.agents.split_fit import check_fits, join_thin_parts
from dev_org.core.backlog_groom import (
    GROOM_MARKER,
    GroomRefusedError,
    check_issue_text,
    title_faults,
)
from dev_org.core.released_split import saved_tag, with_saved_tag
from dev_org.core.split.proposal import SplitError, newest_proposal, proposal_from_dict
from dev_org.core.split.render import render_proposal_comment

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from dev_org.core.backlog_groom import GroomNeed
    from dev_org.core.split.proposal import SplitProposal

#: How long one engine answer may take before the lane gives up on it.
ASK_TIMEOUT_S = 600

_JSON_BLOCK = re.compile(r"```json\n(.*?)```", re.DOTALL)

SPLIT_BRIEF = """You prepare a GitHub issue that is too large for one delivery.
Propose how to split it into smaller slices. Answer with one ```json block only,
an object with "issue" (the number), "reason" (one sentence) and "parts": a list
of objects with "part" (1, 2, ...), "criteria" (the criterion numbers it takes),
"title", "depends_on_parts" and "expected_files". Every criterion goes to exactly
one part.

Issue #{number}: {title}

{body}
"""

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


class GroomProposer:
    """Write an engine's split or groom proposal on an issue, once."""

    def __init__(self, board: CommentBoard, ask: Callable[[str], str], *, skill: Path = SKILL_PATH) -> None:
        """Bind the proposer to the board, the engine, and the skill whose rules it follows.

        ``skill`` is read on every proposal, so an edit to the skill in the
        checkout reaches the engine without a code change (issue #1315).
        """
        self.board = board
        self.ask = ask
        self.skill = skill

    def _ask(self, brief: str) -> str:
        """Ask the engine, with the skill's grooming rules ahead of the brief."""
        return self.ask(with_rules(brief, self.skill))

    def __call__(self, need: GroomNeed) -> bool:
        """Write the proposal; False when the issue already carries one."""
        issue = need.issue
        comments = self.board.issue_comments(issue.external_id)
        if need.kind == "split":
            already = proposes_parts(comments)
        else:
            already = any(GROOM_MARKER in comment for comment in comments)
        if already:
            return False
        number = issue.external_id.removeprefix("GH-")
        if need.kind == "split":
            answer = self._ask(SPLIT_BRIEF.format(number=number, title=issue.title, body=issue.body))
            proposal = split_proposal(answer)
            check_fits(proposal, issue=int(number), body=issue.body)
            body = render_split(proposal, tag=saved_tag(comments))
        else:
            sections = ", ".join(need.sections)
            answer = self._ask(
                GROOM_BRIEF.format(number=number, title=issue.title, body=issue.body, sections=sections)
            )
            body = groom_comment(answer, need.sections)
            check_issue_text(issue.title, f"{issue.body}\n\n{answer}")
        self.board.add_issue_comment(issue.external_id, body)
        return True


def proposes_parts(comments: Sequence[str]) -> bool:
    """Whether the issue's newest split comment proposes at least one part.

    A split note that says ``No split is proposed.`` carries no parts, so it
    does not stand in the way of a new proposal (issue #1325). A marked
    comment too malformed to read still counts, so the lane does not pile
    new proposals on a comment a person has to fix first.
    """
    try:
        newest = newest_proposal(comments)
    except SplitError:
        return True
    return newest is not None and bool(newest[0].parts)


def split_comment(answer: str, *, tag: str = "") -> str:
    """The ``devorg:split`` comment for an engine's answer; ValueError when unreadable.

    ``tag`` names a released partial's saved work, added to every slice's why.
    """
    return render_split(split_proposal(answer), tag=tag)


def split_proposal(answer: str) -> SplitProposal:
    """The engine's proposal, its thin parts joined (issue #2097); ValueError when unreadable."""
    match = _JSON_BLOCK.search(answer)
    text = match.group(1) if match else answer
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        msg = f"the engine's split proposal is not JSON: {error}"
        raise ValueError(msg) from error
    # Anything but an object reads as a proposal without parts, refused below.
    proposal = proposal_from_dict({**(data if isinstance(data, dict) else {}), "kind": "split"})
    if not proposal.parts:
        msg = "the engine's split proposal has no parts"
        raise ValueError(msg)
    faults = [
        f"part {part.part}: {fault}" for part in proposal.parts for fault in title_faults(part.title or "")
    ]
    if faults:
        raise GroomRefusedError(faults)
    return join_thin_parts(proposal)


def render_split(proposal: SplitProposal, *, tag: str = "") -> str:
    """The ``devorg:split`` comment for a proposal, with a released partial's ``tag`` in every why."""
    parts = tuple(replace(part, why=with_saved_tag(part.why, tag)) for part in proposal.parts)
    proposal = replace(proposal, parts=parts)
    first = "An idle lane proposes this split. Run `dev-org approve` on this issue to carry it out."
    return render_proposal_comment(proposal, first_paragraph=first)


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
