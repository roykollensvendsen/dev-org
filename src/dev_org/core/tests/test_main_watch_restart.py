"""A restarted main watch writes main green again (issue #6159).

On 30.12 the loop restarted between a red and a green look, the new watch
started believing main was green, and its first green look wrote nothing, so
the journal kept main red for thirteen hours.
"""

from __future__ import annotations

import datetime as dt
import json
from typing import TYPE_CHECKING, cast

from dev_org.core.merge.main_watch.main_watch import MainRun
from dev_org.core.merge.main_watch.main_watch_step import MainWatchGateway, MainWatchStep, journalled_red

if TYPE_CHECKING:
    from pathlib import Path

T0 = dt.datetime(2026, 12, 30, 10, 9, tzinfo=dt.UTC)


class GreenMain:
    """A board host whose newest check run on main passed, with no watch issue or revert."""

    def main_runs(self) -> list[MainRun]:
        return [MainRun(sha="a" * 40, finished=T0, green=True)]

    def main_run_logs(self, run_id: str) -> list[str]:
        del run_id
        return []

    def open_issue_titled(self, mark: str) -> str | None:
        del mark
        return None

    def close_revert_prs(self, *, comment: str) -> list[str]:
        del comment
        return []


def _journal(tmp_path: Path, *kinds: str) -> Path:
    path = tmp_path / "follow.jsonl"
    rows = [{"event_type": kind, "occurred_at": T0.isoformat(), "payload": {}} for kind in kinds]
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return path


def _first_look(journal: Path) -> list[str]:
    events: list[str] = []
    gateway = cast("MainWatchGateway", GreenMain())
    step = MainWatchStep(gateway, lambda kind, _: events.append(kind), now=lambda: T0)
    step.red = journalled_red(journal)
    assert step.look() is False
    return events


def test_a_watch_started_after_a_journalled_red_writes_green_on_its_first_green_look(tmp_path: Path) -> None:
    """AC1, AC2: the newest turn in the journal is main.red, so the first green look writes main.green."""
    journal = _journal(tmp_path, "main.green", "loop.picked", "main.red", "loop.idle")
    assert _first_look(journal) == ["main.green"]


def test_a_watch_started_after_a_journalled_green_writes_nothing(tmp_path: Path) -> None:
    """AC2: the newest turn in the journal is main.green, so a green look adds no second one."""
    journal = _journal(tmp_path, "main.red", "main.green", "loop.idle")
    assert _first_look(journal) == []


def test_a_missing_journal_starts_the_watch_green(tmp_path: Path) -> None:
    """AC1: with no journal to read the watch starts as before, believing main green."""
    assert journalled_red(tmp_path / "absent.jsonl") is False
