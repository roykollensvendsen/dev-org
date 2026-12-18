"""Mark the pull requests that change the specification (issue #1521).

A change to the specification decides what dev-org must do, so the owner
wants to find one again on GitHub, also from a phone. The merge pass hands
its snapshots of the open pull requests here, and each one whose diff
touches the specification gets the ``spec-change`` label; a pull request
that no longer touches it loses the label, so it sits on no other.

The module knows only the contract of the adapter it is handed (adding and
removing one label), never how GitHub stores labels (ADR-DEV-012).
"""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

#: The label that marks a pull request changing the specification.
SPEC_CHANGE_LABEL = "spec-change"

#: The specification's main page; every file under ``spec/`` is part of it too.
SPEC_PAGE = "dev-org-specification.md"
SPEC_FOLDER = "spec/"


class LabelWriter(Protocol):
    """The two label calls this module needs from a gateway."""

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Add one label to an issue or pull request."""

    def remove_issue_label(self, external_id: str, label: str) -> None:
        """Take one label off an issue or pull request."""


def touches_spec(paths: Iterable[str]) -> bool:
    """Whether any changed path is the specification page or under ``spec/``."""
    return any(path == SPEC_PAGE or path.startswith(SPEC_FOLDER) for path in paths)


def _label_names(raw: object) -> set[str]:
    names: set[str] = set()
    for label in raw if isinstance(raw, list) else []:
        name = label.get("name") if isinstance(label, dict) else label
        if isinstance(name, str):
            names.add(name)
    return names


def mark(snapshots: Sequence[dict[str, object]], writer: LabelWriter) -> list[dict[str, object]]:
    """Put the label on every spec-changing pull request and take it off the rest.

    Each snapshot carries ``number``, ``labels`` and ``changed_paths``. A
    failed label call never stops the merge pass: the mark is a convenience,
    so the next pass tries again. The snapshots come back unchanged.
    """
    for snapshot in snapshots:
        number = str(snapshot.get("number") or "")
        paths = snapshot.get("changed_paths")
        if not number or not isinstance(paths, list):
            continue
        has_label = SPEC_CHANGE_LABEL in _label_names(snapshot.get("labels"))
        wanted = touches_spec(str(path) for path in paths)
        # A label is a convenience; a failed call must never stop the merge pass.
        with contextlib.suppress(Exception):
            if wanted and not has_label:
                writer.add_issue_label(number, SPEC_CHANGE_LABEL)
            elif has_label and not wanted:
                writer.remove_issue_label(number, SPEC_CHANGE_LABEL)
    return list(snapshots)
