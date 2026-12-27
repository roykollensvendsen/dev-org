"""A refresh of the open needs walks only the new trace records (issue #5215)."""

from __future__ import annotations

import itertools
from datetime import UTC, datetime

from dev_org.core.views import needs
from dev_org.follow import needs as follow_needs
from dev_org.follow.trace_tail import Follower
from dev_org.tui import command
from dev_org.tui.real_events import events

AT = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)


def _stall(event: str, subject: str) -> dict[str, object]:
    payload = {"rule": "stuck", "subject": subject}
    return {"event_type": event, "occurred_at": "2026-12-27T11:00:00+00:00", "payload": payload}


def test_refresh_walks_only_new_records() -> None:
    old = [_stall(needs.STALL_OPENS, f"PR #{n}") for n in range(100)]
    fold = needs.NeedsFold().add(old)
    assert fold.walked == 100
    fold.add([])
    assert fold.walked == 100
    fold.add([_stall(needs.STALL_CLEARS, "PR #3")])
    assert fold.walked == 101
    assert fold.needs(AT) == needs.open_needs([*old, _stall(needs.STALL_CLEARS, "PR #3")], AT)
    assert len(fold.needs(AT)[0]) == 99


def test_live_refresh_walks_only_appended_records() -> None:
    records: list[dict[str, object]] = [_stall(needs.STALL_OPENS, f"PR #{n}") for n in range(50)]
    fold = needs.NeedsFold()
    follower = Follower(fold)
    follower.catch_up(records)
    follower.catch_up(records)
    assert fold.walked == 50
    records.append(_stall(needs.STALL_CLEARS, "PR #7"))
    follower.catch_up(records)
    assert fold.walked == 51
    assert fold.needs(AT) == needs.open_needs(records, AT)
    fresh = list(records[1:])
    follower.catch_up(fresh)
    assert fold.needs(AT) == needs.open_needs(fresh, AT)


def _skip(number: int, reason: str, minute: int) -> dict[str, object]:
    return {
        "event_type": "loop.skipped",
        "occurred_at": f"2026-12-27T10:{minute:02}:00+00:00",
        "payload": {"external_id": f"GH-{number}", "reason": reason},
    }


def _walked() -> tuple[int, int]:
    """The records the view's two kept folds have taken in so far."""
    return command.KEPT.walked, follow_needs.FOLD.walked


def test_whole_refresh_walks_only_new_records() -> None:
    """The view's own world building takes in each record once, over several refreshes."""
    records = [_skip(n, "waits", n) for n in range(40)]
    figures, open_needs = _walked()
    for _ in range(3):
        command.world_from({"records": records}, AT)
    assert _walked() == (figures + 40, open_needs + 40)
    records.append(_skip(3, "ready", 50))
    world = command.world_from({"records": records}, AT)
    assert _walked() == (figures + 41, open_needs + 41)
    assert world.events[-1][4].endswith("ready")


def test_events_written_out_of_order_fold_as_if_sorted() -> None:
    """Records added in any order give the rows of the same records read in time order."""
    ordered = [_skip(1, reason, minute) for minute, reason in enumerate("aabbab")]
    rows = events(ordered, project="p", zone=UTC)
    assert len(rows) == 4
    for mixed in itertools.permutations(ordered):
        assert events(list(mixed), project="p", zone=UTC) == rows
