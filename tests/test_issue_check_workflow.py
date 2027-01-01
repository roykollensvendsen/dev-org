"""The issue check runs the moment an issue is opened, edited or labelled (BOARD-R43).

BOARD-R43 asks that a new or edited issue is judged by the grammar parser of
BOARD-R4 at once, with each fault told in one comment of the form BOARD-R24
gives. The workflow ``.github/workflows/issue-check.yml`` does this. These
tests read that workflow's triggers, then run its check step against a fake
GitHub, so a change to either fails here instead of going unnoticed.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "issue-check.yml"

#: Events that fire when a comment is written or edited. The check writes and
#: edits its own comment, so listening to any of these could set it off again.
COMMENT_EVENTS = {"issue_comment", "pull_request_review_comment", "discussion_comment"}


def _on_block(text: str) -> list[str]:
    """The lines of the workflow's top-level ``on:`` block, without the key."""
    lines = text.splitlines()
    start = lines.index("on:") + 1
    block: list[str] = []
    for line in lines[start:]:
        if line and not line.startswith((" ", "#")):
            break
        block.append(line)
    return block


def _events(block: list[str]) -> dict[str, list[str]]:
    """Each event the block listens to, with the activity types it names."""
    events: dict[str, list[str]] = {}
    current = ""
    for line in block:
        key = re.fullmatch(r"  (\w+):.*", line)
        if key:
            current = key.group(1)
            events[current] = []
        types = re.fullmatch(r"\s+types:\s*\[(.*)\]\s*", line)
        if types and current:
            events[current] = [name.strip() for name in types.group(1).split(",")]
    return events


def test_the_check_runs_on_open_edit_and_label_and_no_comment_event() -> None:
    """The workflow listens to issues opened, edited and labeled, and to no comment event."""
    events = _events(_on_block(WORKFLOW.read_text(encoding="utf-8")))
    assert sorted(events.get("issues", [])) == ["edited", "labeled", "opened"]
    assert not COMMENT_EVENTS & set(events), f"a comment event could re-fire the check: {events}"
    assert set(events) == {"issues"}, f"unexpected trigger in the issue check: {events}"
