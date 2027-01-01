"""Recorded traces the real view is walked over (issue #1366).

The crashes the owner met on 17 December came from screens reading fields
only the demo's made-up world carries. These traces build the world the way
``dev-org top`` builds it, through ``model.real_world``, so a walk over them
meets the same missing fields the owner did.
"""

from __future__ import annotations

import pathlib
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow import issue_flow
from dev_org.entries.tui import model, now_flow, real_events
from dev_org.foundation.state import forms

if TYPE_CHECKING:
    import pytest

    from dev_org.entries.tui.world import World

NOW = datetime(2026, 12, 17, 14, 0, tzinfo=UTC)
SOURCE = pathlib.Path(__file__).resolve().parents[3]


def _at(minutes_ago: int) -> str:
    return (NOW - timedelta(minutes=minutes_ago)).isoformat()


def _record(event_type: str, minutes_ago: int, **payload: object) -> dict[str, object]:
    return {"event_type": event_type, "occurred_at": _at(minutes_ago), "payload": payload}


def full_trace() -> list[dict[str, object]]:
    """A recorded day with running, held, skipped and merged work."""
    records = [_record("pr.merged", 5 + n * 7, pr=3000 + n) for n in range(30)]
    for n, title in ((1366, "Tests press every key"), (1365, "Flow and Where open"), (1340, "Ended")):
        records.append(
            _record("loop.picked", 40, external_id=f"GH-{n}", title=title, lane="a", engine="claude")
        )
    records.append(_record("work.edited", 20, external_id="GH-1366"))
    records.append(
        {"event_type": "work.committed", "occurred_at": _at(15), "task_id": "t-GH-1366", "payload": {}}
    )
    records.append(
        {"event_type": "pr.opened", "occurred_at": _at(12), "external_id": "GH-1366", "payload": {"pr": 1400}}
    )
    records.append(_record("delivery.ended", 10, external_id="GH-1340"))
    skips = [
        (900, "Index the board", "waits for another issue", "P1"),
        (901, "Split me", "must be split first", "P2"),
        (902, "Unlabelled", "not labelled ready", "P3"),
        (903, "Also waits", "waits for another issue", ""),
    ]
    for n, title, reason, prio in skips:
        records.append(
            _record("loop.skipped", 3, external_id=f"GH-{n}", title=title, reason=reason, priority=prio)
        )
    records.append(_record("loop.failed", 2, external_id="GH-904", reason="checks failed"))
    return records


def loop_event_types() -> list[str]:
    """Every event type the loop writes: each ``loop.*`` name in the source, and each the view shows."""
    names = set(real_events.SHOWN)
    for path in SOURCE.rglob("*.py"):
        if "tests" in path.parts:
            continue
        names.update(re.findall(r"\"(loop\.[a-z_]+)\"", path.read_text(encoding="utf-8")))
    return sorted(names)


def one_of_each_trace() -> list[dict[str, object]]:
    """One bare record of each event type: only the issue's id, every other field missing."""
    return [
        _record(event_type, 60 - index % 60, external_id=f"GH-{100 + index}")
        for index, event_type in enumerate(loop_event_types())
    ]


#: The traces each walk runs over, by name.
TRACES = {
    "full": full_trace,
    "empty": list,
    "one-of-each": one_of_each_trace,
}


def world(name: str) -> World:
    """The world ``dev-org top`` builds from the named trace."""
    records = TRACES[name]()
    built = model.real_world(records, now=NOW, lanes=2)
    dated = [(datetime.fromisoformat(str(r["occurred_at"])), r) for r in records]
    built.flows = tuple(now_flow.row_of(f, UTC) for f in issue_flow.book_of(dated).started(NOW))
    return built


def own_home(monkeypatch: pytest.MonkeyPatch, folder: pathlib.Path) -> None:
    """Give the view empty folders of its own, and no GitHub login (issue #2671).

    The Quality, Stats and Upkeep tabs read dev-org's folders themselves. On
    the owner's machine that was a log of 427,000 lines, read behind every key.
    """
    for name in (forms.CONFIG_DIR_ENV, forms.STATE_DIR_ENV, forms.LOG_DIR_ENV, "GH_CONFIG_DIR"):
        place = folder / name.lower()
        place.mkdir()
        monkeypatch.setenv(name, str(place))
    for name in ("GH_TOKEN", "GITHUB_TOKEN"):
        monkeypatch.delenv(name, raising=False)
