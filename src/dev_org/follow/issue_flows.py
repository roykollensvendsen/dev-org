"""The started issues' flows, read from the loop's whole trace for the view (issue #1824).

The view never opens the trace itself (TUI-1). :class:`FlowTail` reads the
trace once in its own thread, then only the lines appended since, and folds
them into ``dev_org.core.issue_flow``, so a key never waits on it.
"""

from __future__ import annotations

import json
import threading
from typing import TYPE_CHECKING

from dev_org.core.issue_flow import EVENTS, Flow, IssueFlows
from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime
    from pathlib import Path

_KEYS = tuple(f'"{e}"'.encode() for e in EVENTS)


def flow_tail(merged: Callable[[], list[dict[str, object]]] | None = None) -> FlowTail:
    """The flows of the loop's own trace, with the merges GitHub names."""
    return FlowTail(forms.config_dir() / "follow.jsonl", merged=merged)


class FlowTail:
    """The flows of one trace file, read again only where it grew.

    ``merged`` names the pull requests GitHub merged, with when: the trace
    misses a merge GitHub made on its own.
    """

    def __init__(self, path: Path, merged: Callable[[], list[dict[str, object]]] | None = None) -> None:
        """Keep the trace's path; nothing is read until the first :meth:`started`."""
        self.path = path
        self.merged = merged
        self.flows = IssueFlows()
        self.offset = 0
        self.seen_merged: set[str] = set()
        self.lock = threading.Lock()
        self.caught_up = threading.Event()
        self.first: threading.Thread | None = None

    def catch_up(self) -> None:
        """Fold in the lines appended since the last read; start over if the file shrank."""
        with self.lock:
            try:
                size = self.path.stat().st_size
            except OSError:
                return
            if size < self.offset:
                self.flows, self.offset, self.seen_merged = IssueFlows(), 0, set()
            with self.path.open("rb") as handle:
                handle.seek(self.offset)
                for line in handle:
                    if not line.endswith(b"\n"):
                        break  # a line still being written is read next time
                    self.offset += len(line)
                    if any(key in line for key in _KEYS):
                        self._fold(line)
            self._merged()

    def _fold(self, line: bytes) -> None:
        try:
            record = json.loads(line)
        except ValueError:
            return
        if isinstance(record, dict):
            self.flows.add(record)

    def _merged(self) -> None:
        for pr in self.merged() if self.merged else []:
            number, at = str(pr.get("number") or ""), pr.get("mergedAt")
            if number and isinstance(at, str) and number not in self.seen_merged:
                self.seen_merged.add(number)
                at = at.replace("Z", "+00:00")
                self.flows.add({"event_type": "pr.merged", "occurred_at": at, "payload": {"pr": number}})

    def started(self, now: datetime) -> list[Flow]:
        """Every started issue not yet done; empty until the first whole read has finished."""
        if self.first is None:
            self.first = threading.Thread(target=self._first, daemon=True)
            self.first.start()
        if not self.caught_up.is_set():
            return []
        self.catch_up()
        with self.lock:
            return self.flows.started(now)

    def _first(self) -> None:
        self.catch_up()
        self.caught_up.set()
