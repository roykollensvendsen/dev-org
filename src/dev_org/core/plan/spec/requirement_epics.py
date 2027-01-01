"""Every requirement of a project's specification belongs to an epic (issue #4373, epic #4310).

A new project's specification names its requirements by id, such as
``ABC-R1``. The start-project skill promises that each of them is named in
the body of at least one epic, an issue labelled ``type:epic`` (BOARD-R32).
This module finds the ids a specification names and lists those no epic
names, so a requirement cannot drop out between the specification and the
board unseen.

The epics are read through the board contract only (``BoardAdapter``,
ADR-DEV-012): the caller chooses the adapter.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from dev_org.model.contracts.adapter_contracts.board import BoardAdapter

#: A requirement id: an upper-case prefix, ``-R`` and a number, as ``ABC-R1``.
REQUIREMENT_ID = re.compile(r"(?<![A-Za-z0-9-])([A-Z][A-Z0-9]*-R\d+)(?![A-Za-z0-9])")

#: The label that makes an issue an epic (BOARD-R32).
EPIC_LABEL = "type:epic"


def requirement_ids(text: str) -> list[str]:
    """Each requirement id the text names, once, in the order it first appears."""
    return list(dict.fromkeys(REQUIREMENT_ID.findall(text)))


def uncovered(requirements: Iterable[str], epic_bodies: Iterable[str]) -> list[str]:
    """The requirements that no epic body names, in the order given.

    ``ABC-R1`` is named only as a whole id, so ``ABC-R10`` does not cover it.
    """
    named = {found for body in epic_bodies for found in requirement_ids(body)}
    return [requirement for requirement in requirements if requirement not in named]


def _labels(issue: Mapping[str, object]) -> list[str]:
    """The issue's label names, or an empty list when the row has none."""
    labels = issue.get("labels")
    return [str(label) for label in labels] if isinstance(labels, list) else []


def _with_labels(board: BoardAdapter, issue: Mapping[str, object]) -> Mapping[str, object]:
    """The issue as listed, or read once more when the listing left its labels out."""
    if "labels" in issue:
        return issue
    return board.read_issue(str(issue.get("external_id")))


def epic_bodies(board: BoardAdapter) -> list[str]:
    """The body of every open epic on the board, read through the board contract."""
    issues = (_with_labels(board, issue) for issue in board.fetch_changes())
    return [str(issue.get("body") or "") for issue in issues if EPIC_LABEL in _labels(issue)]


def named_epics(board: BoardAdapter) -> list[tuple[str, str]]:
    """Each open epic on the board as a ``("#<number>", body)`` pair (issue #4851)."""
    issues = (_with_labels(board, issue) for issue in board.fetch_changes())
    return [
        (f"#{issue.get('external_id')}", str(issue.get("body") or ""))
        for issue in issues
        if EPIC_LABEL in _labels(issue)
    ]


def uncovered_requirements(spec_text: str, board: BoardAdapter) -> list[str]:
    """The requirement ids of the specification that no open epic on the board names."""
    return uncovered(requirement_ids(spec_text), epic_bodies(board))
