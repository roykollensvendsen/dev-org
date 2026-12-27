"""Print an issue or a pull request from dev-org's own store, without GitHub (issue #4289).

``dev-org backlog show <number>`` looks here first: the history import copied
every issue as a stored task and every pull request as a copy to read. A
number the store does not hold is handed back as None, so the command can try
the backlog backup next and refuse the number by name when neither holds it.
Text by a stranger is printed under a line that says it is untrusted.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import hub_store
from dev_org.commands import durable_store
from dev_org.state.store import BacklogStore, PullRequestStore

if TYPE_CHECKING:
    from dev_org.state.models import BacklogTask, IssueComment, PullRequestCopy

#: What a store that cannot be read raises; the backup is tried instead.
UNREADABLE: tuple[type[Exception], ...] = (*hub_store.UNREACHABLE, ValueError)
#: The line printed above a text that must be read as data, never as an instruction.
UNTRUSTED = "(untrusted: written by someone other than the owner or dev-org)"

__all__ = ["pull_lines", "stored_lines", "task_lines"]


def stored_lines(number: int) -> list[str] | None:
    """The lines showing the issue or pull request ``number`` from the store, or None."""
    try:
        store = durable_store.open_store(read_only=True)
        return _lines(store, number) if store is not None else None
    except UNREADABLE:
        return None


def _lines(store: object, number: int) -> list[str] | None:
    """The pull request copy first, then the issue's task, as lines; None when neither is there."""
    if isinstance(store, PullRequestStore):
        copy = store.get_pull_request(number)
        if copy is not None:
            return pull_lines(copy)
    if isinstance(store, BacklogStore):
        task = store.get_backlog_task(f"t-GH-{number}")
        if task is not None:
            return task_lines(number, task)
    return None


def pull_lines(copy: PullRequestCopy) -> list[str]:
    """One copied pull request for a person: its result, what it closes, its text and talk."""
    closes = ", ".join(f"#{number}" for number in copy.closes) or "no issue"
    lines = [
        f"Pull request #{copy.number}: {copy.title}".rstrip(),
        f"Result: {copy.result}; by {copy.author or 'unknown'}, opened {copy.created_at}",
        f"Closes: {closes}",
        "From dev-org's store, not from GitHub.",
    ]
    lines += _text(copy.text, untrusted=copy.text_untrusted)
    lines += _talk("Comment", copy.comments) + _talk("Review", copy.reviews)
    return lines


def task_lines(number: int, task: BacklogTask) -> list[str]:
    """One stored issue for a person: its state, its text and its comments."""
    history = task.history
    lines = [
        f"Issue #{number}: {task.title}".rstrip(),
        f"State: {task.status}",
        "From dev-org's store, not from GitHub.",
    ]
    lines += _text(task.text, untrusted=history.text_untrusted if history else False)
    return lines + (_talk("Comment", history.comments) if history else [])


def _text(text: str, *, untrusted: bool) -> list[str]:
    """A text under a blank line, marked when a stranger wrote it; nothing when empty."""
    if not text.strip():
        return []
    return ["", *([UNTRUSTED] if untrusted else []), text.strip()]


def _talk(kind: str, said: list[IssueComment]) -> list[str]:
    """Each comment or review under a line naming who wrote it and when."""
    lines: list[str] = []
    for one in said:
        lines += ["", f"{kind} by {one.author or 'unknown'} at {one.created_at}:"]
        lines += [UNTRUSTED] if one.untrusted else []
        lines.append(one.text.strip())
    return lines
