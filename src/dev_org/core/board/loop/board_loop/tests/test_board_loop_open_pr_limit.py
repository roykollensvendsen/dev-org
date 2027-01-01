"""At the open pull request limit a free lane mends one, never starts new work (issue #4671).

Both sides of the limit run through the loop's own look: below it the fresh
issue is picked as before; at it only the issue that continues its own
sent-back pull request is, and the fresh one waits with the count named.
"""

from __future__ import annotations

import pytest

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.limits import DEFAULT_OPEN_PR_LIMIT, parse_open_pr_limit
from dev_org.model.board.board import BoardIssue

Events = list[tuple[str, dict[str, object]]]


def _slice(number: str, **fields: object) -> BoardIssue:
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        f"## Expected files\n\n- src/f{number}.py\n\n## Depends on\n\n- nothing\n"
    )
    labels = frozenset({"ready", "type:delivery", "prio:2"})
    return BoardIssue(external_id=number, title=f"Issue {number}", labels=labels, body=body, **fields)  # type: ignore[arg-type]


def _board(open_prs: int, *, mend: bool) -> list[BoardIssue]:
    holders = [_slice(str(100 + n), has_open_pr=True, has_ready_pr=True) for n in range(open_prs)]
    fresh = [_slice("1")]
    mends = [_slice("2", continues_own_pr=True)] if mend else []
    return holders + mends + fresh


def _loop(board: list[BoardIssue], events: Events) -> BoardLoop:
    return BoardLoop(
        fetch=lambda: board,
        deliver=lambda _chosen: None,
        on_event=lambda kind, payload: events.append((kind, payload)),
    )


def _look(board: list[BoardIssue], events: Events) -> BoardIssue | None:
    return _loop(board, events).run_once()


def _limit_skips(events: Events) -> list[dict[str, object]]:
    return [p for kind, p in events if kind == "loop.skipped" and "at the limit" in str(p.get("reason"))]


def test_below_the_limit_the_loop_picks_new_work_as_before() -> None:
    events: Events = []
    chosen = _look(_board(DEFAULT_OPEN_PR_LIMIT - 1, mend=False), events)
    assert chosen is not None
    assert chosen.external_id == "1"
    assert _limit_skips(events) == []


def test_at_the_limit_a_lane_mends_an_open_pr_and_new_work_waits() -> None:
    events: Events = []
    chosen = _look(_board(DEFAULT_OPEN_PR_LIMIT, mend=True), events)
    assert chosen is not None
    assert chosen.external_id == "2"
    skips = _limit_skips(events)
    assert [p["external_id"] for p in skips] == ["1"]
    assert skips[0]["reason"] == "open pull requests at the limit (12 of 12)"


def test_at_the_limit_with_nothing_to_mend_no_new_issue_starts() -> None:
    events: Events = []
    assert _look(_board(DEFAULT_OPEN_PR_LIMIT + 1, mend=False), events) is None
    assert _limit_skips(events)[0]["reason"] == "open pull requests at the limit (13 of 12)"


def test_the_limit_is_twelve_unless_the_flow_setting_names_another() -> None:
    assert DEFAULT_OPEN_PR_LIMIT == 12
    assert parse_open_pr_limit("") == 12
    assert parse_open_pr_limit("[limits]\nrunning_at_once = 3\n") == 12
    assert parse_open_pr_limit("[flow]\nopen_pr_limit = 5\n") == 5


@pytest.mark.parametrize("value", ["0", "-1", '"twelve"', "true", "2.5"])
def test_a_limit_that_is_not_a_whole_number_of_at_least_one_is_refused(value: str) -> None:
    with pytest.raises(ValueError, match="open_pr_limit"):
        parse_open_pr_limit(f"[flow]\nopen_pr_limit = {value}\n")


def test_a_loop_with_a_lower_limit_mends_sooner() -> None:
    events: Events = []
    loop = _loop(_board(3, mend=False), events)
    loop.open_pr_limit = 3
    assert loop.run_once() is None
    assert _limit_skips(events)[0]["reason"] == "open pull requests at the limit (3 of 3)"
