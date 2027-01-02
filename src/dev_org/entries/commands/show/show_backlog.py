"""One issue read from dev-org's own backlog while GitHub cannot be read (issues #5266, #4743).

Epic #4283 asks that every old issue can be looked up without GitHub. dev-org
keeps its backlog as a graph of tasks, closed ones included, so ``dev-org show``
reads the issue's title, state and dependencies from there when the board does
not answer (CLI-R18). The read line says the board could not be read and names
the backlog graph as the source, with when it was last filled, so the copy is
never shown as fresh (CLI-R17). An issue the graph does not hold could not be
read; it is never closed or empty (CLI-R8).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.board.issues.backlog_graph import issue_lookup
from dev_org.core.board.issues.backlog_graph.graph import BacklogGraph
from dev_org.entries.cli import cli_shell
from dev_org.foundation.state.models import GITHUB_TRACKER
from dev_org.service.hosts.hub_store import UNREACHABLE

if TYPE_CHECKING:
    from datetime import datetime

    from dev_org.foundation.state.models import BacklogTask
    from dev_org.foundation.state.store import BacklogStore

#: What reading the stored backlog raises when its database is lost or errs.
_STORE_FAILURES = (*UNREACHABLE, RuntimeError, ValueError)


@dataclass(frozen=True)
class BacklogIssue:
    """The issue's task, the graph it sits in, and when the graph was last filled."""

    task: BacklogTask
    graph: BacklogGraph
    filled: datetime | None

    @property
    def state(self) -> str:
        """``open`` or ``closed``, as the graph holds it."""
        return "open" if self.graph.is_open(self.task.id) else "closed"


def read_issue(store: BacklogStore | None, number: str, *, why: str | None) -> BacklogIssue:
    """The issue as the backlog graph holds it.

    ``why`` is why GitHub could not be read. Raises the unreachable error
    when the graph cannot be read or does not hold the issue.
    """
    read = _read_graph(store) if store is not None else None
    if read is None:
        raise _unread(number, why, "the backlog graph cannot be read either")
    graph, filled = read
    task = issue_lookup.task_of_issue(graph, int(number), tracker=GITHUB_TRACKER)
    if task is None:
        raise _unread(number, why, "the backlog graph does not hold it")
    return BacklogIssue(task=task, graph=graph, filled=filled)


def read_line(filled: datetime | None) -> str:
    """Where the answer came from, and when the graph was last filled."""
    when = filled.isoformat() if filled is not None else "at an unknown time"
    return f"the board could not be read; read from the backlog graph, last filled {when}, not from GitHub"


def text_lines(number: str, found: BacklogIssue) -> list[str]:
    """The issue for people: title, read line, a blank line, then state and dependencies."""
    state = found.state
    ended = found.task.history.ended if found.task.history is not None else ""
    if state == "closed" and ended:
        state = f"closed as {ended}"
    return [
        f"#{number} {found.task.title}".rstrip(),
        read_line(found.filled),
        "",
        f"{'state':<11}{state}",
        f"{'depends on':<11}{dependency_words(found)}",
    ]


def dependency_words(found: BacklogIssue) -> str:
    """Each task the issue depends on, with its state; a task the graph lacks is not known."""
    words = [_dependency_word(found.graph, dep) for dep in found.task.dependencies]
    return ", ".join(words) if words else "nothing"


def _dependency_word(graph: BacklogGraph, task_id: str) -> str:
    task = graph.tasks.get(task_id)
    if task is None:
        return f"{task_id} (not known)"
    number = task.tracker_numbers.get(GITHUB_TRACKER)
    name = f"#{number}" if number is not None else task_id
    return f"{name} ({'open' if graph.is_open(task_id) else 'closed'})"


def _read_graph(store: BacklogStore) -> tuple[BacklogGraph, datetime | None] | None:
    """The graph and when it was last filled, or None when the store fails mid-read."""
    try:
        return BacklogGraph.read(store), issue_lookup.last_filled(store.backlog_changes())
    except _STORE_FAILURES:
        return None


def _unread(number: str, why: str | None, graph: str) -> cli_shell.CliError:
    """The error for an issue neither GitHub nor the graph could give: could not be read."""
    cause = f"GitHub cannot be read ({why}) and {graph}" if why else f"GitHub cannot be read and {graph}"
    return cli_shell.unreachable(f"issue #{number} could not be read", why=cause, next_step="dev-org status")


__all__ = ["BacklogIssue", "dependency_words", "read_issue", "read_line", "text_lines"]
