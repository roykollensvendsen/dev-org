"""The Stats tab asks GitHub once, for the window only, and keeps the answer (issue #2431)."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.entries.commands.stats import stats_github

if TYPE_CHECKING:
    from pathlib import Path

NOW = datetime(2026, 12, 18, 3, 6, tzinfo=UTC)
SINCE = NOW - timedelta(hours=6)


class Clock:
    """A clock that moves only when the test moves it."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class GitHub:
    """A fake ``gh`` that counts the times it was asked."""

    def __init__(self) -> None:
        self.asked: list[list[str]] = []
        self.lock = threading.Lock()

    def __call__(self, args: list[str]) -> list[dict[str, object]]:
        with self.lock:
            self.asked.append(args)
            return [{"what": args[0], "n": len(self.asked)}]


def test_the_kept_answer_is_reused_then_refreshed_after_five_minutes(tmp_path: Path) -> None:
    clock, gh = Clock(), GitHub()
    kept = stats_github.Kept(tmp_path, clock=clock, ask=gh)
    first = stats_github.read_both(SINCE, NOW, kept)
    assert len(gh.asked) == 2
    clock.now += 299
    assert stats_github.read_both(SINCE + timedelta(hours=1), NOW, kept) == first
    assert len(gh.asked) == 2
    clock.now += 2
    assert stats_github.read_both(SINCE, NOW, kept) != first
    assert len(gh.asked) == 4


def test_a_wider_window_than_the_kept_one_asks_again(tmp_path: Path) -> None:
    gh = GitHub()
    kept = stats_github.Kept(tmp_path, clock=Clock(), ask=gh)
    stats_github.read_both(SINCE, NOW, kept)
    stats_github.read_both(SINCE - timedelta(hours=1), NOW, kept)
    assert len(gh.asked) == 4


def test_each_call_asks_only_for_the_span_it_needs() -> None:
    assert "updated:>=2026-12-17T21:06:00Z" in stats_github.pull_request_args(SINCE)
    slices = stats_github.run_slices(NOW - timedelta(hours=31), NOW)
    created = [s[s.index("--created") + 1] for s in slices]
    assert created == [
        "2026-12-16T20:06:00Z..2026-12-17T08:06:00Z",
        "2026-12-17T08:06:00Z..2026-12-17T20:06:00Z",
        ">=2026-12-17T20:06:00Z",
    ]


def test_every_ask_runs_at_the_same_time(tmp_path: Path) -> None:
    slices = len(stats_github.run_slices(NOW - timedelta(hours=31), NOW))
    together = threading.Barrier(1 + slices, timeout=5)

    def ask(args: list[str]) -> list[dict[str, object]]:
        together.wait()  # breaks unless every other ask is waiting at the same time
        return [{"what": args[0], "created": args[args.index("--created") + 1] if args[0] == "run" else ""}]

    kept = stats_github.Kept(tmp_path, ask=ask)
    prs, runs = stats_github.read_both(NOW - timedelta(hours=31), NOW, kept)
    assert [p["what"] for p in prs] == ["pr"]
    assert len(runs) == slices


def test_rows_on_the_border_of_two_slices_count_once() -> None:
    row: dict[str, object] = {"headBranch": "b", "createdAt": "2026-12-17T08:06:00Z"}
    assert stats_github.joined([[row], [dict(row)]]) == [row]
