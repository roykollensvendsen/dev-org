"""The groomer drafts a cleanup issue for the costliest import edge (issue #4205).

On 25 December the supervisor ranked every import edge by how much removing it
alone would lower the propagation cost, and filed the top two by hand as a
move of a small helper. Now the idle groom step does it: when fewer ready
deliveries wait than lanes are free, it drafts one issue for the top edge that
no open issue names. A few names crossing the edge become a move; more, or the
whole module, become a note that the imported module needs a split.

It drafts at most :data:`DAILY_LIMIT` a day and never one under
:data:`MIN_GAIN` points. The core decides which edge and what the issue says;
the ranking, the board and the log of drafts are the caller's (ADR-DEV-012).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol

from dev_org.core.labels import READY_LABEL, TYPE_DELIVERY_LABEL
from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

    from dev_org.core.board import BoardIssue

    Emit = Callable[[str, dict[str, object]], None]
    Edge = Mapping[str, Any]

#: The fewest points of propagation cost a drafted edge must save.
MIN_GAIN = 0.2
#: The most coupling drafts filed in one day.
DAILY_LIMIT = 2
#: The most names a move carries; more crossing an edge ask for a split.
MOVE_NAMES = 3
#: The labels a draft is filed with; the operator still marks it ready.
DRAFT_LABELS = (TYPE_DELIVERY_LABEL, "prio:2")
#: The longest title the ready check lets stand.
_MAX_TITLE = 60
#: The log of drafts in the state folder: one JSON line per draft filed.
LOG_FILE = "coupling-drafts.jsonl"


class CouplingBoard(Protocol):
    """The part of the board a draft needs: find an open issue by title, and file one."""

    def open_issue_titled(self, mark: str) -> str | None:
        """The number of the open issue whose title starts with ``mark``, if any."""
        ...

    def file_main_issue(self, *, title: str, body: str, labels: Sequence[str]) -> str:
        """File an issue; return its number."""
        ...


class DraftLog:
    """The drafts filed, one JSON line each, so the daily limit holds across restarts."""

    def __init__(self, path: Path | None = None) -> None:
        """Keep the log at ``path``, or in the state folder."""
        self.path = path or forms.state_dir() / LOG_FILE

    def drafted_on(self, day: str) -> int:
        """How many drafts were filed on ``day`` (``YYYY-MM-DD``)."""
        if not self.path.is_file():
            return 0
        lines = self.path.read_text(encoding="utf-8").splitlines()
        return sum(1 for line in lines if line.strip() and json.loads(line).get("day") == day)

    def note(self, day: str, issue: str, edge: Edge) -> None:
        """Keep one filed draft."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        record = {"day": day, "issue": issue, "from": edge["from"], "to": edge["to"], "gain": edge["gain"]}
        with self.path.open("a", encoding="utf-8") as out:
            out.write(json.dumps(record) + "\n")


@dataclass(frozen=True)
class CouplingSource:
    """What a coupling draft reads and writes: the ranked edges, the board and the log."""

    edges: Callable[[], Sequence[Edge]]
    board: CouplingBoard
    log: DraftLog


def ready_deliveries(issues: Sequence[BoardIssue]) -> int:
    """How many open deliveries carry the ``ready`` label."""
    return sum(1 for i in issues if {READY_LABEL, TYPE_DELIVERY_LABEL} <= i.labels)


def edge_title(edge: Edge) -> str:
    """The draft's title, which also finds an open draft of the same edge."""
    title = f"Cut the import from {edge['from']} to {edge['to']}"
    return title if len(title) <= _MAX_TITLE else f"Cut {edge['from']} -> {edge['to']}"[:_MAX_TITLE]


def is_move(edge: Edge) -> bool:
    """True when a few names cross the edge, not a whole module or file, so a move cuts it.

    A whole module or file crosses under its dotted name, or under the module's own name.
    """
    names = list(edge["names"])
    whole = any("." in n or n == edge["to"] for n in names)
    return 0 < len(names) <= MOVE_NAMES and not whole


def _named(edge: Edge, issues: Sequence[BoardIssue], board: CouplingBoard) -> bool:
    """True when an open issue already names the edge, by its draft title or as ``A -> B``."""
    arrow, title = f"{edge['from']} -> {edge['to']}", edge_title(edge)
    if any(title in i.title or arrow in i.body for i in issues):
        return True
    return board.open_issue_titled(title) is not None


def top_edge(edges: Sequence[Edge], issues: Sequence[BoardIssue], board: CouplingBoard) -> Edge | None:
    """The costliest edge of at least :data:`MIN_GAIN` points that no open issue names."""
    for edge in sorted(edges, key=lambda e: -float(e["gain"])):
        if float(edge["gain"]) < MIN_GAIN:
            return None
        if not _named(edge, issues, board):
            return edge
    return None


def _change(edge: Edge) -> str:
    names = ", ".join(f"`{n}`" for n in edge["names"])
    if is_move(edge):
        return (
            f"Move {names} out of `{edge['to']}` into the module whose job they are: "
            f"`{edge['from']}` when only it uses them, or a lower module both already import. "
            "Callers import them from the new place; nothing is left behind to pass them on."
        )
    return (
        f"`{edge['from']}` takes {names} from `{edge['to']}`, more than a move carries. "
        f"`{edge['to']}` needs a split, so `{edge['from']}` imports only the part it uses: "
        "propose it with the dev-org-responsibility-split skill."
    )


def draft_body(edge: Edge) -> str:
    """The draft's text: the measured gain, the change, and the usual sections."""
    files = "\n".join(f"- {path}" for path in [*edge.get("files", ()), *edge.get("to_files", ())])
    return (
        f"## Why\n\nRemoving the import from `{edge['from']}` to `{edge['to']}` alone lowers the "
        f"system's propagation cost by {edge['gain']} points, measured by `dev-org quality --edges`. "
        f"{_change(edge)}\n\n"
        "## Acceptance criteria\n\n"
        f"- [ ] 1. `dev-org quality --edges 50` no longer lists `{edge['from']} -> {edge['to']}`.\n"
        "- [ ] 2. No module gains an upward import or an import cycle from the change.\n\n"
        f"## Expected files\n\n{files}\n\n## Depends on\n\n- nothing\n"
    )


def _today() -> str:
    return datetime.now(UTC).date().isoformat()


def draft_coupling(
    issues: Sequence[BoardIssue], lanes: int, source: CouplingSource, emit: Emit, day: str = ""
) -> str | None:
    """File one draft for the costliest edge when ready work is short of the lanes; its number, or None."""
    day = day or _today()
    ready = ready_deliveries(issues)
    if ready >= lanes:
        return None
    if source.log.drafted_on(day) >= DAILY_LIMIT:
        emit("backlog.coupling_skipped", {"reason": f"{DAILY_LIMIT} drafts filed today"})
        return None
    edge = top_edge(source.edges(), issues, source.board)
    if edge is None:
        emit("backlog.coupling_skipped", {"reason": f"no unclaimed edge saves {MIN_GAIN} points"})
        return None
    number = source.board.file_main_issue(title=edge_title(edge), body=draft_body(edge), labels=DRAFT_LABELS)
    source.log.note(day, number, edge)
    emit(
        "backlog.coupling_drafted",
        {"issue": number, "from": edge["from"], "to": edge["to"], "gain": edge["gain"]},
    )
    return number
