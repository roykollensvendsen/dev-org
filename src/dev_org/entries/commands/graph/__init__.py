"""The ``graph`` command: the backlog's dependency graph, one state per issue.

``dev-org graph`` prints every open issue in dependency order: its state
mark, its number and title, and the issues it waits for. The links come
from the graph the store keeps (issue #1249); the state of each issue comes
from the same checks ``dev-org status`` makes, so the two views cannot
disagree. Five states are drawn: waiting (grey), in work (blue), a problem
such as a partial delivery or a failed attempt (amber), a circle (red) and
delivered (green). A circle is always drawn, with its members named.

With ``NO_COLOR`` or a pipe the marks are plain characters and no escape
code is written (CLI-R15); ``--json`` prints one ``dev-org.view.v1``
document of the same graph.
"""

from __future__ import annotations

import itertools
import json
import sqlite3
from typing import TYPE_CHECKING, Any

from dev_org.core.observe.graph.graph_door import DependencyGraph, circle_text
from dev_org.entries.cli import cli_shell, cli_view
from dev_org.entries.commands import status as _status
from dev_org.entries.commands.graph import graph_detail
from dev_org.foundation.state.store import BacklogStore, GraphStore
from dev_org.foundation.support import hub_repo
from dev_org.service.board import stored_board_wiring

if TYPE_CHECKING:
    import argparse
    from collections.abc import Iterable, Mapping

    from dev_org.core.observe.graph.graph_door import BoardIssue
    from dev_org.entries.commands.status.gather import StatusRecords
    from dev_org.foundation.state.models import BacklogTask

#: The graph's five states, each drawn with a mark of the shared vocabulary.
WAITING = "waiting"
WORKING = "in work"
PROBLEM = "problem"
CIRCLE = "circle"
DELIVERED = "delivered"

#: The label of an epic, which the graph does not draw as a node.
EPIC_LABEL = "type:epic"

#: Each graph state: the vocabulary entry whose marks it wears, and its colour.
_LOOK = {
    WAITING: ("waiting", "grey"),
    WORKING: ("running", "blue"),
    PROBLEM: ("partial", "amber"),
    CIRCLE: ("failed", "red"),
    DELIVERED: ("done", "green"),
}

#: The status view's block states, folded into the graph's states.
_FROM_STATUS = {
    "running": WORKING,
    "quiet": WORKING,
    "checking": WORKING,
    "done": DELIVERED,
    "ready": WAITING,
    "waiting": WAITING,
}


def graph_state(status_state: str) -> str:
    """The graph state of one status state; anything that needs a hand is a problem."""
    return _FROM_STATUS.get(status_state, PROBLEM)


def issue_states(issues: list[BoardIssue], store: StatusRecords | None) -> dict[int, str]:
    """The graph state of every open issue, from the checks ``dev-org status`` makes.

    An epic is a plan of slices, never work that waits (BOARD-R50), so it is
    not drawn as a node; ``dev-org status`` leaves it out of its blocks too.
    """
    work = [issue for issue in issues if EPIC_LABEL not in issue.labels and issue.external_id.isdigit()]
    blocks = _status._classify(work, store, now=_status._now())
    states = {int(issue.external_id): WAITING for issue in work}
    for entries in blocks.values():
        for issue, _attempt, state in entries:
            if issue.external_id.isdigit():
                states[int(issue.external_id)] = graph_state(state)
    return states


def find_circles(*graphs: DependencyGraph) -> list[tuple[int, ...]]:
    """Every distinct circle the graphs hold, each named once."""
    circles: list[tuple[int, ...]] = []
    seen: set[frozenset[int]] = set()
    for graph in graphs:
        for circle in graph.cycles():
            members = frozenset(circle)
            if members not in seen:
                seen.add(members)
                circles.append(circle)
    return circles


def ordered(edges: Mapping[int, Iterable[int]], nodes: Iterable[int]) -> list[int]:
    """The nodes, each after what it waits on; a circle's back link is skipped."""
    done: dict[int, None] = {}
    visiting: set[int] = set()

    def visit(node: int) -> None:
        if node in done or node in visiting:
            return
        visiting.add(node)
        for target in edges.get(node, ()):
            visit(target)
        visiting.discard(node)
        done[node] = None

    for node in nodes:
        visit(node)
    return list(done)


def _kept_graph(store: StatusRecords | None) -> DependencyGraph:
    """The graph the store keeps, or an empty one when it keeps none."""
    # The graph has a contract of its own (GraphStore), so a log that does
    # not keep it shows only the circles the board's links make.
    return DependencyGraph.from_edges(store.load_dependency_graph() if isinstance(store, GraphStore) else {})


def _mark_circles(states: dict[int, str], circles: Iterable[tuple[int, ...]]) -> None:
    """Give every open issue that is in a circle the circle state."""
    for member in itertools.chain.from_iterable(circles):
        if member in states:
            states[member] = CIRCLE


def _drawn_edges(
    kept: DependencyGraph, nodes: Iterable[int], circles: Iterable[tuple[int, ...]]
) -> dict[int, list[int]]:
    """The links drawn from each open issue: the kept ones, then those that close a circle."""
    edges = {node: list(kept.edges.get(node, ())) for node in nodes}
    for circle in circles:
        for source, target in itertools.pairwise(circle):
            if source in edges and target not in edges[source]:
                edges[source].append(target)
    return edges


def build(
    issues: list[BoardIssue], store: StatusRecords | None, stored: Mapping[int, list[int]] | None = None
) -> dict[str, Any]:
    """The graph's facts: its issues in order, and its circles.

    ``stored`` holds the stored tasks' links when the board could not be
    read; the facts then say they come from the store.
    """
    kept = _kept_graph(store) if stored is None else DependencyGraph.from_edges(stored)
    circles = find_circles(kept, DependencyGraph.from_issues(issues))
    states = issue_states(issues, store)
    _mark_circles(states, circles)
    titles = {int(i.external_id): i.title for i in issues if i.external_id.isdigit()}
    edges = _drawn_edges(kept, states, circles)
    rows = [
        {"issue": node, "title": titles[node], "state": states[node], "waits_on": edges[node]}
        for node in ordered(edges, sorted(states))
        if node in states
    ]
    facts: dict[str, Any] = {} if stored is None else {"source": "store"}
    facts["issues"] = rows
    facts["circles"] = [{"members": list(c), "text": circle_text(c)} for c in circles]
    return facts


def lines(facts: Mapping[str, Any], *, colour: bool, ascii_marks: bool) -> list[str]:
    """The text of the graph: one line per issue, then each circle by name."""
    out: list[str] = [stored_board_wiring.STORED_NOTICE] if facts.get("source") == "store" else []
    rows = facts["issues"]
    circles = facts["circles"]
    for row in rows:
        vocabulary, tint = _LOOK[row["state"]]
        entry = cli_view.mark_for(vocabulary)
        drawn = cli_view.paint(entry.ascii if ascii_marks else entry.utf8, tint, enabled=colour)
        waits = row["waits_on"]
        tail = f"  waits on {', '.join(f'#{n}' for n in waits)}" if waits else ""
        out.append(f"{drawn} #{row['issue']} {row['state']:<9} {row['title']}{tail}")
    out.extend(cli_view.paint(f"circle: {circle['text']}", "red", enabled=colour) for circle in circles)
    if not rows:
        out.append("no open issue")
    return out


def _detail(
    number: int, issues: list[BoardIssue], store: StatusRecords | None, facts: Mapping[str, Any]
) -> int:
    """Print one issue's detail card; exit 1 when the board has no such open issue."""
    fields = graph_detail.card(number, issues, store, facts)
    if fields is None:
        raise cli_shell.no_such_issue(
            f"issue #{number} is not an open issue on the board",
            why="the graph holds open issues only, and this number is not one of them",
            next_step="dev-org graph",
        )
    for line in graph_detail.lines(fields):
        cli_shell.result(line)
    return int(cli_shell.Exit.OK)


def _stored_tasks(store: StatusRecords | None) -> list[BacklogTask]:
    """The tasks the store keeps, or none when it keeps none or cannot be read."""
    if not isinstance(store, BacklogStore):
        return []
    try:
        return store.all_backlog_tasks()
    except OSError, RuntimeError, ValueError, KeyError, sqlite3.Error:
        return []


def _read_issues(store: StatusRecords | None) -> tuple[list[BoardIssue], dict[int, list[int]] | None]:
    """The open issues from the board, or from the store with its links when the board is down.

    Exits 3 when neither can be read: an empty store is no copy to show.
    """
    try:
        return _status._board(hub_repo.hub_repository()), None
    except (OSError, RuntimeError, ValueError, KeyError) as error:
        tasks = _stored_tasks(store)
        if not tasks:
            raise cli_shell.unreachable(
                "the board cannot be read", why=str(error)[:200], next_step="dev-org doctor"
            ) from None
        return stored_board_wiring.stored_graph(tasks)


def graph(args: argparse.Namespace) -> int:
    """Print the backlog's dependency graph, from the store when the board is down; 3 when neither is read."""
    store = _status._store()
    issues, stored = _read_issues(store)
    facts = build(issues, store, stored)
    detail = getattr(args, "detail", None)
    if detail is not None:
        return _detail(cli_shell.issue_arg(detail, command="graph --detail"), issues, store, facts)
    if getattr(args, "json", False):
        document = cli_view.view_document("graph", read_at=_status._now(), body=facts)
        cli_shell.result(json.dumps(document))
        return int(cli_shell.Exit.OK)
    colour = cli_view.colour_allowed()
    plain = not colour or cli_view.ascii_marks()
    for line in lines(facts, colour=colour, ascii_marks=plain):
        cli_shell.result(line)
    return int(cli_shell.Exit.OK)
