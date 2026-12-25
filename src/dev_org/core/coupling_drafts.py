"""The groomer drafts a cleanup issue from the costliest import (issue #4205).

``dev-org quality --edges`` ranks each import by how much removing it alone
lowers the system's propagation cost. When fewer ready delivery issues
wait than there are lanes, the idle groom round files one issue for the
top import no open issue names yet: a move of the names that cross it to
the module their name says they belong to, or a note that the imported
module needs a split. It files at most :data:`PER_DAY` such issues a day,
and none for an import that gains less than :data:`MIN_GAIN` points.

The core decides when and what the issue says. Measuring the imports,
keeping the day's count and filing the issue are the caller's (ADR-DEV-012).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from dev_org.core.backlog_refill import free_ready
from dev_org.core.labels import TYPE_DELIVERY_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from dev_org.core.board import BoardIssue

    Emit = Callable[[str, dict[str, object]], None]

#: The fewest points of propagation cost an import must gain to be drafted.
MIN_GAIN = 0.2
#: The most coupling issues the groomer drafts in one day.
PER_DAY = 2
#: The labels a coupling issue is filed with; the operator still marks it ready.
LABELS = (TYPE_DELIVERY_LABEL, "prio:2")
#: The journal events of a round.
DRAFTED = "backlog.coupling_drafted"
SKIPPED = "backlog.coupling_skipped"


class CostlyEdge(Protocol):
    """One ranked import: its gain in points, both modules, and the names that cross it."""

    @property
    def gain(self) -> float:
        """The drop in propagation cost, in points, when this import alone is removed."""
        ...

    @property
    def importer(self) -> str:
        """The module that imports."""
        ...

    @property
    def imported(self) -> str:
        """The module imported."""
        ...

    @property
    def names(self) -> tuple[str, ...]:
        """The names that cross the import."""
        ...


@dataclass(frozen=True)
class Ranking:
    """The ranked imports, largest gain first, and each module's file in the repository."""

    edges: Sequence[CostlyEdge]
    files: Mapping[str, str] = field(default_factory=dict)

    def file_of(self, module: str) -> str:
        """The file a module's code lives in, guessed from its dotted name when unknown."""
        return self.files.get(module) or f"src/dev_org/{module.replace('.', '/')}.py"


class DraftBoard(Protocol):
    """The part of the board a draft needs: file one issue."""

    def file_main_issue(self, *, title: str, body: str, labels: Sequence[str]) -> str:
        """File an issue; return its number."""
        ...


class DayCount(Protocol):
    """Which imports got a coupling issue on a day, kept by the caller."""

    def drafted(self, day: str) -> list[str]:
        """The imports drafted on ``day``, each as :func:`edge_key` writes it."""
        ...

    def add(self, day: str, number: str, edge: str) -> None:
        """Note that issue ``number`` was drafted on ``day`` for the import ``edge``."""
        ...


def edge_key(edge: CostlyEdge) -> str:
    """An import as one string, the way the day's count keeps it."""
    return f"{edge.importer} -> {edge.imported}"


@dataclass(frozen=True)
class CouplingDrafter:
    """What one round needs from its caller: the ranking, the board, the day's count, the lanes."""

    rank: Callable[[], Ranking]
    board: DraftBoard
    days: DayCount
    lanes: Callable[[], int]
    today: Callable[[], str]


def draft_coupling_issue(issues: Sequence[BoardIssue], drafter: CouplingDrafter, emit: Emit) -> str | None:
    """File one issue for the top import no open issue names; its number, or None and the reason journaled."""
    reason = _why_wait(issues, drafter)
    if reason:
        emit(SKIPPED, {"reason": reason})
        return None
    ranking = drafter.rank()
    today = set(drafter.days.drafted(drafter.today()))
    edge = top_unnamed((e for e in ranking.edges if edge_key(e) not in today), issues)
    if edge is None:
        emit(SKIPPED, {"reason": f"no import gains {MIN_GAIN} points that no open issue names"})
        return None
    title, body = draft(edge, ranking)
    number = drafter.board.file_main_issue(title=title, body=body, labels=LABELS)
    drafter.days.add(drafter.today(), number, edge_key(edge))
    emit(DRAFTED, {"issue": number, "importer": edge.importer, "imported": edge.imported, "gain": edge.gain})
    return number


def _why_wait(issues: Sequence[BoardIssue], drafter: CouplingDrafter) -> str:
    """Why this round drafts nothing before it measures, or empty when it may draft."""
    ready, lanes = len(free_ready(issues, ())), drafter.lanes()
    if ready >= lanes:
        return f"{ready} ready issues wait for {lanes} lanes"
    if len(drafter.days.drafted(drafter.today())) >= PER_DAY:
        return f"{PER_DAY} coupling issues were drafted today already"
    return ""


def top_unnamed(edges: Iterable[CostlyEdge], issues: Sequence[BoardIssue]) -> CostlyEdge | None:
    """The largest-gain import of at least :data:`MIN_GAIN` points that no open issue names."""
    texts = [f"{issue.title}\n{issue.body}" for issue in issues]
    for edge in edges:
        if edge.gain < MIN_GAIN:
            return None
        if not any(names_edge(text, edge) for text in texts):
            return edge
    return None


def names_edge(text: str, edge: CostlyEdge) -> bool:
    """Whether ``text`` names both modules of ``edge``, dotted or as a path."""
    return _names_module(text, edge.importer) and _names_module(text, edge.imported)


def _names_module(text: str, module: str) -> bool:
    dotted = r"[./]".join(re.escape(part) for part in module.removesuffix(".__init__").split("."))
    return re.search(rf"(?<!\w){dotted}(?!\w)", text) is not None


def home_of(names: Sequence[str], modules: Iterable[str], edge: CostlyEdge) -> str | None:
    """The one module whose name says what all ``names`` are; None when that is where they are."""
    homes = {_best_home(name, modules, edge) for name in names}
    if len(homes) != 1:
        return None
    home = homes.pop()
    return None if home == edge.imported else home


def _best_home(name: str, modules: Iterable[str], edge: CostlyEdge) -> str | None:
    """The module whose name's words most fully name ``name``, the imported module winning a tie."""
    words = _words(name)
    fits = [m for m in {*modules, edge.imported} if m != edge.importer and _words(m) <= words]
    return min(fits, key=lambda m: (-len(_words(m)), m != edge.imported, m), default=None)


def _words(name: str) -> set[str]:
    """The lower-case words of a name, each without a plural ``s``."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name.rsplit(".", 1)[-1])
    return {w.lower().removesuffix("s") for w in re.split(r"[_\W]+", spaced) if w}


def draft(edge: CostlyEdge, ranking: Ranking) -> tuple[str, str]:
    """The issue's title and body: a move to the names' own module, or a note that a split is needed."""
    home = home_of(edge.names, ranking.files, edge)
    crossing = ", ".join(f"`{n}`" for n in edge.names) or f"`{edge.imported}` itself"
    why = (
        f"## Why\n\nRemoving the import of `{edge.imported}` from `{edge.importer}` alone lowers the "
        f"system's propagation cost by {edge.gain:.2f} points, as `dev-org quality --edges` measures it. "
        f"`{edge.importer}` takes only {crossing} from it, yet reaches all `{edge.imported}` depends on.\n\n"
    )
    files = [ranking.file_of(edge.importer), ranking.file_of(edge.imported)]
    if home:
        title = f"Move {_short(edge.names)} from {edge.imported} to {home}"
        first = f"The names {crossing} live in `{home}`, the module their own name points to"
        files.append(ranking.file_of(home))
    else:
        title = f"Split what {edge.importer} needs out of {edge.imported}"
        first = f"The names {crossing} move out of `{edge.imported}` into a module of their own, a split"
    criteria = (
        "## Acceptance criteria\n\n"
        f"- [ ] 1. {first}, and `{edge.importer}` no longer imports `{edge.imported}`.\n"
        f"- [ ] 2. `dev-org quality --edges 20` no longer lists `{edge.importer} -> {edge.imported}`.\n\n"
    )
    listed = "\n".join(f"- {f}" for f in dict.fromkeys(files))
    return title, f"{why}{criteria}## Expected files\n\n{listed}\n\n## Depends on\n\n- nothing\n"


def _short(names: Sequence[str]) -> str:
    return names[0] if len(names) == 1 else f"{len(names)} names"
