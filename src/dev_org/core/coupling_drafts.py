"""The groomer drafts a cleanup issue from the costliest import edge (issue #4205).

When fewer ready issues wait than there are lanes, the idle groom step takes
the import edge whose removal alone lowers propagation cost most, among those
no open issue names yet, and files a draft: move the few names that cross it,
or split the imported module when many do. It files at most
:data:`DAILY_LIMIT` a day and none whose gain is under :data:`MIN_GAIN`.

The core decides which edge and what the issue says. Ranking the edges and
filing the issue are the caller's (ADR-DEV-012).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from dev_org.core.backlog_groom import MAX_TITLE
from dev_org.core.labels import READY_LABEL, TYPE_DELIVERY_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from datetime import date
    from pathlib import Path

    from dev_org.core.board import BoardIssue
    from dev_org.core.guide_trim import TrimBoard

    Emit = Callable[[str, dict[str, object]], None]

#: The least gain, in points of propagation cost, worth a drafted issue.
MIN_GAIN = 0.2
#: The most coupling issues drafted in one day.
DAILY_LIMIT = 2
#: More crossing names than this asks for a split, not a move.
MOVE_NAMES = 3
#: The labels a draft is filed with; the operator still marks it ready.
DRAFT_LABELS = (TYPE_DELIVERY_LABEL, "prio:2")


class RankedEdge(Protocol):
    """One ranked import edge: its gain, both modules and the names crossing it."""

    @property
    def gain(self) -> float:
        """How many points of propagation cost removing the edge alone saves."""
        ...

    @property
    def importer(self) -> str:
        """The module that imports."""
        ...

    @property
    def imported(self) -> str:
        """The module it imports."""
        ...

    @property
    def names(self) -> tuple[str, ...]:
        """The names that cross the edge."""
        ...


def edge_mark(edge: RankedEdge) -> str:
    """The line in a draft's body that names its edge, and finds an open draft."""
    return f"<!-- devorg:coupling {edge.importer} -> {edge.imported} -->"


def _named(edge: RankedEdge, issues: Sequence[BoardIssue]) -> bool:
    plain = f"{edge.importer} -> {edge.imported}"
    return any(edge_mark(edge) in i.body or plain in i.body or plain in i.title for i in issues)


def pick_edge(ranked: Sequence[RankedEdge], issues: Sequence[BoardIssue]) -> RankedEdge | None:
    """The costliest edge worth at least :data:`MIN_GAIN` that no open issue names."""
    for edge in ranked:
        if edge.gain < MIN_GAIN:
            return None
        if not _named(edge, issues):
            return edge
    return None


def short_of_work(issues: Sequence[BoardIssue], lanes: int) -> bool:
    """Whether fewer ready delivery issues wait than there are lanes."""
    ready = [i for i in issues if READY_LABEL in i.labels and not i.has_open_pr]
    return len(ready) < lanes


def _module_path(module: str) -> str:
    return "src/dev_org/" + module.removesuffix(".__init__").replace(".", "/") + ".py"


def draft_title(edge: RankedEdge) -> str:
    """The draft's title, at most :data:`MAX_TITLE` characters."""
    verb = "Move" if len(edge.names) <= MOVE_NAMES else "Split"
    title = f"{verb} what {edge.importer} takes from {edge.imported}"
    if len(title) > MAX_TITLE:
        title = f"{verb} names out of {edge.imported}"
    return title[:MAX_TITLE]


def _criterion(edge: RankedEdge) -> str:
    names = ", ".join(f"`{n}`" for n in edge.names)
    if len(edge.names) <= MOVE_NAMES:
        return (
            f"- [ ] 1. {names} moves out of `{edge.imported}` to the module whose job it is, "
            f"so `{edge.importer}` no longer imports `{edge.imported}`."
        )
    return (
        f"- [ ] 1. `{edge.imported}` is split by responsibility: the {len(edge.names)} names "
        f"`{edge.importer}` takes from it ({names}) live apart from the rest, "
        f"so `{edge.importer}` no longer imports all of `{edge.imported}`."
    )


def draft_body(edge: RankedEdge) -> str:
    """The draft's text: why, the move or split, the files, and its order."""
    return (
        f"{edge_mark(edge)}\n\n## Why\n\n"
        f"Removing the import edge {edge.importer} -> {edge.imported} alone lowers the system's "
        f"propagation cost by {edge.gain:.2f} points, the most of any edge no open issue names "
        "(`dev-org quality --edges 10`). Code that imports less is easier to change.\n\n"
        f"## Acceptance criteria\n\n{_criterion(edge)}\n"
        f"- [ ] 2. `dev-org quality --edges 10` no longer lists {edge.importer} -> {edge.imported}.\n\n"
        f"## Expected files\n\n- {_module_path(edge.importer)}\n- {_module_path(edge.imported)}\n\n"
        "## Depends on\n\n- nothing\n"
    )


class DraftLedger:
    """How many coupling drafts each day saw, kept in one small JSON file."""

    def __init__(self, path: Path, today: Callable[[], date]) -> None:
        """Keep the count in ``path``; ``today`` names the day a draft counts on."""
        self.path = path
        self.today = today

    def _days(self) -> dict[str, int]:
        try:
            found = json.loads(self.path.read_text(encoding="utf-8"))
        except OSError, ValueError:
            return {}
        return found if isinstance(found, dict) else {}

    def count(self) -> int:
        """The drafts filed today."""
        return int(self._days().get(self.today().isoformat(), 0))

    def record(self) -> None:
        """Count one more draft today, keeping today alone."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({self.today().isoformat(): self.count() + 1}), encoding="utf-8")


@dataclass(frozen=True)
class CouplingDrafter:
    """The idle groom step's coupling drafts: the ranking, the board it opens, and the day's count."""

    ranked: Callable[[], Sequence[RankedEdge]]
    board: Callable[[], TrimBoard]
    ledger: DraftLedger

    def __call__(self, issues: Sequence[BoardIssue], lanes: int, emit: Emit) -> str | None:
        """File one draft for the costliest unnamed edge when lanes lack work; its number, or None."""
        if not short_of_work(issues, lanes) or self.ledger.count() >= DAILY_LIMIT:
            return None
        edge = pick_edge(self.ranked(), issues)
        if edge is None:
            emit("backlog.coupling_skipped", {"reason": f"no unnamed edge gains {MIN_GAIN} points"})
            return None
        number = self.board().file_main_issue(
            title=draft_title(edge), body=draft_body(edge), labels=DRAFT_LABELS
        )
        self.ledger.record()
        emit(
            "backlog.coupling_drafted",
            {"issue": number, "edge": f"{edge.importer} -> {edge.imported}", "gain": edge.gain},
        )
        return number
