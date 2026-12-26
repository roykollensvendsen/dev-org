"""Move an old same-test hold off ``needs:human`` onto the groomer's path (issue #4810).

Before issue #4496 the same-test hold labelled its issue ``needs:human``,
and the loop skipped such an issue as waiting for a person. A technical
dead end never goes to a person: each pass, every issue the trace shows
held by the same-test rule that still carries ``needs:human`` is handed to
the caller's ``move``, which swaps the label for ``stopped`` so the groomer
gives it its last round on the strongest engine. Changing the labels is the
caller's job (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.flow.same_test_hold import OLD_RULE, RULE
from dev_org.core.labels import NEEDS_HUMAN_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

#: What a moved hold records.
MOVED_EVENT = "flow.same_test_moved"

_RULES = frozenset({RULE, OLD_RULE})

#: The trace kinds this watch reads.
EVENTS = ("flow.relieved",)


def _held_item(record: Mapping[str, object]) -> str:
    payload = record.get("payload")
    body = payload if isinstance(payload, dict) else record
    if record.get("event_type") != "flow.relieved" or body.get("rule") not in _RULES:
        return ""
    return str(body.get("item") or "")


def held_issues(records: Iterable[Mapping[str, object]]) -> list[str]:
    """Each issue the same-test rule held, in the order first held."""
    items = (_held_item(r) for r in records)
    return list(dict.fromkeys(item for item in items if item))


@dataclass
class MoveSameTestHold:
    """Once per watch pass: move each same-test hold that waits on a person to the groomer."""

    read: Callable[[], list[dict[str, object]]]
    labels_of: Callable[[str], frozenset[str]]
    move: Callable[[str], None]
    emit: Callable[[str, dict[str, object]], None]

    def step(self) -> list[str]:
        """Move what waits on a person, and return the issues moved."""
        due = [item for item in held_issues(self.read()) if NEEDS_HUMAN_LABEL in self.labels_of(item)]
        for item in due:
            self.move(item)
            self.emit(MOVED_EVENT, {"item": item, "rule": RULE})
        return due


__all__ = ["EVENTS", "MOVED_EVENT", "MoveSameTestHold", "held_issues"]
