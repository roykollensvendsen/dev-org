"""One issue as a changing command shows it afterwards (CLI-R10, CLI-R25).

A command that changes one issue says what was done, then shows the issue in
its new state: the same two lines the overview draws for it. The ``answer``
command also ends with how many items still need the operator. Both come
from one read of the board and the log, so the two never disagree.
"""

from __future__ import annotations

from dataclasses import dataclass

from dev_org.commands.status.gather import read_overview
from dev_org.commands.status.render import entry_lines


@dataclass(frozen=True)
class AfterChange:
    """The issue's lines in its new state, and the count that still needs the operator."""

    lines: list[str]
    needs_you: int


def after_change(number: str) -> AfterChange:
    """Read the overview once and pick out one issue's two lines (CLI-R25).

    An issue the board does not list (closed, or never there) shows one line
    that says so, so the command never pretends to know its state.
    """
    seen = read_overview([])
    for entries in seen.blocks.values():
        for entry in entries:
            if entry[0].external_id == number:
                return AfterChange(entry_lines(entry, seen.view), len(seen.blocks["needs_you"]))
    return AfterChange([f"#{number} is not open on the board"], len(seen.blocks["needs_you"]))


__all__ = ["AfterChange", "after_change"]
