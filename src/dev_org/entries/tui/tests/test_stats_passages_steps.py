"""Which merged pull requests the Stats tab times, and from which moments (issue #2829).

The tab shows how long work takes from the pick of an issue until its pull
request is opened and merged. These tests hold those answers still while the
function that works them out is split into smaller ones.
"""

from __future__ import annotations

import ast
import pathlib
from datetime import UTC, datetime
from itertools import permutations

from dev_org.entries.commands.stats import stats_series
from dev_org.entries.commands.stats.stats_series import Passage, passages
from dev_org.entries.tui.tests.complexity_door import complexity

Event = dict[str, object]


def _at(hour: int) -> datetime:
    return datetime(2026, 12, 1, hour, tzinfo=UTC)


def _event(kind: str, when: str | int, task: str = "t-1", pr: int | None = None) -> Event:
    """One recorded event, at an hour of the day or at a time given as text."""
    text = when if isinstance(when, str) else _at(when).isoformat()
    return {"event_type": kind, "occurred_at": text, "task_id": task, "payload": {"pr": pr}}


def _listed(number: int, merged: str | None) -> dict[str, object]:
    """One pull request as GitHub lists it."""
    return {"number": number, "mergedAt": merged}


def _way(merged: int = 5) -> list[Event]:
    """A pick at 1, an opening at 3 and a merge, of pull request 7."""
    return [
        _event("loop.picked", 1),
        _event("pr.opened", 3, pr=7),
        _event("pr.merged", merged, pr=7),
    ]


def test_the_first_moments_count_and_githubs_merge_time_wins() -> None:
    """Later picks, openings and merges change nothing, GitHub's time does, and order never matters."""
    plain = Passage(_at(1), _at(3), _at(5), "t-1", "7")
    again = [
        _event("loop.picked", 2),
        _event("pr.opened", 4, pr=7),
        _event("pr.merged", 6, pr=7),
    ]
    for shuffled in permutations(_way() + again):
        assert passages(list(shuffled), []) == [plain]

    github = [_listed(7, _at(8).isoformat())]
    late = Passage(_at(1), _at(3), _at(8), "t-1", "7")
    assert passages(_way() + again, github) == [late]
    assert passages(_way()[:2], github) == [late], "GitHub's time is enough without a merge event"
    assert passages(_way(), [_listed(7, None)]) == [plain], "an empty time from GitHub changes nothing"


def test_a_pull_request_without_a_whole_way_is_left_out() -> None:
    """No pick before the opening, no merge, a merge before the opening, or an unreadable time."""
    pick, opened, merged = _way()
    left_out = {
        "never picked": [opened, merged],
        "picked by another task": [_event("loop.picked", 1, task="t-2"), opened, merged],
        "picked after the opening": [_event("loop.picked", 4), opened, merged],
        "not merged": [pick, opened],
        "never opened": [pick, merged],
        "merged before it was opened": _way(merged=2),
        "pick without a readable time": [_event("loop.picked", "soon"), opened, merged],
        "opening without a readable time": [pick, _event("pr.opened", "", pr=7), merged],
        "merge without a readable time": [pick, opened, _event("pr.merged", "None", pr=7)],
    }
    found = {name: passages(events, []) for name, events in left_out.items()}
    assert found == {name: [] for name in left_out}

    early = [_listed(7, _at(2).isoformat())]
    assert passages(_way(), early) == [], "GitHub says it merged before the opening"
    assert len(passages(_way(merged=3), [])) == 1, "merged at the moment it was opened still counts"


def test_the_series_steps_stay_within_complexity_ten() -> None:
    """Every function behind the tab's series counts at most 10, as the quality ratchet counts."""
    tree = ast.parse(pathlib.Path(stats_series.__file__).read_text(encoding="utf-8"))
    functions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)]
    assert "passages" in {node.name for node in functions}
    over = {f"{node.name}:{node.lineno}": score for node in functions if (score := complexity(node)) > 10}
    assert not over, f"functions over complexity 10: {over}"
