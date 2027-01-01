"""Local checks failing with the same first error line pause the loop (issue #5428, DEL-R64).

A fault on the hub, such as a missing tool or a broken shared test, makes
every issue's local checks fail with the same check and the same first error
line. Three different issues in a row failing that way pause the loop once,
and their attempts are given back, so no issue is labelled ``stopped`` for it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from tests.loop_lanes import wait_for_lanes

from dev_org.core.board.loop.board_loop import CHECKS_BROKEN_AFTER, BoardLoop
from dev_org.core.merge.drafts import draft_body
from dev_org.model.board.board import BoardIssue
from dev_org.model.results import attempt_count

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

CHECK = "uv run pytest"
HUB_ERROR = "E   ModuleNotFoundError: No module named 'yaml'"
Events = list[tuple[str, dict[str, object]]]


def _issue(number: str, *, has_open_pr: bool = False) -> BoardIssue:
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
    )
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=frozenset({"ready", "type:delivery", "prio:2"}),
        has_open_pr=has_open_pr,
        has_branch=False,
        body=body,
    )


def _red_summary(chosen: BoardIssue, error: str) -> dict[str, object]:
    """The summary a delivery returns when its local checks failed with ``error`` first.

    The summary is built by the delivery's own step from the checks' output,
    and each issue's checks name a test of its own.
    """
    verification: dict[str, object] = {
        "results": [
            {"command": "uv run ruff check", "passed": True, "tail": []},
            {
                "command": CHECK,
                "passed": False,
                "tail": ["collecting ...", error, f"tests/test_{chosen.external_id}.py: 1 error"],
            },
        ]
    }
    return {"pr": f"9{chosen.external_id}", "draft": True, **draft_body.checks_failure(verification)}


def _loop(deliver: Callable[[BoardIssue], object], events: Events) -> BoardLoop:
    # The board shows each delivered issue's red draft as its open pull request (issue #5186).
    delivered: set[str] = set()

    def deliver_and_show(chosen: BoardIssue) -> object:
        result = deliver(chosen)
        delivered.add(chosen.external_id)
        return result

    return BoardLoop(
        fetch=lambda: [_issue(str(n), has_open_pr=str(n) in delivered) for n in range(1, 9)],
        deliver=deliver_and_show,
        on_event=lambda kind, payload: events.append((kind, payload)),
        clock=lambda: 0.0,
    )


def _paused(events: Events) -> list[dict[str, object]]:
    return [payload for kind, payload in events if kind == "loop.paused"]


def test_three_issues_failing_with_the_same_first_error_pause_the_loop_once() -> None:
    """Three issues fail one check with the same first error line: one record names both."""
    events: Events = []
    started: list[str] = []

    def deliver(chosen: BoardIssue) -> object:
        started.append(chosen.external_id)
        return _red_summary(chosen, HUB_ERROR)

    deliveries = _loop(deliver, events).run(max_cycles=12, sleep=wait_for_lanes, interval_s=60)

    assert deliveries == CHECKS_BROKEN_AFTER == 3
    assert len(set(started)) == CHECKS_BROKEN_AFTER
    paused = _paused(events)
    assert len(paused) == 1
    assert paused[0]["reason"] == "checks_broken"
    assert paused[0]["check"] == CHECK
    assert paused[0]["error"] == HUB_ERROR.strip()


def test_attempts_failing_with_the_hub_error_are_given_back(tmp_path: pathlib.Path) -> None:
    """The pausing attempts leave no failed attempt on their issues, so none is ``stopped``."""
    events: Events = []

    def deliver(chosen: BoardIssue) -> object:
        attempt_count.record_end(tmp_path, f"GH-{chosen.external_id}", failed=True)
        return _red_summary(chosen, HUB_ERROR)

    def forgive(issue: str) -> None:
        attempt_count.forgive_one(tmp_path, f"GH-{issue}")

    loop = _loop(deliver, events)
    loop.forgive_attempt = forgive
    loop.run(max_cycles=12, sleep=wait_for_lanes, interval_s=60)

    assert len(_paused(events)) == 1
    assert [attempt_count.failed_since_success(tmp_path, f"GH-{n}") for n in "123"] == [0, 0, 0]


def test_the_same_check_failing_with_different_first_errors_does_not_pause() -> None:
    """Each issue fails the same check with its own first error line: the loop goes on."""
    events: Events = []

    def deliver(chosen: BoardIssue) -> object:
        return _red_summary(chosen, f"E   AssertionError: issue {chosen.external_id} is wrong")

    deliveries = _loop(deliver, events).run(max_cycles=8, sleep=wait_for_lanes, interval_s=60)

    assert deliveries == 8
    assert not _paused(events)


def test_the_summary_names_the_failed_checks_first_error_line() -> None:
    """The delivery's summary carries the first error line the loop compares."""
    summary = _red_summary(_issue("1"), HUB_ERROR)

    assert summary["failed_check"] == CHECK
    assert summary["first_error"] == HUB_ERROR.strip()
