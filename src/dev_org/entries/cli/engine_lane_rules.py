"""Which engine's lane may take an issue, by a written rule (issue #4472).

Without a rule any issue not pinned to an engine takes a free lane of any
engine, so the inexpensive one also gets the most important work. The
``[lane_rules.<engine>]`` table sets two limits for one engine: the most
important priority it may take (``highest_priority``, where ``prio:0`` is
the most important) and the most expected files an issue may name
(``max_expected_files``). An issue that names no expected files is of unknown
size, so a file limit refuses it.

Beside the limits, an engine whose own attempt at an issue ended unfinished
or with failed checks does not get that issue again while an engine that has
not failed it has lanes. A shared fault, such as a refusal before the engine
started, is not the engine's own and never counts.

The trace says which rule refused an engine (``loop.engine_refused``, once
per issue, engine and rule) and which rule let the chosen one take it
(``loop.engine_rule``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.core.board.issues import status_door
from dev_org.entries.cli.engine_label import pinned_engine
from dev_org.service.delivery import engine_choice

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable, Mapping

    from dev_org.model.board.board import BoardIssue

Event = tuple[str, dict[str, object]]


def limit_refusal(issue: BoardIssue, engine: str, limits: Mapping[str, int]) -> str | None:
    """Why ``engine``'s limits refuse ``issue``, or None when it is within them."""
    highest = limits.get("highest_priority")
    priority = status_door.priority_of(issue)
    if highest is not None and priority < highest:
        return f"priority {priority} is more important than {engine}'s highest_priority of {highest}"
    most = limits.get("max_expected_files")
    if most is None:
        return None
    files = len(status_door.expected_files(issue.body))
    if files == 0:
        return f"the issue names no expected files, and {engine} takes at most {most}"
    if files > most:
        return f"the issue expects {files} files, more than {engine}'s max_expected_files of {most}"
    return None


@dataclass
class LedgerReader:
    """The engines whose own attempt at each issue ended unfinished, read anew when the ledger changes."""

    path: pathlib.Path
    _seen: tuple[int, int] | None = None
    _found: dict[str, frozenset[str]] = field(default_factory=dict)

    def failed(self, issue: str) -> frozenset[str]:
        """The engines whose own attempt at ``issue`` ended unfinished."""
        try:
            stat = self.path.stat()
        except OSError:
            return frozenset()
        mark = (stat.st_mtime_ns, stat.st_size)
        if mark != self._seen:
            self._seen, self._found = mark, engine_choice.unfinished_engines(self.path)
        return self._found.get(issue, frozenset())


@dataclass
class LaneRules:
    """The written rules that let an engine's lane take an issue, or refuse it."""

    limits: Mapping[str, Mapping[str, int]]
    counts: Mapping[str, int]
    failed: Callable[[str], frozenset[str]]
    on_event: Callable[[str, dict[str, object]], None]
    _told: set[tuple[str, str, str]] = field(default_factory=set)

    def refusal(self, issue: BoardIssue, engine: str) -> str | None:
        """Why a rule refuses ``engine`` for ``issue``, or None when every rule allows it."""
        why = limit_refusal(issue, engine, self.limits.get(engine, {}))
        if why is not None:
            return why
        failed = self.failed(str(issue.external_id))
        others = [e for e, count in self.counts.items() if count > 0 and e != engine and e not in failed]
        if engine in failed and others:
            return f"{engine}'s own attempt at this issue ended unfinished, and {others[0]} has lanes"
        return None

    def suits(self, issue: BoardIssue, engine: str) -> bool:
        """Whether ``engine`` may take ``issue``; a refusal is traced once."""
        why = self.refusal(issue, engine)
        if why is None:
            return True
        if (key := (str(issue.external_id), engine, why)) not in self._told:
            self._told.add(key)
            self.on_event(
                "loop.engine_refused", {"external_id": issue.external_id, "engine": engine, "why": why}
            )
        return False

    def chosen(self, issue: BoardIssue, engine: str) -> None:
        """Trace which rule let ``engine`` take ``issue``: its label comes before the limits (issue #4473)."""
        limits = self.limits.get(engine)
        if pinned_engine(issue) is not None:
            why = f"the issue is labelled engine:{engine}, so no lane_rules limit is asked"
        elif limits:
            why = f"within {engine}'s lane_rules {dict(limits)}"
        else:
            why = f"{engine} has no lane_rules limits"
        self.on_event("loop.engine_rule", {"external_id": issue.external_id, "engine": engine, "why": why})


__all__ = ["LaneRules", "LedgerReader", "limit_refusal"]
